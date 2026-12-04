"""
Template-based Procedural Blueprint Tiler.

Loads pre-built single-cell reference blueprints from ./Machine_ref/*_ref.sbp,
tiles N cells (wrapping into rows if needed), connects manifold splitters,
mergers, pipeline junctions, and power poles across adjacent cells, and swaps
belt/lift/pipe tiers, recipe paths, and clock speeds to match the ProductionPlan.
"""

from __future__ import annotations

import copy
import math
import re
import struct
from pathlib import Path
from typing import Any

from calculator import ProductionPlan
from sbp_format import (
    BinaryReader,
    BinaryWriter,
    BlueprintFile,
    BlueprintObjectBody,
    BlueprintObjectHeader,
    PropertyTag,
    PropertyTypeNode,
)
from sbp_props import (
    get_template_header_meta,
    make_built_by_prop,
    make_customization_prop,
    make_float_prop,
    make_object_prop,
    make_spline_data_prop,
    make_wire_instances_prop,
)

MACHINE_REF_DIR = Path(__file__).parent / "Machine_ref"

# Maps building class_name -> (template filename, tile pitch in cm along manifold axis, row pitch in cm)
TEMPLATE_SPECS: dict[str, tuple[str, float, float]] = {
    "Build_SmelterMk1_C": ("Smelter_ref.sbp", 600.0, 2200.0),
    "Build_ConstructorMk1_C": ("Constructor_ref.sbp", 800.0, 2200.0),
    "Build_FoundryMk1_C": ("Foundry_ref.sbp", 1000.0, 2200.0),
    "Build_AssemblerMk1_C": ("Assembler_ref.sbp", 1000.0, 2800.0),
    "Build_ManufacturerMk1_C": ("Manufacturer_ref.sbp", 1800.0, 3200.0),
    "Build_Packager_C": ("Packager_ref.sbp", 800.0, 2000.0),
    "Build_OilRefinery_C": ("Refinery_ref.sbp", 1000.0, 3600.0),
    "Build_Blender_C": ("Blender_ref.sbp", 2000.0, 3000.0),
    "Build_HadronCollider_C": ("Particle_accelerator_ref.sbp", 2400.0, 3800.0),
    "Build_Converter_C": ("Converter_ref.sbp", 1600.0, 3000.0),
    "Build_QuantumEncoder_C": ("Quantum_Encoder_ref.sbp", 2200.0, 6200.0),
    "Build_GeneratorBiomass_Automated_C": ("Biomass_Burner_ref.sbp", 800.0, 1400.0),
    "Build_GeneratorCoal_C": ("Coal-Powered_Generator_ref.sbp", 1000.0, 3600.0),
    "Build_GeneratorFuel_C": ("Fuel-Powered_Generator_ref.sbp", 2000.0, 2600.0),
    "Build_GeneratorNuclear_C": ("Nuclear_Power_Plant_ref.sbp", 3600.0, 5600.0),
}

POWER_LINE_PATH = "/Game/FactoryGame/Buildable/Factory/PowerLine/Build_PowerLine.Build_PowerLine_C"
POWER_LINE_RECIPE = "/Game/FactoryGame/Recipes/Buildings/Recipe_PowerLine.Recipe_PowerLine_C"
PIPELINE_MK1_PATH = "/Game/FactoryGame/Buildable/Factory/Pipeline/Build_Pipeline.Build_Pipeline_C"
PIPELINE_MK1_RECIPE = "/Game/FactoryGame/Recipes/Buildings/Recipe_Pipeline.Recipe_Pipeline_C"
PIPELINE_MK2_PATH = "/Game/FactoryGame/Buildable/Factory/PipelineMk2/Build_PipelineMK2.Build_PipelineMK2_C"
PIPELINE_MK2_RECIPE = "/Game/FactoryGame/Recipes/Buildings/Recipe_PipelineMk2.Recipe_PipelineMk2_C"


def _lift_paths(tier: int) -> tuple[str, str]:
    t = max(1, min(6, tier))
    return (
        f"/Game/FactoryGame/Buildable/Factory/ConveyorLiftMk{t}/Build_ConveyorLiftMk{t}.Build_ConveyorLiftMk{t}_C",
        f"/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorLiftMk{t}.Recipe_ConveyorLiftMk{t}_C",
    )


def _read_obj_ref(prop: PropertyTag) -> tuple[str, str]:
    return BinaryReader(prop.raw_value).fobj_ref()


