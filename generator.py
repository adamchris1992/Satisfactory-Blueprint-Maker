"""
Procedural Satisfactory Blueprint & Load Balancer Generator.

Generates multi-cell factory rows with aligned splitters, mergers, conveyor belts,
power poles/lines, exact recipe asset paths, clock speeds, and optional balanced
splitter-tree load balancer modules.
"""

from __future__ import annotations

import math
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from calculator import ProductionPlan, compute_production_plan, load_metadata
from config_store import find_blueprints_root
from sbp_format import (
    BinaryReader,
    BinaryWriter,
    BlueprintConfig,
    BlueprintFile,
    BlueprintObjectBody,
    BlueprintObjectHeader,
)
from sbp_props import (
    get_attachment_template_props,
    get_template_header_meta,
    make_built_by_prop,
    make_customization_prop,
    make_float_prop,
    make_int_prop,
    make_object_array_prop,
    make_object_prop,
    make_spline_data_prop,
    make_wire_instances_prop,
)
from template_tiler import MACHINE_REF_DIR, TEMPLATE_SPECS, _rewrite_obj_props, _shift_wire_instances, tile_from_template
from validator import BUILDING_HALF_EXTENTS, ValidationResult, validate_blueprint

FOUNDATION_STYLES: dict[str, tuple[str, str]] = {
    "ficsit": ("FICSIT Foundation", "FICSIT_Foundation_ref.sbp"),
    "concrete": ("Concrete Foundation", "Concrete_Foundation_ref.sbp"),
    "grip_metal": ("Grip Metal Foundation", "Grip_Metal_Foundation_ref.sbp"),
    "coated_concrete": ("Coated Concrete Foundation", "Coated_Concrete_Foundation_ref.sbp"),
    "asphalt": ("Asphalt Foundation", "Asphalt_Foundation_ref.sbp"),
}


def apply_foundation_layer(bp: BlueprintFile, style_key: str) -> BlueprintFile:
    """Shift all blueprint actors up by 100cm and tile 8x1 foundations underneath at Z=50."""
    if style_key not in FOUNDATION_STYLES:
        raise ValueError(f"Unknown foundation style: {style_key}")
    _, fname = FOUNDATION_STYLES[style_key]
    tpl = BlueprintFile.from_bytes((MACHINE_REF_DIR / fname).read_bytes())
    f_hdr_tpl = tpl.headers[0]
    f_body_tpl = tpl.bodies[0]

    # Compute X/Y footprint bounds and shift all existing actors up by +100cm in Z
    min_x, max_x = float("inf"), float("-inf")
    min_y, max_y = float("inf"), float("-inf")
    for h, b in zip(bp.headers, bp.bodies):
        if h.obj_type != 1:
            continue
        x, y, z = h.translation
        h.translation = (x, y, z + 100.0)
        if "PowerLine" in h.type_path:
            for p in b.properties:
                if p.name == "mWireInstances":
                    _shift_wire_instances(p, h.translation)
        cls_name = h.type_path.rsplit(".", 1)[-1]
        hx, hy, _ = BUILDING_HALF_EXTENTS.get(cls_name, (150.0, 150.0, 100.0))
        if 0.5 < abs(h.rotation[2]) < 0.9 and abs(h.rotation[3]) > 0.5:
            hx, hy = hy, hx
        cx, cy = x, y
        if cls_name == "Build_HadronCollider_C":
            cy -= 1200.0
        min_x = min(min_x, cx - hx)
        max_x = max(max_x, cx + hx)
        min_y = min(min_y, cy - hy)
        max_y = max(max_y, cy + hy)

    # Satisfactory LightweightBuildable foundations require scale=(1,1,1) on an 800cm grid.
    # Expand bounds by +400cm on each side (+1 foundation total in X and Y).
    kx_min = math.floor((min_x - 400.0 + 400.0) / 800.0)
    kx_max = math.ceil((max_x + 400.0 - 400.0) / 800.0)
    ky_min = math.floor((min_y - 400.0 + 400.0) / 800.0)
    ky_max = math.ceil((max_y + 400.0 - 400.0) / 800.0)

    import copy
    f_headers = []
    f_bodies = []
    idx = 0
    for kx in range(kx_min, kx_max + 1):
        for ky in range(ky_min, ky_max + 1):
            idx += 1
            fh = copy.deepcopy(f_hdr_tpl)
            fb = copy.deepcopy(f_body_tpl)
            fh.instance_name = f"{f_hdr_tpl.instance_name}__f{idx}"
            fh.translation = (kx * 800.0, ky * 800.0, 50.0)
            fh.scale = (1.0, 1.0, 1.0)
            f_headers.append(fh)
            f_bodies.append(fb)

    # Keep actors before components
    actors_h = [h for h in bp.headers if h.obj_type == 1]
    actors_b = [b for h, b in zip(bp.headers, bp.bodies) if h.obj_type == 1]
    comps_h = [h for h in bp.headers if h.obj_type == 0]
    comps_b = [b for h, b in zip(bp.headers, bp.bodies) if h.obj_type == 0]
    bp.headers = f_headers + actors_h + comps_h
    bp.bodies = f_bodies + actors_b + comps_b
    bp.dimensions = (
        max(1, kx_max - kx_min + 1),
        max(1, ky_max - ky_min + 1),
        max(1, bp.dimensions[2]),
    )
    return bp
from balancer_builder import build_vertical_balancer, get_balancer_recipes
from power_recipes import get_power_recipes

def list_save_blueprint_folders() -> list[str]:
    root = find_blueprints_root()
    if root is None or not root.exists():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())


def _find_live_blueprints_dir() -> Path | None:
    root = find_blueprints_root()
    if root is None:
        return None
    folders = list_save_blueprint_folders()
    if folders:
        return root / folders[0]
    return root


DEFAULT_OUTPUT_DIR = Path(__file__).parent / "output"
LIVE_BLUEPRINTS_DIR = _find_live_blueprints_dir()

SPLITTER_PATH = "/Game/FactoryGame/Buildable/Factory/CA_Splitter/Build_ConveyorAttachmentSplitter.Build_ConveyorAttachmentSplitter_C"
SPLITTER_RECIPE = "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorAttachmentSplitter.Recipe_ConveyorAttachmentSplitter_C"
MERGER_PATH = "/Game/FactoryGame/Buildable/Factory/CA_Merger/Build_ConveyorAttachmentMerger.Build_ConveyorAttachmentMerger_C"
MERGER_RECIPE = "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorAttachmentMerger.Recipe_ConveyorAttachmentMerger_C"
POWER_POLE_PATH = "/Game/FactoryGame/Buildable/Factory/PowerPoleMk1/Build_PowerPoleMk1.Build_PowerPoleMk1_C"
POWER_POLE_RECIPE = "/Game/FactoryGame/Recipes/Buildings/Recipe_PowerPoleMk1.Recipe_PowerPoleMk1_C"
POWER_LINE_PATH = "/Game/FactoryGame/Buildable/Factory/PowerLine/Build_PowerLine.Build_PowerLine_C"
POWER_LINE_RECIPE = "/Game/FactoryGame/Recipes/Buildings/Recipe_PowerLine.Recipe_PowerLine_C"

