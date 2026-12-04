"""
Game Metadata Parser for Satisfactory Docs (en-US.json).

Parses E:\\SteamLibrary\\steamapps\\common\\Satisfactory\\CommunityResources\\Docs\\en-US.json
(UTF-16LE) into a clean local JSON dataset at ./data/metadata.json containing:
- Items (solid/liquid/gas descriptors, display names, stack sizes)
- Buildings (manufacturers, power draw, overclock exponent, asset paths, build recipes)
- Recipes (exact in-game asset paths, cycle durations, input/output rates/min, produced_in)
- Conveyor belt tiers (Mk.1..Mk.6 capacities, asset paths, build recipes)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from config_store import find_docs_path

DEFAULT_DOCS_PATH = find_docs_path() or Path("en-US.json")
OUTPUT_METADATA_PATH = Path(__file__).parent / "data" / "metadata.json"

CONVEYOR_BELT_TIERS = [
    {
        "tier": 1,
        "name": "Conveyor Belt Mk.1",
        "capacity": 60,
        "class_name": "Build_ConveyorBeltMk1_C",
        "asset_path": "/Game/FactoryGame/Buildable/Factory/ConveyorBeltMk1/Build_ConveyorBeltMk1.Build_ConveyorBeltMk1_C",
        "recipe_path": "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorBeltMk1.Recipe_ConveyorBeltMk1_C",
    },
    {
        "tier": 2,
        "name": "Conveyor Belt Mk.2",
        "capacity": 120,
        "class_name": "Build_ConveyorBeltMk2_C",
        "asset_path": "/Game/FactoryGame/Buildable/Factory/ConveyorBeltMk2/Build_ConveyorBeltMk2.Build_ConveyorBeltMk2_C",
        "recipe_path": "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorBeltMk2.Recipe_ConveyorBeltMk2_C",
    },
    {
        "tier": 3,
        "name": "Conveyor Belt Mk.3",
        "capacity": 270,
        "class_name": "Build_ConveyorBeltMk3_C",
        "asset_path": "/Game/FactoryGame/Buildable/Factory/ConveyorBeltMk3/Build_ConveyorBeltMk3.Build_ConveyorBeltMk3_C",
        "recipe_path": "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorBeltMk3.Recipe_ConveyorBeltMk3_C",
    },
    {
        "tier": 4,
        "name": "Conveyor Belt Mk.4",
        "capacity": 480,
        "class_name": "Build_ConveyorBeltMk4_C",
        "asset_path": "/Game/FactoryGame/Buildable/Factory/ConveyorBeltMk4/Build_ConveyorBeltMk4.Build_ConveyorBeltMk4_C",
        "recipe_path": "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorBeltMk4.Recipe_ConveyorBeltMk4_C",
    },
    {
        "tier": 5,
        "name": "Conveyor Belt Mk.5",
        "capacity": 780,
        "class_name": "Build_ConveyorBeltMk5_C",
        "asset_path": "/Game/FactoryGame/Buildable/Factory/ConveyorBeltMk5/Build_ConveyorBeltMk5.Build_ConveyorBeltMk5_C",
        "recipe_path": "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorBeltMk5.Recipe_ConveyorBeltMk5_C",
    },
    {
        "tier": 6,
        "name": "Conveyor Belt Mk.6",
        "capacity": 1200,
        "class_name": "Build_ConveyorBeltMk6_C",
        "asset_path": "/Game/FactoryGame/Buildable/Factory/ConveyorBeltMk6/Build_ConveyorBeltMk6.Build_ConveyorBeltMk6_C",
        "recipe_path": "/Game/FactoryGame/Recipes/Buildings/Recipe_ConveyorBeltMk6.Recipe_ConveyorBeltMk6_C",
    },
]

_ITEM_PAIR_RE = re.compile(
    r'ItemClass="[^"]*?\'([^\']+)\'"\s*,\s*Amount=(\d+)'
)
_QUOTED_STR_RE = re.compile(r'"([^"]+)"')


def _strip_full_name(full_name: str) -> str:
    if " " in full_name:
        return full_name.split(" ", 1)[1]
    return full_name


def _parse_item_amounts(
    raw: str, duration_sec: float, items_by_class: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if not raw or duration_sec <= 0:
        return results
    for asset_path, amt_str in _ITEM_PAIR_RE.findall(raw):
        amt = int(amt_str)
        cls_name = asset_path.rsplit(".", 1)[-1]
        item_info = items_by_class.get(cls_name, {})
        form = item_info.get("form", "RF_SOLID")
        # In Satisfactory Docs.json, liquid/gas amounts are in mL (1000 mL = 1 m3)
        effective_amt = amt / 1000.0 if form in ("RF_LIQUID", "RF_GAS") else float(amt)
        rate_per_min = effective_amt * (60.0 / duration_sec)
        results.append(
            {
                "item_path": asset_path,
                "class_name": cls_name,
                "name": item_info.get("name", cls_name),
                "form": form,
                "amount": effective_amt,
                "raw_amount": amt,
                "rate_per_min": round(rate_per_min, 4),
            }
        )
    return results


def parse_docs(
    docs_path: Path = DEFAULT_DOCS_PATH,
    output_path: Path = OUTPUT_METADATA_PATH,
) -> dict[str, Any]:
    with open(docs_path, encoding="utf-16") as f:
        raw_sections = json.load(f)

    by_nc: dict[str, list[dict[str, Any]]] = {}
    for sec in raw_sections:
        nc = sec.get("NativeClass", "").rstrip("'").split(".")[-1]
        by_nc.setdefault(nc, []).extend(sec.get("Classes", []))

    # 1. Items
    item_classes = [
        "FGItemDescriptor",
        "FGResourceDescriptor",
        "FGItemDescriptorBiomass",
        "FGItemDescriptorNuclearFuel",
        "FGItemDescriptorPowerBoosterFuel",
        "FGPowerShardDescriptor",
        "FGConsumableDescriptor",
        "FGEquipmentDescriptor",
        "FGAmmoTypeProjectile",
        "FGAmmoTypeSpreadshot",
        "FGAmmoTypeInstantHit",
    ]
    items_by_class: dict[str, dict[str, Any]] = {}
    for nc in item_classes:
        for entry in by_nc.get(nc, []):
            cls_name = entry.get("ClassName", "")
            if not cls_name:
                continue
            items_by_class[cls_name] = {
                "class_name": cls_name,
                "name": entry.get("mDisplayName", cls_name),
                "form": entry.get("mForm", "RF_SOLID"),
                "stack_size": entry.get("mStackSize", "SS_MEDIUM"),
            }

    # 2. Buildings (Manufacturers + VariablePowerManufacturers)
    buildings_by_path: dict[str, dict[str, Any]] = {}
    for nc in ("FGBuildableManufacturer", "FGBuildableManufacturerVariablePower"):
        for entry in by_nc.get(nc, []):
            class_name = entry.get("ClassName", "")
            # Construct asset path from FullName if present, else standard path
            fn = _strip_full_name(entry.get("FullName", ""))
            if not fn and class_name:
                folder = class_name.removeprefix("Build_").removesuffix("_C")
                fn = f"/Game/FactoryGame/Buildable/Factory/{folder}/{class_name.removesuffix('_C')}.{class_name}"
            power = float(entry.get("mPowerConsumption", 0.0) or 0.0)
            exp = float(entry.get("mPowerConsumptionExponent", 1.321929) or 1.321929)
            buildings_by_path[fn] = {
                "class_name": class_name,
                "asset_path": fn,
                "name": entry.get("mDisplayName", class_name),
                "power_mw": power,
                "power_exponent": exp,
                "variable_power": nc == "FGBuildableManufacturerVariablePower",
                "build_recipe_path": None,
                "build_cost": [],
            }

    # Also capture building recipes (e.g. Recipe_SmelterBasicMk1_C) and attach to buildings
    building_recipes: dict[str, dict[str, Any]] = {}
    all_recipes_raw = by_nc.get("FGRecipe", [])
    for entry in all_recipes_raw:
        produced_in_raw = entry.get("mProducedIn", "")
        if "BP_BuildGun" in produced_in_raw or "BuildGun" in produced_in_raw:
            recipe_path = _strip_full_name(entry.get("FullName", ""))
            prod_matches = _ITEM_PAIR_RE.findall(entry.get("mProduct", ""))
            ing_matches = _ITEM_PAIR_RE.findall(entry.get("mIngredients", ""))
            costs = [
                {"item_path": p, "amount": int(a)} for p, a in ing_matches
            ]
            building_recipes[recipe_path] = {
                "recipe_path": recipe_path,
                "class_name": entry.get("ClassName", ""),
                "name": entry.get("mDisplayName", ""),
                "products": [p for p, _ in prod_matches],
                "costs": costs,
            }

    # Map building_recipes to known buildings by name/class matching
    for b_path, b_info in buildings_by_path.items():
        b_name = b_info["name"]
        for r_path, r_info in building_recipes.items():
            if r_info["name"] == b_name:
                b_info["build_recipe_path"] = r_path
                b_info["build_cost"] = r_info["costs"]
                break

    # 3. Manufacturing Recipes
    recipes: list[dict[str, Any]] = []
    for entry in all_recipes_raw:
        produced_in_raw = entry.get("mProducedIn", "")
        producers = _QUOTED_STR_RE.findall(produced_in_raw)
        # Filter to actual factory buildings (exclude BuildGun, WorkBench, Converter/etc if non-factory)
        factory_producers = [
            p for p in producers
            if p in buildings_by_path
        ]
        if not factory_producers:
            continue

        duration = float(entry.get("mManufactoringDuration", 0.0) or 0.0)
        if duration <= 0:
            continue

        recipe_path = _strip_full_name(entry.get("FullName", ""))
        ingredients = _parse_item_amounts(
            entry.get("mIngredients", ""), duration, items_by_class
        )
        products = _parse_item_amounts(
            entry.get("mProduct", ""), duration, items_by_class
        )
        if not products:
            continue

        primary_bldg_path = factory_producers[0]
        bldg = buildings_by_path[primary_bldg_path]
        var_const = float(entry.get("mVariablePowerConsumptionConstant", 0.0) or 0.0)
        var_factor = float(entry.get("mVariablePowerConsumptionFactor", 0.0) or 0.0)
        avg_power = (
            var_const + var_factor * 0.5
            if bldg["variable_power"]
            else bldg["power_mw"]
        )

        recipes.append(
            {
                "class_name": entry.get("ClassName", ""),
                "asset_path": recipe_path,
                "name": entry.get("mDisplayName", entry.get("ClassName", "")),
                "is_alternate": "Alternate" in entry.get("ClassName", "")
                or entry.get("mDisplayName", "").startswith("Alternate:"),
                "duration_sec": duration,
                "building_class": bldg["class_name"],
                "building_path": primary_bldg_path,
                "building_name": bldg["name"],
                "power_mw": avg_power,
                "power_exponent": bldg["power_exponent"],
                "ingredients": ingredients,
                "products": products,
            }
        )

    recipes.sort(key=lambda r: (r["is_alternate"], r["name"]))

    dataset = {
        "source": str(docs_path),
        "conveyor_belts": CONVEYOR_BELT_TIERS,
        "buildings": list(buildings_by_path.values()),
        "building_recipes": building_recipes,
        "items": items_by_class,
        "recipes": recipes,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(dataset, indent=2), encoding="utf-8")
    return dataset


if __name__ == "__main__":
    ds = parse_docs()
    print(
        f"Parsed {len(ds['recipes'])} manufacturing recipes, "
        f"{len(ds['buildings'])} factory buildings, "
        f"{len(ds['items'])} items, "
        f"{len(ds['conveyor_belts'])} belt tiers -> {OUTPUT_METADATA_PATH}"
    )
