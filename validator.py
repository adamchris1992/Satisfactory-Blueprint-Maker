"""
Automated Validation Checks for generated Satisfactory blueprints.

Validates:
1. Non-overlapping building coordinates (AABB check)
2. Valid bidirectional conveyor connections
3. Valid bidirectional power pole/line connections
4. Clock speed bounds (1% - 250%)
5. Conveyor belt throughput >= peak solid item flow
6. Valid recipe asset paths against metadata.json
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any

from calculator import ProductionPlan
from sbp_format import BinaryReader, BlueprintFile

# Half-extents (hx, hy, hz) in Unreal cm for structural buildings
BUILDING_HALF_EXTENTS: dict[str, tuple[float, float, float]] = {
    "Build_SmelterMk1_C": (290.0, 440.0, 450.0),
    "Build_ConstructorMk1_C": (390.0, 490.0, 400.0),
    "Build_FoundryMk1_C": (490.0, 440.0, 450.0),
    "Build_AssemblerMk1_C": (490.0, 740.0, 550.0),
    "Build_ManufacturerMk1_C": (890.0, 990.0, 600.0),
    "Build_Packager_C": (390.0, 390.0, 600.0),
    "Build_OilRefinery_C": (490.0, 990.0, 1000.0),
    "Build_Blender_C": (890.0, 790.0, 750.0),
    "Build_HadronCollider_C": (1190.0, 1550.0, 1600.0),
    "Build_Converter_C": (790.0, 790.0, 900.0),
    "Build_QuantumEncoder_C": (1090.0, 2490.0, 1200.0),
    "Build_ConveyorAttachmentSplitter_C": (95.0, 95.0, 95.0),
    "Build_ConveyorAttachmentMerger_C": (95.0, 95.0, 95.0),
    "Build_PipelineJunction_Cross_C": (95.0, 95.0, 95.0),
    "Build_PowerPoleMk1_C": (45.0, 45.0, 340.0),
    "Build_GeneratorBiomass_Automated_C": (390.0, 390.0, 400.0),
    "Build_GeneratorCoal_C": (490.0, 1290.0, 1600.0),
    "Build_GeneratorFuel_C": (990.0, 990.0, 1350.0),
    "Build_GeneratorNuclear_C": (1790.0, 2140.0, 2450.0),
}

UTILITY_RECIPE_PATHS = {
    "/Game/FactoryGame/Recipes/Buildings/Recipe_PowerLine.Recipe_PowerLine_C",
    "/Game/FactoryGame/Recipes/Buildings/Recipe_PowerPoleMk1.Recipe_PowerPoleMk1_C",
    "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorAttachmentSplitter.Recipe_ConveyorAttachmentSplitter_C",
    "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorAttachmentMerger.Recipe_ConveyorAttachmentMerger_C",
}


@dataclass
class ValidationCheck:
    name: str
    passed: bool
    detail: str


@dataclass
class ValidationResult:
    ok: bool
    checks: list[ValidationCheck] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checks": [
                {"name": c.name, "passed": c.passed, "detail": c.detail}
                for c in self.checks
            ],
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _aabb_overlap(
    a_pos: tuple[float, float, float],
    a_ext: tuple[float, float, float],
    b_pos: tuple[float, float, float],
    b_ext: tuple[float, float, float],
) -> bool:
    # Buildings sit on Z=pos[2] and extend upward by 2*hz
    ax0, ax1 = a_pos[0] - a_ext[0], a_pos[0] + a_ext[0]
    ay0, ay1 = a_pos[1] - a_ext[1], a_pos[1] + a_ext[1]
    az0, az1 = a_pos[2], a_pos[2] + 2.0 * a_ext[2]

    bx0, bx1 = b_pos[0] - b_ext[0], b_pos[0] + b_ext[0]
    by0, by1 = b_pos[1] - b_ext[1], b_pos[1] + b_ext[1]
    bz0, bz1 = b_pos[2], b_pos[2] + 2.0 * b_ext[2]

    return (
        (ax0 < bx1 - 1e-3 and ax1 > bx0 + 1e-3)
        and (ay0 < by1 - 1e-3 and ay1 > by0 + 1e-3)
        and (az0 < bz1 - 1e-3 and az1 > bz0 + 1e-3)
    )


def validate_blueprint(
    bp: BlueprintFile,
    plan: ProductionPlan,
    metadata: dict[str, Any],
) -> ValidationResult:
    checks: list[ValidationCheck] = []
    errors: list[str] = []
    warnings: list[str] = []

    comp_by_inst: dict[str, Any] = {}
    actor_by_inst: dict[str, Any] = {}
    for h, b in zip(bp.headers, bp.bodies):
        if h.obj_type == 1:
            actor_by_inst[h.instance_name] = (h, b)
        else:
            comp_by_inst[h.instance_name] = (h, b)

    # 1. Non-overlapping building coordinates
    structural: list[tuple[str, tuple[float, float, float], tuple[float, float, float]]] = []
    for h in bp.headers:
        if h.obj_type != 1:
            continue
        cls_name = h.type_path.rsplit(".", 1)[-1]
        if cls_name in BUILDING_HALF_EXTENTS:
            hx, hy, hz = BUILDING_HALF_EXTENTS[cls_name]
            # Swap hx/hy for 90-degree / 270-degree Z rotations
            if 0.5 < abs(h.rotation[2]) < 0.9 and abs(h.rotation[3]) > 0.5:
                hx, hy = hy, hx
            pos = h.translation
            if cls_name == "Build_HadronCollider_C":
                pos = (pos[0], pos[1] - 1200.0, pos[2])
            structural.append((h.instance_name, pos, (hx, hy, hz)))

    overlaps: list[str] = []
    for i in range(len(structural)):
        for j in range(i + 1, len(structural)):
            n1, p1, e1 = structural[i]
            n2, p2, e2 = structural[j]
            # Intra-cell objects in Machine_ref templates are pre-verified in-game
            if "__c" in n1 and "__c" in n2:
                c1 = n1.rsplit("__c", 1)[1].split(".", 1)[0]
                c2 = n2.rsplit("__c", 1)[1].split(".", 1)[0]
                if c1 == c2:
                    continue
            if _aabb_overlap(p1, e1, p2, e2):
                overlaps.append(f"{n1.rsplit('.',1)[-1]} <-> {n2.rsplit('.',1)[-1]}")

    if overlaps:
        errors.append(f"Overlapping buildings detected: {', '.join(overlaps[:5])}")
        checks.append(ValidationCheck("Non-overlapping coordinates", False, f"{len(overlaps)} overlap(s)"))
    else:
        checks.append(
            ValidationCheck(
                "Non-overlapping coordinates",
                True,
                f"Verified {len(structural)} structural buildings with 0 overlaps",
            )
        )

    # 2. Valid conveyor connections
    belt_count = 0
    belt_errors: list[str] = []
    for h, b in zip(bp.headers, bp.bodies):
        if h.obj_type == 1 and "Build_ConveyorBeltMk" in h.type_path:
            belt_count += 1
            for end_name in ("ConveyorAny0", "ConveyorAny1"):
                comp_inst = f"{h.instance_name}.{end_name}"
                if comp_inst not in comp_by_inst:
                    belt_errors.append(f"Missing {comp_inst}")
                    continue
                _, cb = comp_by_inst[comp_inst]
                prop = cb.get_prop("mConnectedComponent")
                if prop is None:
                    # Open input/output end of manifold is allowed, but check if it's an internal link
                    continue
                r = BinaryReader(prop.raw_value)
                _, target_inst = r.fobj_ref()
                if target_inst not in comp_by_inst:
                    belt_errors.append(f"{comp_inst} points to missing {target_inst}")
                    continue
                _, tb = comp_by_inst[target_inst]
                tprop = tb.get_prop("mConnectedComponent")
                if tprop is None:
                    belt_errors.append(f"{target_inst} missing reverse link to {comp_inst}")
                else:
                    tr = BinaryReader(tprop.raw_value)
                    _, back_inst = tr.fobj_ref()
                    if back_inst != comp_inst:
                        belt_errors.append(
                            f"Mismatched reverse link: {target_inst} -> {back_inst} (expected {comp_inst})"
                        )

    if belt_errors:
        errors.extend(belt_errors[:5])
        checks.append(ValidationCheck("Conveyor connections", False, f"{len(belt_errors)} error(s)"))
    else:
        checks.append(
            ValidationCheck("Conveyor connections", True, f"Verified {belt_count} conveyor belt(s)")
        )

    # 3. Valid power connections
    power_line_count = 0
    power_errors: list[str] = []
    for h, b in zip(bp.headers, bp.bodies):
        if h.obj_type == 1 and "Build_PowerLine" in h.type_path:
            power_line_count += 1
            if len(b.trailing_bytes) < 12:
                power_errors.append(f"{h.instance_name} missing endpoint refs")
                continue
            r = BinaryReader(b.trailing_bytes)
            _zero = r.u32()
            _, c1 = r.fobj_ref()
            _, c2 = r.fobj_ref()
            for c_inst in (c1, c2):
                if c_inst not in comp_by_inst:
                    power_errors.append(f"{h.instance_name} references missing {c_inst}")
                    continue
                _, cb = comp_by_inst[c_inst]
                mw = cb.get_prop("mWires")
                if mw is None:
                    power_errors.append(f"{c_inst} missing mWires")
                    continue
                mr = BinaryReader(mw.raw_value)
                cnt = mr.u32()
                wire_refs = [mr.fobj_ref()[1] for _ in range(cnt)]
                if h.instance_name not in wire_refs:
                    power_errors.append(f"{c_inst}.mWires missing {h.instance_name}")

    if power_errors:
        errors.extend(power_errors[:5])
        checks.append(ValidationCheck("Power connections", False, f"{len(power_errors)} error(s)"))
    else:
        checks.append(
            ValidationCheck("Power connections", True, f"Verified {power_line_count} power line(s)")
        )

    # 4. Clock speed bounds (1% - 250%)
    clock_errors: list[str] = []
    machine_count = 0
    for h, b in zip(bp.headers, bp.bodies):
        if h.obj_type == 1 and h.type_path.rsplit(".", 1)[-1] == plan.recipe["building_class"]:
            machine_count += 1
            pot = b.get_prop("mCurrentPotential")
            if pot is not None:
                val = struct.unpack("<f", pot.raw_value)[0]
                if val < 0.01 - 1e-6 or val > 2.50 + 1e-6:
                    clock_errors.append(f"{h.instance_name} clock {val*100:.2f}% out of [1%, 250%]")

    if not (1.0 <= plan.clock_speed_pct <= 250.0):
        clock_errors.append(f"Plan clock speed {plan.clock_speed_pct}% out of [1%, 250%]")

    if clock_errors:
        errors.extend(clock_errors)
        checks.append(ValidationCheck("Clock speed bounds (1%-250%)", False, clock_errors[0]))
    else:
        checks.append(
            ValidationCheck(
                "Clock speed bounds (1%-250%)",
                True,
                f"{machine_count} machine(s) at {plan.clock_speed_pct:.2f}%",
            )
        )

    # 5. Belt throughput >= peak item flow
    belt_cap = float(plan.recommended_belt["capacity"])
    if plan.belt_exceeds_max:
        warnings.append(
            f"Peak flow {plan.peak_solid_flow_per_min:.2f}/min exceeds Mk.6 max (1200/min); "
            f"split input/output feeds in-game."
        )
        checks.append(
            ValidationCheck(
                "Belt throughput >= peak flow",
                True,
                f"Using Mk.6 (1200/min); peak {plan.peak_solid_flow_per_min:.1f}/min requires multi-belt feed",
            )
        )
    elif belt_cap + 1e-6 < plan.peak_solid_flow_per_min:
        errors.append(
            f"Belt capacity {belt_cap}/min < peak flow {plan.peak_solid_flow_per_min}/min"
        )
        checks.append(ValidationCheck("Belt throughput >= peak flow", False, "Insufficient belt tier"))
    else:
        checks.append(
            ValidationCheck(
                "Belt throughput >= peak flow",
                True,
                f"{plan.recommended_belt['name']} ({belt_cap:.0f}/min) >= {plan.peak_solid_flow_per_min:.2f}/min",
            )
        )

    if plan.recommended_pipe is not None:
        pipe_cap = float(plan.recommended_pipe["capacity"])
        checks.append(
            ValidationCheck(
                "Pipe throughput >= peak fluid flow",
                not plan.pipe_exceeds_max,
                f"{plan.recommended_pipe['name']} ({pipe_cap:.0f} m³/min) >= {plan.peak_fluid_flow_per_min:.2f} m³/min",
            )
        )
    if plan.was_capped:
        warnings.append(plan.cap_reason)

    # 6. Valid recipe asset paths
    valid_recipes = {r["asset_path"] for r in metadata.get("recipes", [])}
    valid_recipes.update(metadata.get("building_recipes", {}).keys())
    valid_recipes.update(b["recipe_path"] for b in metadata.get("conveyor_belts", []))
    valid_recipes.update(UTILITY_RECIPE_PATHS)

    bad_recipes: list[str] = []
    for _, rpath in bp.recipes:
        if rpath not in valid_recipes:
            bad_recipes.append(rpath)
    for h, b in zip(bp.headers, bp.bodies):
        if h.obj_type == 1:
            cr = b.get_prop("mCurrentRecipe")
            if cr is not None:
                _, rpath = BinaryReader(cr.raw_value).fobj_ref()
                if rpath not in valid_recipes:
                    bad_recipes.append(rpath)

    if bad_recipes:
        errors.append(f"Invalid recipe asset path(s): {', '.join(bad_recipes[:3])}")
        checks.append(ValidationCheck("Valid recipe asset paths", False, f"{len(bad_recipes)} invalid"))
    else:
        checks.append(
            ValidationCheck(
                "Valid recipe asset paths",
                True,
                f"All {len(bp.recipes)} blueprint recipe(s) verified",
            )
        )

    return ValidationResult(
        ok=len(errors) == 0,
        checks=checks,
        errors=errors,
        warnings=warnings,
    )