# Machine footprint & port layout (facing -Y, rot=(0,0,1,0))
MACHINE_SPECS: dict[str, dict[str, Any]] = {
    "Build_SmelterMk1_C": {
        "pitch_x": 800.0,
        "input_y": 300.0,
        "output_y": -200.0,
        "input_ports": [("Input0", 0.0)],
        "output_ports": [("Output2", 0.0)],
        "power_offset": (0.0, 0.0, 500.0),
    },
    "Build_ConstructorMk1_C": {
        "pitch_x": 1000.0,
        "input_y": 400.0,
        "output_y": -400.0,
        "input_ports": [("Input0", 0.0)],
        "output_ports": [("Output0", 0.0)],
        "power_comp": "PowerInput",
        "power_offset": (-210.0, 470.0, 687.0),
    },
    "Build_FoundryMk1_C": {
        "pitch_x": 1200.0,
        "input_y": 400.0,
        "output_y": -400.0,
        "input_ports": [("Input0", -150.0), ("Input1", 150.0)],
        "output_ports": [("Output0", 0.0)],
        "power_offset": (0.0, 0.0, 550.0),
    },
    "Build_AssemblerMk1_C": {
        "pitch_x": 1200.0,
        "input_y": 700.0,
        "output_y": -700.0,
        "input_ports": [("Input0", -150.0), ("Input1", 150.0)],
        "output_ports": [("Output0", 0.0)],
        "power_offset": (0.0, 0.0, 600.0),
    },
    "Build_ManufacturerMk1_C": {
        "pitch_x": 2000.0,
        "input_y": 900.0,
        "output_y": -900.0,
        "input_ports": [
            ("Input0", -300.0),
            ("Input1", -100.0),
            ("Input2", 100.0),
            ("Input3", 300.0),
        ],
        "output_ports": [("Output0", 0.0)],
        "power_offset": (0.0, 0.0, 700.0),
    },
    "Build_Packager_C": {
        "pitch_x": 1000.0,
        "input_y": 350.0,
        "output_y": -350.0,
        "input_ports": [("Input0", 0.0)],
        "output_ports": [("Output0", 0.0)],
        "power_offset": (0.0, 0.0, 500.0),
    },
    "Build_OilRefinery_C": {
        "pitch_x": 1200.0,
        "input_y": 950.0,
        "output_y": -950.0,
        "input_ports": [("Input0", 0.0)],
        "output_ports": [("Output0", 0.0)],
        "power_offset": (0.0, 0.0, 800.0),
    },
    "Build_Blender_C": {
        "pitch_x": 2000.0,
        "input_y": 750.0,
        "output_y": -750.0,
        "input_ports": [("Input0", -150.0), ("Input1", 150.0)],
        "output_ports": [("Output0", 0.0)],
        "power_offset": (0.0, 0.0, 750.0),
    },
    "Build_HadronCollider_C": {
        "pitch_x": 2600.0,
        "input_y": 1800.0,
        "output_y": -1800.0,
        "input_ports": [("Input0", -200.0), ("Input1", 200.0)],
        "output_ports": [("Output0", 0.0)],
        "power_offset": (0.0, 0.0, 1200.0),
    },
    "Build_Converter_C": {
        "pitch_x": 1800.0,
        "input_y": 750.0,
        "output_y": -750.0,
        "input_ports": [("Input0", -150.0), ("Input1", 150.0)],
        "output_ports": [("Output0", 0.0)],
        "power_offset": (0.0, 0.0, 900.0),
    },
    "Build_QuantumEncoder_C": {
        "pitch_x": 2400.0,
        "input_y": 2400.0,
        "output_y": -2400.0,
        "input_ports": [("Input0", -300.0), ("Input1", 0.0), ("Input2", 300.0)],
        "output_ports": [("Output0", 0.0)],
        "power_offset": (0.0, 0.0, 1100.0),
    },
}

DEFAULT_ITEM_COSTS: dict[str, list[tuple[str, int]]] = {
    SPLITTER_RECIPE: [
        ("/Game/FactoryGame/Resource/Parts/IronPlate/Desc_IronPlate.Desc_IronPlate_C", 2),
        ("/Game/FactoryGame/Resource/Parts/Cable/Desc_Cable.Desc_Cable_C", 2),
    ],
    MERGER_RECIPE: [
        ("/Game/FactoryGame/Resource/Parts/IronPlate/Desc_IronPlate.Desc_IronPlate_C", 2),
        ("/Game/FactoryGame/Resource/Parts/IronRod/Desc_IronRod.Desc_IronRod_C", 2),
    ],
    POWER_POLE_RECIPE: [
        ("/Game/FactoryGame/Resource/Parts/Wire/Desc_Wire.Desc_Wire_C", 3),
        ("/Game/FactoryGame/Resource/Parts/IronRod/Desc_IronRod.Desc_IronRod_C", 1),
        ("/Game/FactoryGame/Resource/Parts/Cement/Desc_Cement.Desc_Cement_C", 1),
    ],
    POWER_LINE_RECIPE: [
        ("/Game/FactoryGame/Resource/Parts/Cable/Desc_Cable.Desc_Cable_C", 1),
    ],
}


