"""
Power Generator definitions for procedural power-plant blueprint tiling.
"""

from __future__ import annotations

from typing import Any

# (id, display_name, building_class, building_name, mw_each, fuel_name, fuel_form, fuel_rate_per_min_at_100pct, water_rate_per_min)
_POWER_ENTRIES: list[tuple[str, str, str, str, float, str, str, float, float]] = [
    ("Power_Biomass_SolidBiofuel", "Biomass Burner (Solid Biofuel)", "Build_GeneratorBiomass_Automated_C", "Biomass Burner (30 MW)", 30.0, "Solid Biofuel", "RF_SOLID", 4.0, 0.0),
    ("Power_Biomass_Biomass", "Biomass Burner (Biomass)", "Build_GeneratorBiomass_Automated_C", "Biomass Burner (30 MW)", 30.0, "Biomass", "RF_SOLID", 10.0, 0.0),
    ("Power_Coal_Coal", "Coal Generator (Coal)", "Build_GeneratorCoal_C", "Coal-Powered Generator (75 MW)", 75.0, "Coal", "RF_SOLID", 15.0, 45.0),
    ("Power_Coal_Compacted", "Coal Generator (Compacted Coal)", "Build_GeneratorCoal_C", "Coal-Powered Generator (75 MW)", 75.0, "Compacted Coal", "RF_SOLID", 7.1429, 45.0),
    ("Power_Coal_PetCoke", "Coal Generator (Petroleum Coke)", "Build_GeneratorCoal_C", "Coal-Powered Generator (75 MW)", 75.0, "Petroleum Coke", "RF_SOLID", 25.0, 45.0),
    ("Power_Fuel_Fuel", "Fuel Generator (Fuel)", "Build_GeneratorFuel_C", "Fuel-Powered Generator (250 MW)", 250.0, "Fuel", "RF_LIQUID", 20.0, 0.0),
    ("Power_Fuel_Turbofuel", "Fuel Generator (Turbofuel)", "Build_GeneratorFuel_C", "Fuel-Powered Generator (250 MW)", 250.0, "Turbofuel", "RF_LIQUID", 7.5, 0.0),
    ("Power_Fuel_RocketFuel", "Fuel Generator (Rocket Fuel)", "Build_GeneratorFuel_C", "Fuel-Powered Generator (250 MW)", 250.0, "Rocket Fuel", "RF_GAS", 4.1667, 0.0),
    ("Power_Fuel_IonizedFuel", "Fuel Generator (Ionized Fuel)", "Build_GeneratorFuel_C", "Fuel-Powered Generator (250 MW)", 250.0, "Ionized Fuel", "RF_GAS", 3.0, 0.0),
    ("Power_Nuclear_Uranium", "Nuclear Power Plant (Uranium Fuel Rod)", "Build_GeneratorNuclear_C", "Nuclear Power Plant (2500 MW)", 2500.0, "Uranium Fuel Rod", "RF_SOLID", 0.2, 240.0),
    ("Power_Nuclear_Plutonium", "Nuclear Power Plant (Plutonium Fuel Rod)", "Build_GeneratorNuclear_C", "Nuclear Power Plant (2500 MW)", 2500.0, "Plutonium Fuel Rod", "RF_SOLID", 0.1, 240.0),
    ("Power_Nuclear_Ficsonium", "Nuclear Power Plant (Ficsonium Fuel Rod)", "Build_GeneratorNuclear_C", "Nuclear Power Plant (2500 MW)", 2500.0, "Ficsonium Fuel Rod", "RF_SOLID", 1.0, 240.0),
]


def get_power_recipes() -> list[dict[str, Any]]:
    recipes: list[dict[str, Any]] = []
    for cid, name, b_cls, b_name, mw, fuel_name, fuel_form, fuel_rate, water_rate in _POWER_ENTRIES:
        ingredients = [
            {
                "item_path": "",
                "class_name": fuel_name.replace(" ", ""),
                "name": fuel_name,
                "form": fuel_form,
                "amount": fuel_rate,
                "raw_amount": int(fuel_rate),
                "rate_per_min": fuel_rate,
            }
        ]
        if water_rate > 0:
            ingredients.append(
                {
                    "item_path": "",
                    "class_name": "Desc_Water_C",
                    "name": "Water",
                    "form": "RF_LIQUID",
                    "amount": water_rate,
                    "raw_amount": int(water_rate),
                    "rate_per_min": water_rate,
                }
            )
        recipes.append(
            {
                "class_name": cid,
                "asset_path": cid,
                "name": name,
                "is_alternate": False,
                "is_power": True,
                "duration_sec": 60.0,
                "building_class": b_cls,
                "building_name": b_name,
                "building_path": "",
                "power_mw": mw,
                "power_exponent": 1.0,  # Generators scale linearly with clock speed
                "ingredients": ingredients,
                "products": [
                    {
                        "item_path": "",
                        "class_name": "PowerMW",
                        "name": "Power (MW)",
                        "form": "RF_SOLID" if False else "POWER_MW",
                        "amount": mw,
                        "raw_amount": int(mw),
                        "rate_per_min": mw,
                    }
                ],
            }
        )
    return recipes