def _write_obj_ref(level: str, path: str) -> bytes:
    w = BinaryWriter()
    w.fobj_ref((level, path))
    return w.to_bytes()


def _set_prop(props: list[PropertyTag], new_prop: PropertyTag) -> None:
    for i, p in enumerate(props):
        if p.name == new_prop.name:
            props[i] = new_prop
            return
    props.append(new_prop)


def _remove_prop(props: list[PropertyTag], name: str) -> None:
    for i in range(len(props) - 1, -1, -1):
        if props[i].name == name:
            props.pop(i)


def _rewrite_obj_props(props: list[PropertyTag], inst_map: dict[str, str]) -> None:
    for p in props:
        if p.prop_type.name == "ObjectProperty":
            lvl, path = _read_obj_ref(p)
            if path in inst_map:
                p.raw_value = _write_obj_ref(lvl, inst_map[path])
                p.size = len(p.raw_value)
        elif (
            p.prop_type.name == "ArrayProperty"
            and p.prop_type.inner
            and p.prop_type.inner[0].name == "ObjectProperty"
        ):
            r = BinaryReader(p.raw_value)
            cnt = r.u32()
            refs = [r.fobj_ref() for _ in range(cnt)]
            w = BinaryWriter()
            w.u32(cnt)
            for lvl, path in refs:
                w.fobj_ref((lvl, inst_map.get(path, path)))
            p.raw_value = w.to_bytes()
            p.size = len(p.raw_value)


def _shift_wire_instances(prop: PropertyTag, new_p2: tuple[float, float, float]) -> None:
    """Rebuild mWireInstances shifted to new_p2 while preserving relative vector."""
    # Extract CachedRelativeLocations[0] by locating its 24-byte FVector payload
    marker = b"CachedRelativeLocations\x00"
    idx = prop.raw_value.find(marker)
    if idx != -1:
        # After name: PropertyTypeNode(Vector -> /Script/CoreUObject), size(4), flags(1)=0x08, then 24B vector
        # Safer: find the 24 bytes right before the second CachedRelativeLocations or use make_wire_instances_prop
        r = BinaryReader(prop.raw_value)
        _ = r.u32()  # count = 1
        while r.remaining > 0:
            name = r.fstr()
            if name == "None":
                break
            _ = PropertyTypeNode.read(r)
            size = r.u32()
            flags = r.u8()
            if flags & 0x01:
                _ = r.u32()  # ArrayIndex
            val = r.read_bytes(size)
            if name == "CachedRelativeLocations" and len(val) == 24:
                rx, ry, rz = struct.unpack("<ddd", val)
                new_p1 = (new_p2[0] + rx, new_p2[1] + ry, new_p2[2] + rz)
                new_prop, _ = make_wire_instances_prop(new_p1, new_p2)
                prop.raw_value = new_prop.raw_value
                prop.size = new_prop.size
                return


def _find_stub_info(bp: BlueprintFile) -> tuple[int, list[dict[str, Any]]]:
    """
    Detect manifold axis (0=X, 1=Y) and all open stub belts/pipes in a template.
    Returns (manifold_axis, stubs) where each stub dict has:
      stub_inst, node_inst, node_port_inst, stub_port_name, direction (+1 or -1), kind ('belt'|'pipe')
    """
    by_inst = {h.instance_name: (h, b) for h, b in zip(bp.headers, bp.bodies)}
    conns: dict[str, str] = {}
    for h, b in zip(bp.headers, bp.bodies):
        if h.obj_type == 0 and b.raw_fallback is None:
            for p in b.properties:
                if p.name == "mConnectedComponent":
                    conns[h.instance_name] = _read_obj_ref(p)[1]

    stubs: list[dict[str, Any]] = []
    dx_votes = 0
    dy_votes = 0
    for h in bp.headers:
        if h.obj_type != 1:
            continue
        is_belt = "ConveyorBelt" in h.type_path
        is_pipe = "Pipeline_C" in h.type_path
        if not (is_belt or is_pipe):
            continue
        p0_name = "ConveyorAny0" if is_belt else "PipelineConnection0"
        p1_name = "ConveyorAny1" if is_belt else "PipelineConnection1"
        c0 = conns.get(f"{h.instance_name}.{p0_name}")
        c1 = conns.get(f"{h.instance_name}.{p1_name}")
        if bool(c0) == bool(c1):
            continue  # Either fully connected or completely unconnected

        connected_comp = c0 or c1
        stub_port_name = p0_name if c0 else p1_name
        node_inst = connected_comp.rsplit(".", 1)[0]
        node_hdr = by_inst[node_inst][0]
        diff_x = h.translation[0] - node_hdr.translation[0]
        diff_y = h.translation[1] - node_hdr.translation[1]
        if abs(diff_x) >= abs(diff_y):
            dx_votes += 1
        else:
            dy_votes += 1
        stubs.append(
            {
                "stub_inst": h.instance_name,
                "node_inst": node_inst,
                "node_port_inst": connected_comp,
                "stub_port_name": stub_port_name,
                "diff_x": diff_x,
                "diff_y": diff_y,
                "kind": "belt" if is_belt else "pipe",
                "node_pos": node_hdr.translation,
            }
        )

    axis = 0 if dx_votes > dy_votes else 1
    for s in stubs:
        diff = s["diff_x"] if axis == 0 else s["diff_y"]
        s["direction"] = 1 if diff >= 0 else -1
    return axis, stubs