class _BlueprintBuilder:
    """Assembles actors, components, belts, and power lines into a BlueprintFile."""

    def __init__(self, metadata: dict[str, Any]) -> None:
        self.metadata = metadata
        self.next_id = 2146400000
        self.actor_headers: list[BlueprintObjectHeader] = []
        self.actor_bodies: list[BlueprintObjectBody] = []
        self.comp_headers: list[BlueprintObjectHeader] = []
        self.comp_bodies: list[BlueprintObjectBody] = []
        self.comp_map: dict[str, BlueprintObjectBody] = {}
        self.power_wires: dict[str, list[tuple[str, str]]] = {}
        self.used_recipes: set[str] = set()
        self.cost_totals: dict[str, int] = {}

    def _alloc_inst(self, cls_name: str) -> str:
        self.next_id += 1
        return f"Persistent_Level:PersistentLevel.{cls_name}_{self.next_id}"

    def _add_cost(self, recipe_path: str, mult: int = 1) -> None:
        self.used_recipes.add(recipe_path)
        brec = self.metadata.get("building_recipes", {}).get(recipe_path)
        if brec:
            for c in brec.get("costs", []):
                self.cost_totals[c["item_path"]] = (
                    self.cost_totals.get(c["item_path"], 0) + c["amount"] * mult
                )
        elif recipe_path in DEFAULT_ITEM_COSTS:
            for item_path, amt in DEFAULT_ITEM_COSTS[recipe_path]:
                self.cost_totals[item_path] = self.cost_totals.get(item_path, 0) + amt * mult

    def _add_comp(
        self,
        actor_inst: str,
        comp_name: str,
        type_path: str,
        props: list[Any] | None = None,
        trailing: bytes = b"\x00\x00\x00\x00\x00\x00\x00\x00",
    ) -> str:
        comp_inst = f"{actor_inst}.{comp_name}"
        hdr = BlueprintObjectHeader(
            obj_type=0,
            type_path=type_path,
            root_object="Persistent_Level",
            instance_name=comp_inst,
            flags=0x00200000,
            outer_path_name=actor_inst,
        )
        body = BlueprintObjectBody(
            obj_type=0,
            leading_byte=0,
            properties=props or [],
            trailing_bytes=trailing,
        )
        self.comp_headers.append(hdr)
        self.comp_bodies.append(body)
        self.comp_map[comp_inst] = body
        return comp_inst

    def _add_actor(
        self,
        type_path: str,
        inst_name: str,
        trans: tuple[float, float, float],
        rot: tuple[float, float, float, float],
        comp_insts: list[str],
        props: list[Any],
        trailing: bytes = b"\x00\x00\x00\x00",
    ) -> None:
        hdr = BlueprintObjectHeader(
            obj_type=1,
            type_path=type_path,
            root_object="Persistent_Level",
            instance_name=inst_name,
            flags=0x00000008,
            need_transform=1,
            rotation=rot,
            translation=trans,
            scale=(1.0, 1.0, 1.0),
            was_placed_in_level=0,
        )
        body = BlueprintObjectBody(
            obj_type=1,
            parent_ref=("Persistent_Level", "Persistent_Level:PersistentLevel.BuildableSubsystem"),
            component_refs=[("Persistent_Level", c) for c in comp_insts],
            leading_byte=0,
            properties=props,
            trailing_bytes=trailing,
        )
        self.actor_headers.append(hdr)
        self.actor_bodies.append(body)

    def add_machine(
        self,
        recipe: dict[str, Any],
        clock_speed_pct: float,
        pos: tuple[float, float, float],
    ) -> dict[str, Any]:
        b_path = recipe["building_path"]
        b_cls = recipe["building_class"]
        spec = MACHINE_SPECS.get(b_cls, MACHINE_SPECS["Build_ConstructorMk1_C"])
        inst = self._alloc_inst(b_cls)

        b_info = next(
            (b for b in self.metadata["buildings"] if b["class_name"] == b_cls), None
        )
        build_recipe = (
            b_info["build_recipe_path"]
            if b_info and b_info.get("build_recipe_path")
            else f"/Game/FactoryGame/Recipes/Buildings/Recipe_{b_cls.removeprefix('Build_').removesuffix('_C')}.Recipe_{b_cls.removeprefix('Build_').removesuffix('_C')}_C"
        )
        self._add_cost(build_recipe)

        # Standard components
        c_legs = self._add_comp(inst, "FGFactoryLegs", "/Script/FactoryGame.FGFactoryLegsComponent")
        c_pot = self._add_comp(inst, "InventoryPotential", "/Script/FactoryGame.FGInventoryComponent")
        c_pwr_info = self._add_comp(inst, "powerInfo", "/Script/FactoryGame.FGPowerInfoComponent")
        c_in_inv = self._add_comp(inst, "InputInventory", "/Script/FactoryGame.FGInventoryComponent")
        c_out_inv = self._add_comp(inst, "OutputInventory", "/Script/FactoryGame.FGInventoryComponent")
        c_pwr_name = spec.get("power_comp", "PowerConnection")
        c_pwr = self._add_comp(inst, c_pwr_name, "/Script/FactoryGame.FGPowerConnectionComponent")
        self.power_wires[c_pwr] = []

        in_ports: list[tuple[str, str, tuple[float, float, float]]] = []
        comp_list = [c_legs, c_pot, c_pwr_info, c_in_inv, c_out_inv]
        for pname, dx in spec["input_ports"]:
            cp = self._add_comp(inst, pname, "/Script/FactoryGame.FGFactoryConnectionComponent")
            comp_list.append(cp)
            in_ports.append((pname, cp, (pos[0] + dx, pos[1] + spec["input_y"], pos[2] + 100.0)))

        out_ports: list[tuple[str, str, tuple[float, float, float]]] = []
        for pname, dx in spec["output_ports"]:
            cp = self._add_comp(inst, pname, "/Script/FactoryGame.FGFactoryConnectionComponent")
            comp_list.append(cp)
            out_ports.append((pname, cp, (pos[0] + dx, pos[1] + spec["output_y"], pos[2] + 100.0)))
        comp_list.append(c_pwr)

        props = [
            make_object_prop("mInputInventory", "Persistent_Level", c_in_inv),
            make_object_prop("mOutputInventory", "Persistent_Level", c_out_inv),
            make_object_prop("mPowerInfo", "Persistent_Level", c_pwr_info),
            make_object_prop("mInventoryPotential", "Persistent_Level", c_pot),
            make_object_prop("mCurrentRecipe", "", recipe["asset_path"]),
            make_float_prop("mCurrentPotential", round(clock_speed_pct / 100.0, 6)),
            make_float_prop("mPendingPotential", round(clock_speed_pct / 100.0, 6)),
            make_built_by_prop(),
            make_customization_prop(),
            make_object_prop("mBuiltWithRecipe", "", build_recipe),
        ]
        self._add_actor(b_path, inst, pos, (0.0, 0.0, 1.0, 0.0), comp_list, props)

        po = spec["power_offset"]
        return {
            "inst": inst,
            "inputs": in_ports,
            "outputs": out_ports,
            "power_comp": c_pwr,
            "power_pos": (pos[0] + po[0], pos[1] + po[1], pos[2] + po[2]),
        }

    def add_splitter(self, pos: tuple[float, float, float]) -> dict[str, Any]:
        inst = self._alloc_inst("Build_ConveyorAttachmentSplitter_C")
        self._add_cost(SPLITTER_RECIPE)
        saved_dirs, storage_props = get_attachment_template_props("Splitter")
        c_in1 = self._add_comp(inst, "Input1", "/Script/FactoryGame.FGFactoryConnectionComponent")
        c_out1 = self._add_comp(inst, "Output1", "/Script/FactoryGame.FGFactoryConnectionComponent")
        c_out2 = self._add_comp(inst, "Output2", "/Script/FactoryGame.FGFactoryConnectionComponent")
        c_out3 = self._add_comp(inst, "Output3", "/Script/FactoryGame.FGFactoryConnectionComponent")
        c_buf = self._add_comp(inst, "StorageInventory", "/Script/FactoryGame.FGInventoryComponent", props=storage_props)
        props = [
            make_int_prop("mCurrentOutputIndex", 0),
            make_object_prop("mBufferInventory", "Persistent_Level", c_buf),
        ]
        if saved_dirs is not None:
            props.append(saved_dirs)
        props.extend([
            make_built_by_prop(),
            make_customization_prop(),
            make_object_prop("mBuiltWithRecipe", "", SPLITTER_RECIPE),
        ])
        self._add_actor(
            SPLITTER_PATH,
            inst,
            pos,
            (0.0, 0.0, 1.0, 0.0),
            [c_out2, c_buf, c_out1, c_in1, c_out3],
            props,
        )
        return {
            "inst": inst,
            "Input1": (c_in1, (pos[0] + 100.0, pos[1], pos[2])),
            "Output1": (c_out1, (pos[0] - 100.0, pos[1], pos[2])),
            "Output2": (c_out2, (pos[0], pos[1] - 100.0, pos[2])),
            "Output3": (c_out3, (pos[0], pos[1] + 100.0, pos[2])),
        }

    def add_merger(self, pos: tuple[float, float, float]) -> dict[str, Any]:
        inst = self._alloc_inst("Build_ConveyorAttachmentMerger_C")
        self._add_cost(MERGER_RECIPE)
        saved_dirs, storage_props = get_attachment_template_props("Merger")
        c_in1 = self._add_comp(inst, "Input1", "/Script/FactoryGame.FGFactoryConnectionComponent")
        c_in2 = self._add_comp(inst, "Input2", "/Script/FactoryGame.FGFactoryConnectionComponent")
        c_in3 = self._add_comp(inst, "InPut3", "/Script/FactoryGame.FGFactoryConnectionComponent")
        c_out1 = self._add_comp(inst, "Output1", "/Script/FactoryGame.FGFactoryConnectionComponent")
        c_buf = self._add_comp(inst, "StorageInventory", "/Script/FactoryGame.FGInventoryComponent", props=storage_props)
        props = [
            make_int_prop("mCurrentInputIndex", 0),
            make_object_prop("mBufferInventory", "Persistent_Level", c_buf),
        ]
        if saved_dirs is not None:
            props.append(saved_dirs)
        props.extend([
            make_built_by_prop(),
            make_customization_prop(),
            make_object_prop("mBuiltWithRecipe", "", MERGER_RECIPE),
        ])
        self._add_actor(
            MERGER_PATH,
            inst,
            pos,
            (0.0, 0.0, 1.0, 0.0),
            [c_in3, c_buf, c_in1, c_out1, c_in2],
            props,
        )
        return {
            "inst": inst,
            "Input1": (c_in1, (pos[0] + 100.0, pos[1], pos[2])),
            "Input2": (c_in2, (pos[0], pos[1] - 100.0, pos[2])),
            "InPut3": (c_in3, (pos[0], pos[1] + 100.0, pos[2])),
            "Output1": (c_out1, (pos[0] - 100.0, pos[1], pos[2])),
        }

    def connect_direct(self, comp_a: str, comp_b: str) -> None:
        """Connect two FGFactoryConnectionComponents directly tip-to-tip."""
        self.comp_map[comp_a].properties.append(
            make_object_prop("mConnectedComponent", "Persistent_Level", comp_b)
        )
        self.comp_map[comp_b].properties.append(
            make_object_prop("mConnectedComponent", "Persistent_Level", comp_a)
        )

    def add_belt(
        self,
        belt_meta: dict[str, Any],
        src_comp: str,
        src_pos: tuple[float, float, float],
        dst_comp: str,
        dst_pos: tuple[float, float, float],
        waypoints: list[tuple[float, float, float]] | None = None,
    ) -> str:
        cls_name = belt_meta["class_name"]
        inst = self._alloc_inst(cls_name)
        self._add_cost(belt_meta["recipe_path"])

        c0 = self._add_comp(
            inst,
            "ConveyorAny0",
            "/Script/FactoryGame.FGFactoryConnectionComponent",
            props=[make_object_prop("mConnectedComponent", "Persistent_Level", src_comp)],
        )
        c1 = self._add_comp(
            inst,
            "ConveyorAny1",
            "/Script/FactoryGame.FGFactoryConnectionComponent",
            props=[make_object_prop("mConnectedComponent", "Persistent_Level", dst_comp)],
        )

        # Link back from src_comp -> c0 and dst_comp -> c1
        self.comp_map[src_comp].properties.append(
            make_object_prop("mConnectedComponent", "Persistent_Level", c0)
        )
        self.comp_map[dst_comp].properties.append(
            make_object_prop("mConnectedComponent", "Persistent_Level", c1)
        )

        # Relative spline coordinates from belt actor origin (= src_pos)
        if waypoints:
            from sbp_props import make_multi_spline_data_prop

            pts = [(0.0, 0.0, 0.0)] + [
                (p[0] - src_pos[0], p[1] - src_pos[1], p[2] - src_pos[2]) for p in waypoints
            ] + [(dst_pos[0] - src_pos[0], dst_pos[1] - src_pos[1], dst_pos[2] - src_pos[2])]
            spline_prop = make_multi_spline_data_prop(pts)
        else:
            dx = dst_pos[0] - src_pos[0]
            dy = dst_pos[1] - src_pos[1]
            dz = dst_pos[2] - src_pos[2]
            spline_prop = make_spline_data_prop((0.0, 0.0, 0.0), (dx, dy, dz))
        props = [
            spline_prop,
            make_built_by_prop(),
            make_customization_prop(),
            make_object_prop("mBuiltWithRecipe", "", belt_meta["recipe_path"]),
        ]
        self._add_actor(
            belt_meta["asset_path"],
            inst,
            src_pos,
            (0.0, 0.0, 0.0, 1.0),
            [c1, c0],
            props,
            trailing=b"\x00\x00\x00\x00\x00\x00\x00\x00",
        )
        return inst

    def add_power_pole(self, pos: tuple[float, float, float]) -> dict[str, Any]:
        inst = self._alloc_inst("Build_PowerPoleMk1_C")
        self._add_cost(POWER_POLE_RECIPE)
        c_pwr = self._add_comp(inst, "PowerConnection", "/Script/FactoryGame.FGPowerConnectionComponent")
        self.power_wires[c_pwr] = []
        props = [
            make_built_by_prop(),
            make_customization_prop(),
            make_object_prop("mBuiltWithRecipe", "", POWER_POLE_RECIPE),
        ]
        self._add_actor(POWER_POLE_PATH, inst, pos, (0.0, 0.0, 1.0, 0.0), [c_pwr], props)
        return {
            "inst": inst,
            "power_comp": c_pwr,
            "power_pos": (pos[0], pos[1], pos[2] + 700.0),
        }

    def add_power_line(
        self,
        comp1: str,
        pos1: tuple[float, float, float],
        comp2: str,
        pos2: tuple[float, float, float],
    ) -> str:
        inst = self._alloc_inst("Build_PowerLine_C")
        self._add_cost(POWER_LINE_RECIPE)
        wire_prop, length = make_wire_instances_prop(pos1, pos2)
        props = [
            wire_prop,
            make_float_prop("mCachedLength", length),
            make_built_by_prop(),
            make_customization_prop(),
            make_object_prop("mBuiltWithRecipe", "", POWER_LINE_RECIPE),
        ]
        tw = BinaryWriter()
        tw.u32(0)
        tw.fobj_ref(("Persistent_Level", comp1))
        tw.fobj_ref(("Persistent_Level", comp2))
        self._add_actor(
            POWER_LINE_PATH,
            inst,
            pos2,
            (0.0, 0.0, 0.0, 1.0),
            [],
            props,
            trailing=tw.to_bytes(),
        )
        self.power_wires[comp1].append(("Persistent_Level", inst))
        self.power_wires[comp2].append(("Persistent_Level", inst))
        return inst

    def build(self) -> BlueprintFile:
        # Flush mWires onto PowerConnection components
        for c_inst, refs in self.power_wires.items():
            if refs:
                self.comp_map[c_inst].properties.append(
                    make_object_array_prop("mWires", refs)
                )

        all_headers = self.actor_headers + self.comp_headers
        all_bodies = self.actor_bodies + self.comp_bodies

        # Compute bounding box in foundations (800 cm = 1 foundation)
        xs = [h.translation[0] for h in self.actor_headers] or [0.0]
        ys = [h.translation[1] for h in self.actor_headers] or [0.0]
        zs = [h.translation[2] for h in self.actor_headers] or [0.0]
        dx = max(4, math.ceil((max(xs) - min(xs) + 1600.0) / 800.0))
        dy = max(4, math.ceil((max(ys) - min(ys) + 1600.0) / 800.0))
        dz = max(4, math.ceil((max(zs) + 1600.0) / 800.0))

        hdr_ver, save_ver, build_ver, extra_hdr = get_template_header_meta()
        item_costs = [("", ipath, amt) for ipath, amt in sorted(self.cost_totals.items())]
        recipes = [("", rpath) for rpath in sorted(self.used_recipes)]

        return BlueprintFile(
            header_version=hdr_ver,
            save_version=save_ver,
            build_version=build_ver,
            dimensions=(dx, dy, dz),
            item_costs=item_costs,
            recipes=recipes,
            extra_header_bytes=extra_hdr,
            headers=all_headers,
            bodies=all_bodies,
        )


