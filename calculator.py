"""
Production rate, clock speed, power draw, and conveyor belt tier calculator.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

METADATA_PATH = Path(__file__).parent / "data" / "metadata.json"


def load_metadata() -> dict[str, Any]:
    return json.loads(METADATA_PATH.read_text(encoding="utf-8"))


PIPELINE_TIERS: list[dict[str, Any]] = [
    {"tier": 1, "name": "Pipeline Mk.1", "capacity": 300},
    {"tier": 2, "name": "Pipeline Mk.2", "capacity": 600},
]


@dataclass
class ProductionPlan:
    recipe: dict[str, Any]
    machine_count: int
    clock_speed_pct: float
    total_output_per_min: float
    outputs: list[dict[str, Any]]
    inputs: list[dict[str, Any]]
    peak_solid_flow_per_min: float
    recommended_belt: dict[str, Any]
    belt_exceeds_max: bool
    peak_fluid_flow_per_min: float
    recommended_pipe: dict[str, Any] | None
    pipe_exceeds_max: bool
    power_per_machine_mw: float
    total_power_mw: float
    was_capped: bool = False
    cap_reason: str = ""
    max_output_for_caps: float | None = None


def select_belt_tier(
    flow_per_min: float, belts: list[dict[str, Any]]
) -> tuple[dict[str, Any], bool]:
    sorted_belts = sorted(belts, key=lambda b: b["capacity"])
    for b in sorted_belts:
        if b["capacity"] >= flow_per_min - 1e-6:
            return b, False
    return sorted_belts[-1], True


def select_pipe_tier(flow_per_min: float) -> tuple[dict[str, Any] | None, bool]:
    if flow_per_min <= 1e-6:
        return None, False
    for p in PIPELINE_TIERS:
        if p["capacity"] >= flow_per_min - 1e-6:
            return p, False
    return PIPELINE_TIERS[-1], True


def compute_production_plan(
    recipe: dict[str, Any],
    belts: list[dict[str, Any]],
    target_output_per_min: float | None = None,
    machine_count: int | None = None,
    clock_speed_pct: float = 100.0,
    linear_overclock: bool = False,
    max_belt_tier: int | None = None,
    max_pipe_tier: int | None = None,
) -> ProductionPlan:
    primary_out = recipe["products"][0]
    base_out_rate = float(primary_out["rate_per_min"])
    if base_out_rate <= 0:
        raise ValueError(f"Recipe {recipe['name']} has non-positive base output rate")

    if recipe.get("building_class") == "LoadBalancer":
        count = 1
        clock = 100.0
        scale = (target_output_per_min / base_out_rate) if (target_output_per_min and target_output_per_min > 0) else 1.0
    elif target_output_per_min is not None and target_output_per_min > 0:
        # Use minimum machines at <= 100% clock, or if user provided clock_speed_pct > 100 use that cap
        cap_clock = max(1.0, min(250.0, float(clock_speed_pct)))
        max_per_machine = base_out_rate * (cap_clock / 100.0)
        count = max(1, math.ceil((target_output_per_min - 1e-9) / max_per_machine))
        clock = (target_output_per_min / (count * base_out_rate)) * 100.0
        clock = max(1.0, min(250.0, round(clock, 4)))
        scale = count * (clock / 100.0)
    else:
        if machine_count is None or machine_count < 1:
            machine_count = 1
        count = int(machine_count)
        clock = max(1.0, min(250.0, float(clock_speed_pct)))
        scale = count * (clock / 100.0)

    was_capped = False
    cap_reason = ""
    max_output_for_caps: float | None = None
    if recipe.get("building_class") != "LoadBalancer":
        if max_belt_tier is not None:
            belt_obj = next((b for b in belts if int(b["tier"]) == int(max_belt_tier)), None)
            max_belt_cap = float(belt_obj["capacity"]) if belt_obj else max(float(b["capacity"]) for b in belts)
        else:
            max_belt_cap = max(float(b["capacity"]) for b in belts)

        if max_pipe_tier is not None:
            pipe_obj = next((p for p in PIPELINE_TIERS if int(p["tier"]) == int(max_pipe_tier)), None)
            max_pipe_cap = float(pipe_obj["capacity"]) if pipe_obj else float(PIPELINE_TIERS[-1]["capacity"])
        else:
            max_pipe_cap = float(PIPELINE_TIERS[-1]["capacity"])

        max_scale = float("inf")
        bottleneck_desc = ""
        bottleneck_limit = 0.0
        bottleneck_unit = ""
        bottleneck_rate = 0.0

        for item in recipe["ingredients"] + recipe["products"]:
            r100 = float(item["rate_per_min"])
            if r100 <= 0:
                continue
            form = item.get("form", "RF_SOLID")
            if form == "RF_SOLID":
                limit = max_belt_cap
                belt_tier_num = max_belt_tier if max_belt_tier is not None else 6
                unit = f"/min (Mk.{belt_tier_num} Belt cap)"
            elif form in ("RF_LIQUID", "RF_GAS"):
                limit = max_pipe_cap
                pipe_tier_num = max_pipe_tier if max_pipe_tier is not None else 2
                unit = f" m³/min (Pipeline Mk.{pipe_tier_num} cap)"
            else:
                continue
            s_lim = limit / r100
            if s_lim < max_scale:
                max_scale = s_lim
                bottleneck_desc = item["name"]
                bottleneck_limit = limit
                bottleneck_unit = unit
                bottleneck_rate = r100

        if max_scale < float("inf"):
            max_output_for_caps = round(max_scale * base_out_rate, 4)

        if scale > max_scale + 1e-6:
            was_capped = True
            req_flow = bottleneck_rate * scale
            capped_out = round(max_scale * base_out_rate, 2)
            unit_out = "MW" if recipe.get("is_power") else "/min"
            cap_reason = (
                f"{bottleneck_desc} flow ({req_flow:.1f}) exceeded {bottleneck_limit:.0f}{bottleneck_unit}. "
                f"Capped output to {capped_out:.2f} {unit_out}."
            )
            if target_output_per_min is not None and target_output_per_min > 0:
                cap_clock = max(1.0, min(250.0, float(clock_speed_pct)))
                max_per_machine = base_out_rate * (cap_clock / 100.0)
                capped_target = max_scale * base_out_rate
                count = max(1, math.ceil((capped_target - 1e-9) / max_per_machine))
                clock = max(1.0, min(250.0, round((capped_target / (count * base_out_rate)) * 100.0, 4)))
            else:
                # Machines + Clock mode: reduce machine count (or underclock 1 machine) to fit max_scale
                per_m = clock / 100.0
                if max_scale >= per_m:
                    count = max(1, math.floor(max_scale / per_m + 1e-9))
                else:
                    count = 1
                    clock = max(1.0, min(250.0, round(max_scale * 100.0, 4)))
            scale = count * (clock / 100.0)

    outputs = [
        {
            **p,
            "total_rate_per_min": round(p["rate_per_min"] * scale, 4),
            "per_machine_rate_per_min": round(p["rate_per_min"] * (clock / 100.0), 4),
        }
        for p in recipe["products"]
    ]
    inputs = [
        {
            **ing,
            "total_rate_per_min": round(ing["rate_per_min"] * scale, 4),
            "per_machine_rate_per_min": round(ing["rate_per_min"] * (clock / 100.0), 4),
        }
        for ing in recipe["ingredients"]
    ]

    solid_flows = [
        x["total_rate_per_min"]
        for x in (inputs + outputs)
        if x.get("form", "RF_SOLID") == "RF_SOLID"
    ]
    peak_solid = max(solid_flows) if solid_flows else 0.0
    belt, exceeds = select_belt_tier(peak_solid, belts)

    fluid_flows = [
        x["total_rate_per_min"]
        for x in (inputs + outputs)
        if x.get("form", "RF_SOLID") in ("RF_LIQUID", "RF_GAS")
    ]
    peak_fluid = max(fluid_flows) if fluid_flows else 0.0
    pipe, pipe_exceeds = select_pipe_tier(peak_fluid)

    base_mw = float(recipe.get("power_mw", 4.0))
    exp = 1.0 if linear_overclock else float(recipe.get("power_exponent", 1.321929))
    power_each = base_mw * ((clock / 100.0) ** exp)
    total_mw = power_each * count

    return ProductionPlan(
        recipe=recipe,
        machine_count=count,
        clock_speed_pct=round(clock, 4),
        total_output_per_min=outputs[0]["total_rate_per_min"],
        outputs=outputs,
        inputs=inputs,
        peak_solid_flow_per_min=round(peak_solid, 4),
        recommended_belt=belt,
        belt_exceeds_max=exceeds,
        peak_fluid_flow_per_min=round(peak_fluid, 4),
        recommended_pipe=pipe,
        pipe_exceeds_max=pipe_exceeds,
        power_per_machine_mw=round(power_each, 2),
        total_power_mw=round(total_mw, 2),
        was_capped=was_capped,
        cap_reason=cap_reason,
        max_output_for_caps=max_output_for_caps,
    )