def _trailing_num(name: str) -> int:
    m = re.search(r"(\d+)$", name)
    return int(m.group(1)) if m else 0


def _find_pruned_branch(
    bp: BlueprintFile,
    axis: int,
    stubs: list[dict[str, Any]],
    recipe: dict[str, Any],
    plan: ProductionPlan,
) -> tuple[set[str], set[str]]:
    """
    Identify actors and machine-port components to prune when a recipe uses
    fewer solid/fluid input or output ports than the Machine_ref template has.
    Returns (pruned_actor_insts, pruned_machine_port_insts).
    """
    if recipe.get("is_power"):
        return set(), set()

    by_inst = {h.instance_name: (h, b) for h, b in zip(bp.headers, bp.bodies)}
    conns: dict[str, str] = {}
    for h, b in zip(bp.headers, bp.bodies):
        if h.obj_type == 0 and b.raw_fallback is None:
            p = b.get_prop("mConnectedComponent")
            if p is not None:
                conns[h.instance_name] = _read_obj_ref(p)[1]

    main_hdr, main_body = bp.headers[0], bp.bodies[0]

    def walk_to_node(start_comp: str) -> tuple[set[str], str | None]:
        """Walk from a machine port through Belt/Lift/Pipeline actors to its manifold node."""
        branch_actors: set[str] = set()
        frontier = [conns.get(start_comp)]
        visited_actors: set[str] = {main_hdr.instance_name}
        node_inst: str | None = None
        while frontier:
            cur_comp = frontier.pop()
            if not cur_comp or cur_comp not in by_inst:
                continue
            actor_inst = cur_comp.rsplit(".", 1)[0]
            if actor_inst in visited_actors:
                continue
            visited_actors.add(actor_inst)
            ah, ab = by_inst[actor_inst]
            if any(k in ah.type_path for k in ("Splitter", "Merger", "PipelineJunction")):
                node_inst = actor_inst
                branch_actors.add(actor_inst)
                continue
            if any(k in ah.type_path for k in ("Belt", "Lift", "Pipeline")):
                branch_actors.add(actor_inst)
                for _, cref in ab.component_refs:
                    if cref != cur_comp and cref in conns:
                        frontier.append(conns[cref])
        return branch_actors, node_inst

    solid_in: list[tuple[int, str]] = []
    solid_out: list[tuple[int, str]] = []
    fluid_in: list[tuple[int, str]] = []
    fluid_out: list[tuple[int, str]] = []

    for _, cref in main_body.component_refs:
        ch, _ = by_inst[cref]
        cname = cref.rsplit(".", 1)[-1]
        low = cname.lower()
        if "FactoryConnection" in ch.type_path:
            if low.startswith("input"):
                solid_in.append((_trailing_num(cname), cref))
            elif low.startswith("output"):
                solid_out.append((_trailing_num(cname), cref))
        elif "PipeConnection" in ch.type_path:
            if "input" in low:
                fluid_in.append((_trailing_num(cname), cref))
            elif "output" in low:
                fluid_out.append((_trailing_num(cname), cref))
            else:
                # Generic FGPipeConnectionFactory (e.g. Particle Accelerator / Converter):
                # classify by connected node position on perpendicular axis
                _, n_inst = walk_to_node(cref)
                if n_inst and n_inst in by_inst:
                    npos = by_inst[n_inst][0].translation
                    is_in = (npos[0] < 0) if axis == 1 else (npos[1] > 0)
                    if is_in:
                        fluid_in.append((_trailing_num(cname), cref))
                    else:
                        fluid_out.append((_trailing_num(cname), cref))

    solid_in.sort()
    solid_out.sort()
    fluid_in.sort()
    fluid_out.sort()

    n_solid_in = sum(1 for x in plan.inputs if x.get("form", "RF_SOLID") == "RF_SOLID")
    n_fluid_in = sum(1 for x in plan.inputs if x.get("form", "RF_SOLID") in ("RF_LIQUID", "RF_GAS"))
    n_solid_out = sum(1 for x in plan.outputs if x.get("form", "RF_SOLID") == "RF_SOLID")
    n_fluid_out = sum(1 for x in plan.outputs if x.get("form", "RF_SOLID") in ("RF_LIQUID", "RF_GAS"))

    to_prune_ports: list[str] = []
    to_prune_ports.extend(c for _, c in solid_in[n_solid_in:])
    to_prune_ports.extend(c for _, c in fluid_in[n_fluid_in:])
    to_prune_ports.extend(c for _, c in solid_out[n_solid_out:])
    to_prune_ports.extend(c for _, c in fluid_out[n_fluid_out:])

    pruned_actors: set[str] = set()
    pruned_ports: set[str] = set(to_prune_ports)
    stubs_by_node: dict[str, list[str]] = {}
    for s in stubs:
        stubs_by_node.setdefault(s["node_inst"], []).append(s["stub_inst"])

    for p_comp in to_prune_ports:
        branch_actors, node_inst = walk_to_node(p_comp)
        pruned_actors.update(branch_actors)
        if node_inst:
            pruned_actors.update(stubs_by_node.get(node_inst, []))

    return pruned_actors, pruned_ports