def _attach_splitter_tree(
    builder: _BlueprintBuilder,
    belt_meta: dict[str, Any],
    targets: list[tuple[str, tuple[float, float, float]]],
    base_y: float,
    stage: int = 0,
) -> None:
    """Recursively build a balanced 1-to-N splitter tree feeding targets."""
    if len(targets) <= 1:
        return
    if len(targets) <= 3:
        xs = [t[1][0] for t in targets]
        cx = round(sum(xs) / len(xs) / 100.0) * 100.0
        sp = builder.add_splitter((cx, base_y + stage * 400.0, 100.0))
        out_keys = ["Output1", "Output2", "Output3"]
        for idx, (t_comp, t_pos) in enumerate(targets):
            s_comp, s_pos = sp[out_keys[idx]]
            builder.add_belt(belt_meta, s_comp, s_pos, t_comp, t_pos)
        return

    # Split into 2 or 3 balanced groups
    groups_n = 3 if len(targets) >= 5 else 2
    chunk = math.ceil(len(targets) / groups_n)
    groups = [targets[i : i + chunk] for i in range(0, len(targets), chunk)]
    xs = [t[1][0] for t in targets]
    cx = round(sum(xs) / len(xs) / 100.0) * 100.0
    root_sp = builder.add_splitter((cx, base_y + (stage + 1) * 400.0, 100.0))
    out_keys = ["Output1", "Output2", "Output3"]
    for g_idx, grp in enumerate(groups):
        if len(grp) == 1:
            s_comp, s_pos = root_sp[out_keys[g_idx]]
            builder.add_belt(belt_meta, s_comp, s_pos, grp[0][0], grp[0][1])
        else:
            sub_xs = [t[1][0] for t in grp]
            sub_cx = round(sum(sub_xs) / len(sub_xs) / 100.0) * 100.0
            sub_sp = builder.add_splitter((sub_cx, base_y + stage * 400.0, 100.0))
            s_comp, s_pos = root_sp[out_keys[g_idx]]
            builder.add_belt(belt_meta, s_comp, s_pos, sub_sp["Input1"][0], sub_sp["Input1"][1])
            for m_idx, (t_comp, t_pos) in enumerate(grp):
                if m_idx < 3:
                    sc, sp_pos = sub_sp[out_keys[m_idx]]
                    builder.add_belt(belt_meta, sc, sp_pos, t_comp, t_pos)


