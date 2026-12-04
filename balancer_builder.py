"""
Vertical Clos (Benes) Load Balancer Blueprint Builder.

Uses the 2-and-3 factorization and Clos stage topology from the Bene Balancer
script to build compact, multi-column N-to-N load balancers in Satisfactory.
"""

from __future__ import annotations

import math
from typing import Any

from calculator import ProductionPlan
from sbp_format import BlueprintFile

BALANCER_LANE_COUNTS = [2, 3, 4, 6, 8, 9, 12, 16, 18, 24, 27]


def factor_2_and_3(n: int) -> list[int] | None:
    if n < 2:
        return None
    factors: list[int] = []
    temp = n
    while temp % 3 == 0:
        factors.append(3)
        temp //= 3
    while temp % 2 == 0:
        factors.append(2)
        temp //= 2
    if temp != 1:
        return None
    factors.sort(reverse=True)
    return factors


def get_clos_stages(num_lanes: int) -> list[tuple[int, int]] | None:
    factors = factor_2_and_3(num_lanes)
    if not factors:
        return None
    forward_stages: list[tuple[int, int]] = []
    current_stride = 1
    for r in factors:
        forward_stages.append((r, current_stride))
        current_stride *= r
    backward_stages = list(reversed(forward_stages[:-1]))
    return forward_stages + backward_stages


def default_columns_for_lanes(clos_lanes: int) -> int:
    if clos_lanes <= 8:
        return 1
    if clos_lanes <= 16:
        return 2
    return 3


def get_balancer_recipes() -> list[dict[str, Any]]:
    """Return synthetic recipe entries for vertical Clos load balancers."""
    recipes: list[dict[str, Any]] = []
    for n in BALANCER_LANE_COUNTS:
        stages = get_clos_stages(n) or []
        factors = factor_2_and_3(n) or []
        recipes.append(
            {
                "class_name": f"LoadBalancer_{n}x{n}",
                "asset_path": f"LoadBalancer_{n}x{n}",
                "name": f"Load Balancer {n}x{n} (Vertical)",
                "is_alternate": False,
                "duration_sec": 60.0,
                "building_class": "LoadBalancer",
                "building_name": (
                    f"Clos {'×'.join(map(str, factors))} ({len(stages)} stages)"
                ),
                "building_path": "",
                "power_mw": 0.0,
                "power_exponent": 1.0,
                "ingredients": [
                    {
                        "item_path": "",
                        "class_name": "BeltLaneIn",
                        "name": f"Input Lanes ({n}x)",
                        "form": "RF_SOLID",
                        "amount": 60.0,
                        "raw_amount": 60,
                        "rate_per_min": 60.0,
                    }
                ],
                "products": [
                    {
                        "item_path": "",
                        "class_name": "BeltLaneOut",
                        "name": f"Balanced Output ({n}x)",
                        "form": "RF_SOLID",
                        "amount": 60.0,
                        "raw_amount": 60,
                        "rate_per_min": 60.0,
                    }
                ],
                "balancer_lanes": n,
                "default_columns": default_columns_for_lanes(n),
            }
        )
    return recipes


def build_vertical_balancer(
    num_lanes: int,
    plan: ProductionPlan,
    metadata: dict[str, Any],
    columns: int | None = None,
) -> BlueprintFile:
    """Build a compact, multi-column vertical Clos N-to-N balancer."""
    from generator import _BlueprintBuilder

    stages = get_clos_stages(num_lanes)
    if not stages:
        raise ValueError(f"Unsupported Clos balancer lane count: {num_lanes}")

    m_lanes = num_lanes

    cols = columns if columns is not None else default_columns_for_lanes(m_lanes)
    cols = max(1, min(cols, min(6, m_lanes)))
    lanes_per_col = math.ceil(m_lanes / cols)

    builder = _BlueprintBuilder(metadata)
    belt_meta = plan.recommended_belt

    # Minimum belt length in Satisfactory is 200cm (2m; item spacing is 120cm),
    # so 400cm center-to-center (200cm housing + 200cm belt) is the tightest legal spacing.
    col_pitch_y = 600.0
    lane_z_pitch = 200.0
    step_x = 400.0
    total_cols_x = len(stages) * 2
    total_w = (total_cols_x - 1) * step_x
    x_shift = -round((total_w / 2.0) / 100.0) * 100.0
    y_shift = -round(((cols - 1) * col_pitch_y / 2.0) / 100.0) * 100.0

    def lane_yz(lane: int) -> tuple[float, float]:
        c_idx = lane // lanes_per_col
        r_idx = lane % lanes_per_col
        return c_idx * col_pitch_y + y_shift, 100.0 + r_idx * lane_z_pitch

    prev_stage_mergers: dict[int, dict[str, Any]] = {}

    for s_idx, (r, stride) in enumerate(stages):
        # Flow goes -X (matching rot=(0,0,1,0) Input1=+100, Output1=-100)
        sp_x = -(s_idx * (step_x * 2.0) + x_shift)
        mg_x = -(s_idx * (step_x * 2.0) + step_x + x_shift)

        visited: set[int] = set()
        groups: list[list[int]] = []
        for lane in range(m_lanes):
            if lane in visited:
                continue
            base = lane - ((lane // stride) % r) * stride
            grp = sorted(base + step * stride for step in range(r))
            for l in grp:
                visited.add(l)
            groups.append(grp)

        stage_splitters: dict[int, dict[str, Any]] = {}
        stage_mergers: dict[int, dict[str, Any]] = {}

        for l in range(m_lanes):
            ly, lz = lane_yz(l)
            sp = builder.add_splitter((sp_x, ly, lz))
            mg = builder.add_merger((mg_x, ly, lz))
            stage_splitters[l] = sp
            stage_mergers[l] = mg

            # 1m belt from previous stage Merger Output1 -> Splitter Input1
            if s_idx > 0:
                prev_mg = prev_stage_mergers[l]
                builder.add_belt(
                    belt_meta,
                    prev_mg["Output1"][0],
                    prev_mg["Output1"][1],
                    sp["Input1"][0],
                    sp["Input1"][1],
                )

        # Wire r:r crossbar with real conveyor belts
        sp_off_ports = ["Output2", "Output3"]
        mg_off_ports = ["Input2", "InPut3"]
        for grp in groups:
            for src_idx, src_l in enumerate(grp):
                sp = stage_splitters[src_l]
                # Straight-through lane (1m belt)
                mg_same = stage_mergers[src_l]
                builder.add_belt(
                    belt_meta,
                    sp["Output1"][0],
                    sp["Output1"][1],
                    mg_same["Input1"][0],
                    mg_same["Input1"][1],
                )
                # Cross-lane shifts
                for shift in range(1, r):
                    dst_l = grp[(src_idx + shift) % r]
                    mg = stage_mergers[dst_l]
                    out_name = sp_off_ports[shift - 1]
                    in_name = mg_off_ports[shift - 1]
                    builder.add_belt(
                        belt_meta,
                        sp[out_name][0],
                        sp[out_name][1],
                        mg[in_name][0],
                        mg[in_name][1],
                    )

        prev_stage_mergers = stage_mergers

    bp = builder.build()
    bp.recipes = []
    return bp