def tile_from_template(
    recipe: dict[str, Any],
    plan: ProductionPlan,
    metadata: dict[str, Any],
    reverse_inputs: bool = False,
    reverse_outputs: bool = False,
    lanes: int = 1,
) -> BlueprintFile:
    b_cls = recipe["building_class"]
    if b_cls not in TEMPLATE_SPECS:
        raise ValueError(
            f"No Machine_ref template available for {recipe['building_name']} ({b_cls})."
        )

    tpl_name, pitch, row_pitch = TEMPLATE_SPECS[b_cls]
    tpl_path = MACHINE_REF_DIR / tpl_name
    if not tpl_path.exists():
        raise FileNotFoundError(f"Template not found: {tpl_path}")

    tpl_bp = BlueprintFile.from_bytes(tpl_path.read_bytes())
    axis, stubs = _find_stub_info(tpl_bp)
    pruned_actors, pruned_machine_ports = _find_pruned_branch(tpl_bp, axis, stubs, recipe, plan)
    perp_axis = 1 - axis

    belt_meta = plan.recommended_belt
    belt_tier = int(belt_meta["tier"])
    lift_asset, lift_recipe = _lift_paths(belt_tier)

    # Check if any fluid flow exceeds Mk.1 pipe (300 m3/min)
    fluid_flows = [
        x["total_rate_per_min"]
        for x in (plan.inputs + plan.outputs)
        if x.get("form", "RF_SOLID") in ("RF_LIQUID", "RF_GAS")
    ]
    use_mk2_pipe = any(f > 300.0 + 1e-3 for f in fluid_flows)
    pipe_asset = PIPELINE_MK2_PATH if use_mk2_pipe else PIPELINE_MK1_PATH
    pipe_recipe = PIPELINE_MK2_RECIPE if use_mk2_pipe else PIPELINE_MK1_RECIPE

    # Group stubs by node_inst and direction (+1 vs -1)
    # Tiling goes in -axis direction: cell 0 at 0, cell 1 at -pitch, cell 2 at -2*pitch, ...
    # So between cell i and cell i+1:
    #   cell i's -1 stub is omitted, cell (i+1)'s +1 stub is omitted
    #   and cell i's -1 node port connects to cell (i+1)'s +1 node port.
    stubs_by_inst = {s["stub_inst"]: s for s in stubs if s["stub_inst"] not in pruned_actors}
    node_ports: dict[str, dict[int, dict[str, Any]]] = {}
    node_reversed: dict[str, bool] = {}
    for s in stubs:
        if s["stub_inst"] in pruned_actors or s["node_inst"] in pruned_actors:
            continue
        n_inst = s["node_inst"]
        node_ports.setdefault(n_inst, {})[s["direction"]] = s
        if n_inst not in node_reversed:
            npos = s["node_pos"]
            is_input_side = (npos[0] < 0) if axis == 1 else (npos[1] > 0)
            node_reversed[n_inst] = reverse_inputs if is_input_side else reverse_outputs

    # Split machines across N parallel lanes (rows)
    n_machines = plan.machine_count
    num_lanes = max(1, min(lanes, n_machines))
    per_lane = math.ceil(n_machines / num_lanes)

    actor_headers: list[BlueprintObjectHeader] = []
    actor_bodies: list[BlueprintObjectBody] = []
    comp_headers: list[BlueprintObjectHeader] = []
    comp_bodies: list[BlueprintObjectBody] = []

    # Track cloned components by instance_name for connection updates
    comp_by_inst: dict[str, tuple[BlueprintObjectHeader, BlueprintObjectBody]] = {}
    cell_nodes: list[dict[str, dict[str, Any]]] = []
    cell_poles: list[tuple[str, tuple[float, float, float]] | None] = []

    # Find template pole & sample belt/pipe headers/bodies for inter-cell links
    tpl_pole_inst = next(
        (h.instance_name for h in tpl_bp.headers if h.obj_type == 1 and "PowerPole" in h.type_path),
        None,
    )
    tpl_main_inst = tpl_bp.headers[0].instance_name
    inter_counter = 0

    def alloc_inter_inst(prefix: str) -> str:
        nonlocal inter_counter
        inter_counter += 1
        return f"Persistent_Level:PersistentLevel.{prefix}_inter_{inter_counter}"

    # Determine which cells belong to which lane
    rows: list[list[int]] = []
    cell_coords: list[tuple[int, int]] = []
    for idx in range(n_machines):
        r_idx = idx // per_lane
        c_idx = idx % per_lane
        if r_idx >= len(rows):
            rows.append([])
        rows[r_idx].append(idx)
        cell_coords.append((r_idx, c_idx))

    for idx in range(n_machines):
        r_idx, c_idx = cell_coords[idx]
        is_row_start = c_idx == 0
        is_row_end = c_idx == len(rows[r_idx]) - 1

        dx = -c_idx * pitch if axis == 0 else r_idx * row_pitch
        dy = -c_idx * pitch if axis == 1 else r_idx * row_pitch
        dz = 0.0

        # Build inst_map for all objects in template (keep <actor>__c{idx}.<comp> format)
        inst_map: dict[str, str] = {}
        for h in tpl_bp.headers:
            if h.obj_type == 1:
                inst_map[h.instance_name] = f"{h.instance_name}__c{idx}"
            else:
                actor_part, comp_part = h.instance_name.rsplit(".", 1)
                if node_reversed.get(actor_part, False) and ("Splitter" in actor_part or "Merger" in actor_part):
                    swap_map = {
                        "Input1": "Output1",
                        "Output1": "Input1",
                        "Output2": "Output3",
                        "Output3": "Output2",
                        "Input2": "InPut3",
                        "InPut3": "Input2",
                    }
                    comp_part = swap_map.get(comp_part, comp_part)
                inst_map[h.instance_name] = f"{actor_part}__c{idx}.{comp_part}"

        # Omit all open stub belts/pipes AND any pruned unused port branches
        omitted_actors: set[str] = set(stubs_by_inst.keys()) | pruned_actors
        omitted_node_ports: set[str] = (
            {s["node_port_inst"] for s in stubs_by_inst.values()} | pruned_machine_ports
        )

        # Clone actors and components
        for orig_h, orig_b in zip(tpl_bp.headers, tpl_bp.bodies):
            if orig_h.obj_type == 1:
                if orig_h.instance_name in omitted_actors:
                    continue
                h = copy.deepcopy(orig_h)
                b = copy.deepcopy(orig_b)
                h.instance_name = inst_map[orig_h.instance_name]
                h.translation = (
                    orig_h.translation[0] + dx,
                    orig_h.translation[1] + dy,
                    orig_h.translation[2] + dz,
                )
                if node_reversed.get(orig_h.instance_name, False) and ("Splitter" in h.type_path or "Merger" in h.type_path):
                    # Rotate 180 degrees around Z: (0,0,z,w) * (0,0,1,0) = (0,0,w,-z)
                    rx, ry, rz, rw = h.rotation
                    h.rotation = (rx, ry, rw, -rz)
                b.component_refs = [
                    (lvl, inst_map.get(ref, ref)) for lvl, ref in b.component_refs
                ]
                _rewrite_obj_props(b.properties, inst_map)

                # Swap belt / lift / pipe tiers
                if "ConveyorBelt" in h.type_path:
                    h.type_path = belt_meta["asset_path"]
                    _set_prop(b.properties, make_object_prop("mBuiltWithRecipe", "", belt_meta["recipe_path"]))
                elif "ConveyorLift" in h.type_path:
                    h.type_path = lift_asset
                    _set_prop(b.properties, make_object_prop("mBuiltWithRecipe", "", lift_recipe))
                elif "Pipeline_C" in h.type_path:
                    h.type_path = pipe_asset
                    _set_prop(b.properties, make_object_prop("mBuiltWithRecipe", "", pipe_recipe))
                elif "PowerLine" in h.type_path:
                    for p in b.properties:
                        if p.name == "mWireInstances":
                            _shift_wire_instances(p, h.translation)
                    if len(b.trailing_bytes) >= 12:
                        tr = BinaryReader(b.trailing_bytes)
                        _z = tr.u32()
                        l1, r1 = tr.fobj_ref()
                        l2, r2 = tr.fobj_ref()
                        tw = BinaryWriter()
                        tw.u32(_z)
                        tw.fobj_ref((l1, inst_map.get(r1, r1)))
                        tw.fobj_ref((l2, inst_map.get(r2, r2)))
                        b.trailing_bytes = tw.to_bytes()

                # Set recipe & clock speed on the main machine (generators have no mCurrentRecipe)
                if orig_h.instance_name == tpl_main_inst:
                    potential = round(plan.clock_speed_pct / 100.0, 6)
                    if not recipe.get("is_power"):
                        _set_prop(b.properties, make_object_prop("mCurrentRecipe", "", recipe["asset_path"]))
                    _set_prop(b.properties, make_float_prop("mCurrentPotential", potential))
                    _set_prop(b.properties, make_float_prop("mPendingPotential", potential))

                actor_headers.append(h)
                actor_bodies.append(b)
            else:
                # Skip components belonging to omitted/pruned actors
                parent_inst = orig_h.instance_name.rsplit(".", 1)[0]
                if parent_inst in omitted_actors:
                    continue
                h = copy.deepcopy(orig_h)
                b = copy.deepcopy(orig_b)
                h.instance_name = inst_map[orig_h.instance_name]
                if b.parent_ref is not None:
                    b.parent_ref = (b.parent_ref[0], inst_map.get(b.parent_ref[1], b.parent_ref[1]))
                _rewrite_obj_props(b.properties, inst_map)
                if orig_h.instance_name in omitted_node_ports:
                    _remove_prop(b.properties, "mConnectedComponent")
                comp_headers.append(h)
                comp_bodies.append(b)
                comp_by_inst[h.instance_name] = (h, b)

        # Record cloned node ports for inter-cell manifold linking
        c_nodes: dict[str, dict[str, Any]] = {}
        for node_inst, dirs in node_ports.items():
            c_nodes[node_inst] = {}
            for d_val, s in dirs.items():
                np_pos = (
                    s["node_pos"][0] + dx + (100.0 * d_val if axis == 0 else 0.0),
                    s["node_pos"][1] + dy + (100.0 * d_val if axis == 1 else 0.0),
                    s["node_pos"][2] + dz,
                )
                c_nodes[node_inst][str(d_val)] = {
                    "port_inst": inst_map[s["node_port_inst"]],
                    "pos": np_pos,
                    "kind": s["kind"],
                }
        cell_nodes.append(c_nodes)

        # Record cloned power pole
        if tpl_pole_inst is not None:
            pole_hdr, pole_body = next(
                (h, b) for h, b in zip(actor_headers, actor_bodies) if h.instance_name == inst_map[tpl_pole_inst]
            )
            pole_comp = next(
                ref for _, ref in pole_body.component_refs
                if ref in comp_by_inst and "PowerConnection" in comp_by_inst[ref][0].type_path
            )
            pole_pos = (
                pole_hdr.translation[0],
                pole_hdr.translation[1],
                pole_hdr.translation[2] + 700.0,
            )
            cell_poles.append((pole_comp, pole_pos))
        else:
            cell_poles.append(None)

    def add_inter_link(
        kind: str,
        comp_a: str,
        pos_a: tuple[float, float, float],
        comp_b: str,
        pos_b: tuple[float, float, float],
    ) -> None:
        if kind == "belt":
            inst = alloc_inter_inst(belt_meta["class_name"])
            type_path = belt_meta["asset_path"]
            recipe_path = belt_meta["recipe_path"]
            p0_name, p1_name = "ConveyorAny0", "ConveyorAny1"
            comp_type = "/Script/FactoryGame.FGFactoryConnectionComponent"
        else:
            cls_short = "Build_PipelineMK2_C" if use_mk2_pipe else "Build_Pipeline_C"
            inst = alloc_inter_inst(cls_short)
            type_path = pipe_asset
            recipe_path = pipe_recipe
            p0_name, p1_name = "PipelineConnection0", "PipelineConnection1"
            comp_type = "/Script/FactoryGame.FGPipeConnectionComponent"

        c0_inst = f"{inst}.{p0_name}"
        c1_inst = f"{inst}.{p1_name}"

        # Create component headers/bodies
        for c_inst, target_comp in ((c0_inst, comp_a), (c1_inst, comp_b)):
            ch = BlueprintObjectHeader(
                obj_type=0,
                type_path=comp_type,
                root_object="Persistent_Level",
                instance_name=c_inst,
                flags=0x00000008,
            )
            cb = BlueprintObjectBody(
                obj_type=0,
                parent_ref=("Persistent_Level", inst),
                leading_byte=0,
                properties=[make_object_prop("mConnectedComponent", "Persistent_Level", target_comp)],
                trailing_bytes=b"\x00\x00\x00\x00",
            )
            comp_headers.append(ch)
            comp_bodies.append(cb)

        # Link node ports back to this belt/pipe
        for target_comp, self_comp in ((comp_a, c0_inst), (comp_b, c1_inst)):
            _, tb = comp_by_inst[target_comp]
            _set_prop(tb.properties, make_object_prop("mConnectedComponent", "Persistent_Level", self_comp))

        delta = (pos_b[0] - pos_a[0], pos_b[1] - pos_a[1], pos_b[2] - pos_a[2])
        props = [make_spline_data_prop((0.0, 0.0, 0.0), delta)]
        if kind == "pipe":
            # Empty mSnappedPassthroughs
            props.append(
                PropertyTag(
                    name="mSnappedPassthroughs",
                    prop_type=PropertyTypeNode("ArrayProperty", [PropertyTypeNode("ObjectProperty")]),
                    size=4,
                    flags=0,
                    raw_value=b"\x00\x00\x00\x00",
                )
            )
        props.extend([
            make_built_by_prop(),
            make_customization_prop(),
            make_object_prop("mBuiltWithRecipe", "", recipe_path),
        ])
        ah = BlueprintObjectHeader(
            obj_type=1,
            type_path=type_path,
            root_object="Persistent_Level",
            instance_name=inst,
            flags=0x00000008,
            need_transform=1,
            rotation=(0.0, 0.0, 0.0, 1.0),
            translation=pos_a,
            scale=(1.0, 1.0, 1.0),
            was_placed_in_level=0,
        )
        ab = BlueprintObjectBody(
            obj_type=1,
            parent_ref=("Persistent_Level", "Persistent_Level:PersistentLevel.BuildableSubsystem"),
            component_refs=[("Persistent_Level", c0_inst), ("Persistent_Level", c1_inst)],
            leading_byte=0,
            properties=props,
            trailing_bytes=b"\x00\x00\x00\x00",
        )
        actor_headers.append(ah)
        actor_bodies.append(ab)

    def add_inter_power_line(
        comp_a: str,
        pos_a: tuple[float, float, float],
        comp_b: str,
        pos_b: tuple[float, float, float],
    ) -> None:
        inst = alloc_inter_inst("Build_PowerLine_C")
        length = math.dist(pos_a, pos_b)
        for target_comp in (comp_a, comp_b):
            _, tb = comp_by_inst[target_comp]
            # Append inst to mWires ArrayProperty
            wires_prop = next((p for p in tb.properties if p.name == "mWires"), None)
            refs: list[tuple[str, str]] = []
            if wires_prop is not None:
                r = BinaryReader(wires_prop.raw_value)
                cnt = r.u32()
                refs = [r.fobj_ref() for _ in range(cnt)]
            refs.append(("Persistent_Level", inst))
            w = BinaryWriter()
            w.u32(len(refs))
            for ref in refs:
                w.fobj_ref(ref)
            raw = w.to_bytes()
            _set_prop(
                tb.properties,
                PropertyTag(
                    name="mWires",
                    prop_type=PropertyTypeNode("ArrayProperty", [PropertyTypeNode("ObjectProperty")]),
                    size=len(raw),
                    flags=0,
                    raw_value=raw,
                ),
            )

        wire_prop, _ = make_wire_instances_prop(pos_a, pos_b)
        props = [
            wire_prop,
            make_float_prop("mCachedLength", round(length, 4)),
            make_built_by_prop(),
            make_customization_prop(),
            make_object_prop("mBuiltWithRecipe", "", POWER_LINE_RECIPE),
        ]
        ah = BlueprintObjectHeader(
            obj_type=1,
            type_path=POWER_LINE_PATH,
            root_object="Persistent_Level",
            instance_name=inst,
            flags=0x00000008,
            need_transform=1,
            rotation=(0.0, 0.0, 0.0, 1.0),
            translation=pos_b,
            scale=(1.0, 1.0, 1.0),
            was_placed_in_level=0,
        )
        ab = BlueprintObjectBody(
            obj_type=1,
            parent_ref=("Persistent_Level", "Persistent_Level:PersistentLevel.BuildableSubsystem"),
            component_refs=[],
            leading_byte=0,
            properties=[
                make_object_prop("mConnections", "Persistent_Level", comp_a),  # placeholder? NO: mConnections is ArrayProperty!
            ],
            trailing_bytes=b"\x00\x00\x00\x00",
        )
        # PowerLine stores endpoints in trailing_bytes? Let's check: in generator.py PowerLine uses trailing_bytes!
        # Let's match generator.py's add_power_line exact format!
        tw = BinaryWriter()
        tw.u32(0)
        tw.fobj_ref(("Persistent_Level", comp_a))
        tw.fobj_ref(("Persistent_Level", comp_b))
        ab.properties = props
        ab.trailing_bytes = tw.to_bytes()
        actor_headers.append(ah)
        actor_bodies.append(ab)

    # Connect adjacent cells within each row
    for r_cells in rows:
        for i in range(len(r_cells) - 1):
            c_a = r_cells[i]
            c_b = r_cells[i + 1]
            for node_inst in node_ports:
                p_a = cell_nodes[c_a][node_inst].get("-1")
                p_b = cell_nodes[c_b][node_inst].get("1")
                if p_a and p_b:
                    if node_reversed.get(node_inst, False):
                        # Rotated 180 deg: c_b's +1 port is Output1 -> c_a's -1 port is Input1
                        add_inter_link(p_b["kind"], p_b["port_inst"], p_b["pos"], p_a["port_inst"], p_a["pos"])
                    else:
                        add_inter_link(p_a["kind"], p_a["port_inst"], p_a["pos"], p_b["port_inst"], p_b["pos"])

            pole_a = cell_poles[c_a]
            pole_b = cell_poles[c_b]
            if pole_a and pole_b:
                add_inter_power_line(pole_a[0], pole_a[1], pole_b[0], pole_b[1])

    # Connect power poles across rows
    for r_idx in range(len(rows) - 1):
        pole_a = cell_poles[rows[r_idx][0]]
        pole_b = cell_poles[rows[r_idx + 1][0]]
        if pole_a and pole_b:
            add_inter_power_line(pole_a[0], pole_a[1], pole_b[0], pole_b[1])

    # Assemble final BlueprintFile
    headers = actor_headers + comp_headers
    bodies = actor_bodies + comp_bodies

    xs = [h.translation[0] for h in actor_headers]
    ys = [h.translation[1] for h in actor_headers]
    zs = [h.translation[2] for h in actor_headers]
    dx_dim = max(1, math.ceil((max(xs) - min(xs) + 800.0) / 800.0))
    dy_dim = max(1, math.ceil((max(ys) - min(ys) + 800.0) / 800.0))
    dz_dim = max(1, math.ceil((max(zs) - min(zs) + 800.0) / 800.0))

    header_ver, save_ver, build_ver, extra_meta = get_template_header_meta()

    return BlueprintFile(
        header_version=header_ver,
        save_version=save_ver,
        build_version=build_ver,
        extra_header_bytes=extra_meta,
        dimensions=(dx_dim, dy_dim, dz_dim),
        item_costs=list(tpl_bp.item_costs),
        recipes=[] if recipe.get("is_power") else [("", recipe["asset_path"])],
        headers=headers,
        bodies=bodies,
    )