@dataclass
class GenerationResult:
    blueprint_name: str
    sbp_path: Path
    sbpcfg_path: Path
    plan: ProductionPlan
    validation: ValidationResult
    dimensions: tuple[int, int, int]
    object_count: int


def generate_blueprint(
    recipe_class: str,
    blueprint_name: str = "Custom Blueprint",
    target_output_per_min: float | None = None,
    machine_count: int | None = None,
    clock_speed_pct: float = 100.0,
    include_load_balancer: bool = False,
    balancer_columns: int | None = None,
    reverse_inputs: bool = False,
    reverse_outputs: bool = False,
    linear_overclock: bool = False,
    max_belt_tier: int | None = None,
    max_pipe_tier: int | None = None,
    foundation_style: str | None = None,
    lanes: int = 1,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    metadata: dict[str, Any] | None = None,
    return_level: bool = False,
) -> GenerationResult:
    meta = metadata or load_metadata()
    all_recipes = list(meta["recipes"]) + get_balancer_recipes() + get_power_recipes()
    recipe = next(
        (r for r in all_recipes if r["class_name"] == recipe_class or r["asset_path"] == recipe_class),
        None,
    )
    if recipe is None:
        raise ValueError(f"Unknown recipe: {recipe_class}")

    plan = compute_production_plan(
        recipe=recipe,
        belts=meta["conveyor_belts"],
        target_output_per_min=target_output_per_min,
        machine_count=machine_count,
        clock_speed_pct=clock_speed_pct,
        linear_overclock=linear_overclock,
        max_belt_tier=max_belt_tier,
        max_pipe_tier=max_pipe_tier,
    )

    if recipe.get("building_class") == "LoadBalancer":
        bp = build_vertical_balancer(
            int(recipe["balancer_lanes"]), plan, meta, columns=balancer_columns
        )
    elif not include_load_balancer and recipe["building_class"] in TEMPLATE_SPECS:
        bp = tile_from_template(
            recipe,
            plan,
            meta,
            reverse_inputs=reverse_inputs,
            reverse_outputs=reverse_outputs,
            lanes=lanes,
        )
    else:
        builder = _BlueprintBuilder(meta)
        spec = MACHINE_SPECS.get(recipe["building_class"], MACHINE_SPECS["Build_ConstructorMk1_C"])
        pitch_x = spec["pitch_x"]
        belt_meta = plan.recommended_belt

        # Center the row around X=0
        start_x = -((plan.machine_count - 1) * pitch_x) / 2.0
        machines: list[dict[str, Any]] = []
        for i in range(plan.machine_count):
            mx = round((start_x + i * pitch_x) / 100.0) * 100.0
            machines.append(builder.add_machine(recipe, plan.clock_speed_pct, (mx, 0.0, 0.0)))

        # Solid inputs: manifold splitters (or load-balanced splitter tree)
        solid_inputs = [ing for ing in plan.inputs if ing.get("form", "RF_SOLID") == "RF_SOLID"]
        for k in range(min(len(solid_inputs), len(spec["input_ports"]))):
            if include_load_balancer and plan.machine_count >= 2:
                targets = [(m["inputs"][k][1], m["inputs"][k][2]) for m in machines]
                _attach_splitter_tree(builder, belt_meta, targets, spec["input_y"] + 500.0 + k * 900.0)
            else:
                prev_sp = None
                for m in machines:
                    _, port_comp, port_pos = m["inputs"][k]
                    sp_pos = (port_pos[0], spec["input_y"] + 500.0 + k * 400.0, 100.0)
                    sp = builder.add_splitter(sp_pos)
                    builder.add_belt(belt_meta, sp["Output2"][0], sp["Output2"][1], port_comp, port_pos)
                    if prev_sp is not None:
                        # Splitter faces -Y: Input1 is at +X, Output1 is at -X, so flow goes +X -> -X
                        builder.add_belt(
                            belt_meta,
                            sp["Output1"][0],
                            sp["Output1"][1],
                            prev_sp["Input1"][0],
                            prev_sp["Input1"][1],
                        )
                    prev_sp = sp

        # Solid outputs: merger manifold
        solid_outputs = [out for out in plan.outputs if out.get("form", "RF_SOLID") == "RF_SOLID"]
        if solid_outputs and spec["output_ports"]:
            prev_mg = None
            for m in machines:
                _, port_comp, port_pos = m["outputs"][0]
                mg_pos = (port_pos[0], spec["output_y"] - 600.0, 100.0)
                mg = builder.add_merger(mg_pos)
                builder.add_belt(belt_meta, port_comp, port_pos, mg["InPut3"][0], mg["InPut3"][1])
                if prev_mg is not None:
                    # Merger faces -Y: Input1 is at +X, Output1 is at -X, so flow goes +X -> -X
                    builder.add_belt(
                        belt_meta,
                        mg["Output1"][0],
                        mg["Output1"][1],
                        prev_mg["Input1"][0],
                        prev_mg["Input1"][1],
                    )
                prev_mg = mg

        # Power poles & power lines (1 pole per 2 machines)
        poles: list[dict[str, Any]] = []
        for i in range(0, len(machines), 2):
            group = machines[i : i + 2]
            px = round(sum(m["power_pos"][0] for m in group) / len(group) / 100.0) * 100.0 - 200.0
            py = spec["input_y"] + 200.0
            pole = builder.add_power_pole((px, py, 0.0))
            poles.append(pole)
            for m in group:
                builder.add_power_line(
                    m["power_comp"], m["power_pos"], pole["power_comp"], pole["power_pos"]
                )
        for i in range(len(poles) - 1):
            builder.add_power_line(
                poles[i]["power_comp"],
                poles[i]["power_pos"],
                poles[i + 1]["power_comp"],
                poles[i + 1]["power_pos"],
            )

        bp = builder.build()

    if return_level:
        # Multi-level mode: return the raw (foundation-less) level for stacking
        validation = validate_blueprint(bp, plan, meta)
        if not validation.ok:
            raise ValueError(f"{recipe['name']}: validation failed: {validation.errors}")
        return bp, plan, recipe, validation

    if foundation_style:
        bp = apply_foundation_layer(bp, foundation_style)

    validation = validate_blueprint(bp, plan, meta)
    if not validation.ok:
        raise ValueError(f"Blueprint validation failed: {validation.errors}")

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = blueprint_name.strip() or "Custom Blueprint"
    sbp_path = output_dir / f"{safe_name}.sbp"
    sbpcfg_path = output_dir / f"{safe_name}.sbpcfg"

    cfg = BlueprintConfig(
        description=(
            f"{recipe['name']} | {plan.machine_count}x {recipe['building_name']} "
            f"@ {plan.clock_speed_pct:.1f}% = {plan.total_output_per_min:.1f}/min"
        )
    )

    sbp_path.write_bytes(bp.to_bytes())
    sbpcfg_path.write_bytes(cfg.to_bytes())

    return GenerationResult(
        blueprint_name=safe_name,
        sbp_path=sbp_path,
        sbpcfg_path=sbpcfg_path,
        plan=plan,
        validation=validation,
        dimensions=bp.dimensions,
        object_count=len(bp.headers),
    )


def _estimate_level_height(bp: BlueprintFile) -> float:
    """Return the maximum local Z height (cm above floor Z=0) of actors in a level."""
    max_h = 400.0
    for h in bp.headers:
        if h.obj_type != 1:
            continue
        cls_name = h.type_path.rsplit(".", 1)[-1]
        z = h.translation[2]
        if cls_name in BUILDING_HALF_EXTENTS:
            top = z + 2.0 * BUILDING_HALF_EXTENTS[cls_name][2]
        elif "PowerPole" in cls_name:
            top = z + 700.0
        else:
            top = z + 200.0
        if top > max_h:
            max_h = top
    return max_h


def generate_multi_level_blueprint(
    levels: list[dict[str, Any]],
    blueprint_name: str = "Multi-Level Tower",
    foundation_style: str = "ficsit",
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Stack multiple generated blueprints into a vertical tower.
    Foundation layers follow 1, 5, 9, 13, ... (+400cm Z steps), skipping any
    layer that would clip the level below.
    """
    import copy

    if not levels:
        raise ValueError("Multi-level queue is empty.")
    if not foundation_style or foundation_style not in FOUNDATION_STYLES:
        foundation_style = "ficsit"

    meta = metadata or load_metadata()
    _, fname = FOUNDATION_STYLES[foundation_style]
    f_tpl = BlueprintFile.from_bytes((MACHINE_REF_DIR / fname).read_bytes())
    f_hdr_tpl = f_tpl.headers[0]
    f_body_tpl = f_tpl.bodies[0]

    built_levels: list[tuple[BlueprintFile, ProductionPlan, dict[str, Any]]] = []
    min_x, max_x = float("inf"), float("-inf")
    min_y, max_y = float("inf"), float("-inf")

    for lv in levels:
        bp_lv, plan_lv, recipe_lv, _ = generate_blueprint(
            recipe_class=lv["recipe_class"],
            blueprint_name=blueprint_name,
            target_output_per_min=lv.get("target_output_per_min"),
            machine_count=lv.get("machine_count"),
            clock_speed_pct=lv.get("clock_speed_pct", 100.0),
            include_load_balancer=False,
            balancer_columns=lv.get("balancer_columns"),
            reverse_inputs=bool(lv.get("reverse_inputs", False)),
            reverse_outputs=bool(lv.get("reverse_outputs", False)),
            linear_overclock=bool(lv.get("linear_overclock", False)),
            max_belt_tier=lv.get("max_belt_tier"),
            max_pipe_tier=lv.get("max_pipe_tier"),
            foundation_style=None,
            lanes=int(lv.get("lanes", 1) or 1),
            metadata=meta,
            return_level=True,
        )
        built_levels.append((bp_lv, plan_lv, recipe_lv))
        for h in bp_lv.headers:
            if h.obj_type != 1:
                continue
            cls_name = h.type_path.rsplit(".", 1)[-1]
            hx, hy, _ = BUILDING_HALF_EXTENTS.get(cls_name, (150.0, 150.0, 100.0))
            if 0.5 < abs(h.rotation[2]) < 0.9 and abs(h.rotation[3]) > 0.5:
                hx, hy = hy, hx
            cx, cy = h.translation[0], h.translation[1]
            if cls_name == "Build_HadronCollider_C":
                cy -= 1200.0
            min_x = min(min_x, cx - hx)
            max_x = max(max_x, cx + hx)
            min_y = min(min_y, cy - hy)
            max_y = max(max_y, cy + hy)

    # Uniform 8x1 foundation grid covering the entire tower (+1 foundation margin)
    kx_min = math.floor((min_x - 400.0 + 400.0) / 800.0)
    kx_max = math.ceil((max_x + 400.0 - 400.0) / 800.0)
    ky_min = math.floor((min_y - 400.0 + 400.0) / 800.0)
    ky_max = math.ceil((max_y + 400.0 - 400.0) / 800.0)

    all_actors_h: list[BlueprintObjectHeader] = []
    all_actors_b: list[BlueprintObjectBody] = []
    all_comps_h: list[BlueprintObjectHeader] = []
    all_comps_b: list[BlueprintObjectBody] = []
    comp_by_inst: dict[str, BlueprintObjectBody] = {}
    level_poles: list[tuple[str, tuple[float, float, float]]] = []
    used_recipes: set[str] = set()
    level_summaries: list[dict[str, Any]] = []

    current_layer = 1  # Layer 1 -> floor at Z=100cm, foundation at Z=50cm
    f_counter = 0
    max_tower_z = 100.0

    for lv_idx, (bp_lv, plan_lv, recipe_lv) in enumerate(built_levels):
        floor_z = current_layer * 100.0
        found_center_z = (current_layer - 1) * 100.0 + 50.0
        lv_height = _estimate_level_height(bp_lv)

        # Add foundation floor for this level
        for kx in range(kx_min, kx_max + 1):
            for ky in range(ky_min, ky_max + 1):
                f_counter += 1
                fh = copy.deepcopy(f_hdr_tpl)
                fb = copy.deepcopy(f_body_tpl)
                fh.instance_name = f"{f_hdr_tpl.instance_name}__mlf{f_counter}"
                fh.translation = (kx * 800.0, ky * 800.0, found_center_z)
                fh.scale = (1.0, 1.0, 1.0)
                all_actors_h.append(fh)
                all_actors_b.append(fb)

        # Clone & shift level objects up to floor_z
        prefix = f"Lv{lv_idx + 1}_"
        inst_map: dict[str, str] = {}
        for h in bp_lv.headers:
            lvl_part, name_part = h.instance_name.split(".", 1)
            inst_map[h.instance_name] = f"{lvl_part}.{prefix}{name_part}"

        if not recipe_lv.get("is_power") and recipe_lv.get("building_class") != "LoadBalancer":
            used_recipes.add(recipe_lv["asset_path"])

        first_pole = None
        for h, b in zip(bp_lv.headers, bp_lv.bodies):
            nh = copy.deepcopy(h)
            nb = copy.deepcopy(b)
            nh.instance_name = inst_map[h.instance_name]
            if h.obj_type == 1:
                nh.translation = (h.translation[0], h.translation[1], h.translation[2] + floor_z)
                nb.component_refs = [(lvl, inst_map.get(ref, ref)) for lvl, ref in b.component_refs]
                _rewrite_obj_props(nb.properties, inst_map)
                if "PowerLine" in h.type_path:
                    for p in nb.properties:
                        if p.name == "mWireInstances":
                            _shift_wire_instances(p, nh.translation)
                    if len(nb.trailing_bytes) >= 12:
                        tr = BinaryReader(nb.trailing_bytes)
                        _z = tr.u32()
                        l1, r1 = tr.fobj_ref()
                        l2, r2 = tr.fobj_ref()
                        tw = BinaryWriter()
                        tw.u32(_z)
                        tw.fobj_ref((l1, inst_map.get(r1, r1)))
                        tw.fobj_ref((l2, inst_map.get(r2, r2)))
                        nb.trailing_bytes = tw.to_bytes()
                if first_pole is None and "PowerPole" in h.type_path:
                    first_pole = (
                        f"{nh.instance_name}.PowerConnection",
                        (nh.translation[0], nh.translation[1], nh.translation[2] + 700.0),
                    )
                all_actors_h.append(nh)
                all_actors_b.append(nb)
            else:
                if nb.parent_ref is not None:
                    nb.parent_ref = (nb.parent_ref[0], inst_map.get(nb.parent_ref[1], nb.parent_ref[1]))
                _rewrite_obj_props(nb.properties, inst_map)
                all_comps_h.append(nh)
                all_comps_b.append(nb)
                comp_by_inst[nh.instance_name] = nb

        if first_pole:
            level_poles.append(first_pole)

        level_top_z = floor_z + lv_height
        max_tower_z = max(max_tower_z, level_top_z)
        level_summaries.append(
            {
                "level": lv_idx + 1,
                "foundation_layer": current_layer,
                "floor_z_m": floor_z / 100.0,
                "recipe": recipe_lv["name"],
                "machines": plan_lv.machine_count,
                "clock_pct": plan_lv.clock_speed_pct,
            }
        )

        # Advance by +4 layers at a time, skipping any layer whose foundation bottom clips this level
        next_layer = current_layer + 4
        while (next_layer - 1) * 100.0 < level_top_z - 1e-3:
            next_layer += 4
        current_layer = next_layer

    # Chain power poles vertically between levels
    from sbp_format import PropertyTag, PropertyTypeNode
    for i in range(len(level_poles) - 1):
        comp_a, pos_a = level_poles[i]
        comp_b, pos_b = level_poles[i + 1]
        inst = f"Persistent_Level:PersistentLevel.Build_PowerLine_C_ml_{i}"
        for target_comp in (comp_a, comp_b):
            tb = comp_by_inst.get(target_comp)
            if tb is None:
                continue
            mw = tb.get_prop("mWires")
            refs = []
            if mw is not None:
                rr = BinaryReader(mw.raw_value)
                cnt = rr.u32()
                refs = [rr.fobj_ref() for _ in range(cnt)]
            refs.append(("Persistent_Level", inst))
            ww = BinaryWriter()
            ww.u32(len(refs))
            for ref in refs:
                ww.fobj_ref(ref)
            raw = ww.to_bytes()
            tag = PropertyTag(
                "mWires",
                PropertyTypeNode("ArrayProperty", [PropertyTypeNode("ObjectProperty")]),
                len(raw),
                0,
                raw,
            )
            for idx_p, p in enumerate(tb.properties):
                if p.name == "mWires":
                    tb.properties[idx_p] = tag
                    break
            else:
                tb.properties.append(tag)
        wire_prop, length = make_wire_instances_prop(pos_a, pos_b)
        tw = BinaryWriter()
        tw.u32(0)
        tw.fobj_ref(("Persistent_Level", comp_a))
        tw.fobj_ref(("Persistent_Level", comp_b))
        ah = BlueprintObjectHeader(
            1,
            POWER_LINE_PATH,
            "Persistent_Level",
            inst,
            8,
            1,
            (0, 0, 0, 1),
            pos_b,
            (1, 1, 1),
            0,
        )
        ab = BlueprintObjectBody(
            1,
            ("Persistent_Level", "Persistent_Level:PersistentLevel.BuildableSubsystem"),
            [],
            0,
            [
                wire_prop,
                make_float_prop("mCachedLength", round(length, 4)),
                make_built_by_prop(),
                make_customization_prop(),
                make_object_prop("mBuiltWithRecipe", "", POWER_LINE_RECIPE),
            ],
            tw.to_bytes(),
        )
        all_actors_h.append(ah)
        all_actors_b.append(ab)

    hv, sv, bv, extra = get_template_header_meta()
    dims = (
        max(1, kx_max - kx_min + 1),
        max(1, ky_max - ky_min + 1),
        max(1, math.ceil(max_tower_z / 800.0)),
    )
    bp_final = BlueprintFile(
        header_version=hv,
        save_version=sv,
        build_version=bv,
        extra_header_bytes=extra,
        dimensions=dims,
        item_costs=[],
        recipes=[("", r) for r in sorted(used_recipes)],
        headers=all_actors_h + all_comps_h,
        bodies=all_actors_b + all_comps_b,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = blueprint_name.strip() or "Multi-Level Tower"
    sbp_path = output_dir / f"{safe_name}.sbp"
    sbpcfg_path = output_dir / f"{safe_name}.sbpcfg"
    desc = " | ".join(f"L{s['foundation_layer']}: {s['machines']}x {s['recipe']}" for s in level_summaries)
    cfg = BlueprintConfig(description=desc[:240])
    sbp_path.write_bytes(bp_final.to_bytes())
    sbpcfg_path.write_bytes(cfg.to_bytes())

    return {
        "blueprint_name": safe_name,
        "sbp_path": str(sbp_path),
        "sbpcfg_path": str(sbpcfg_path),
        "dimensions": list(dims),
        "object_count": len(bp_final.headers),
        "levels": level_summaries,
    }


def deploy_blueprint(
    blueprint_name: str,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    live_dir: Path | None = None,
    save_folder: str | None = None,
) -> tuple[Path, Path]:
    safe_name = blueprint_name.strip() or "Custom Blueprint"
    src_sbp = output_dir / f"{safe_name}.sbp"
    src_cfg = output_dir / f"{safe_name}.sbpcfg"
    if not src_sbp.exists() or not src_cfg.exists():
        raise FileNotFoundError(f"Staged blueprint '{safe_name}' not found in {output_dir}")

    root = find_blueprints_root()
    target_dir = live_dir or _find_live_blueprints_dir()
    if save_folder and save_folder.strip():
        if root is None:
            raise ValueError("Satisfactory blueprints folder is not configured. Open Settings to set it.")
        folder_name = save_folder.strip()
        candidate = (root / folder_name).resolve()
        if candidate.parent != root.resolve():
            raise ValueError(f"Invalid save folder name: {folder_name}")
        target_dir = candidate
    if target_dir is None:
        raise ValueError("Satisfactory blueprints folder is not configured. Open Settings to set it.")
    target_dir.mkdir(parents=True, exist_ok=True)
    dst_sbp = target_dir / f"{safe_name}.sbp"
    dst_cfg = target_dir / f"{safe_name}.sbpcfg"
    shutil.copy2(src_sbp, dst_sbp)
    shutil.copy2(src_cfg, dst_cfg)
    return dst_sbp, dst_cfg
