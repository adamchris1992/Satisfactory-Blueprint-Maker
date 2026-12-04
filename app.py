"""
Local Web GUI Server for the Procedural Satisfactory Blueprint Generator.

Run: python app.py
Opens http://127.0.0.1:8765 in your default browser.
"""

from __future__ import annotations

import socket
import threading
import webbrowser
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from calculator import METADATA_PATH, compute_production_plan, load_metadata
from config_store import find_blueprints_root, find_docs_path, load_config, save_config
from parse_docs import CONVEYOR_BELT_TIERS, parse_docs
from balancer_builder import get_balancer_recipes
from power_recipes import get_power_recipes
from generator import (
    DEFAULT_OUTPUT_DIR,
    deploy_blueprint,
    generate_blueprint,
    generate_multi_level_blueprint,
    list_save_blueprint_folders,
)

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Satisfactory Blueprint Maker", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _load_or_init_metadata() -> dict[str, Any]:
    if not METADATA_PATH.exists():
        docs = find_docs_path()
        if docs is not None:
            parse_docs(docs_path=docs, output_path=METADATA_PATH)
        else:
            return {
                "recipes": get_power_recipes() + get_balancer_recipes(),
                "conveyor_belts": CONVEYOR_BELT_TIERS,
                "buildings": [],
                "building_recipes": {},
                "missing_docs": True,
            }
    data = load_metadata()
    data["recipes"] = list(data["recipes"]) + get_power_recipes() + get_balancer_recipes()
    data["missing_docs"] = False
    return data


_METADATA: dict[str, Any] = _load_or_init_metadata()


class PlanRequest(BaseModel):
    recipe_class: str
    mode: str = "target"  # "target" | "machines"
    target_output_per_min: float | None = Field(default=60.0, gt=0)
    machine_count: int | None = Field(default=4, ge=1, le=200)
    clock_speed_pct: float = Field(default=100.0, ge=1.0, le=250.0)
    linear_overclock: bool = False
    max_belt_tier: int | None = Field(default=None, ge=1, le=6)
    max_pipe_tier: int | None = Field(default=None, ge=1, le=2)
    foundation_style: str | None = None
    lanes: int = Field(default=1, ge=1, le=8)


class GenerateRequest(PlanRequest):
    blueprint_name: str = "Custom Blueprint"
    include_load_balancer: bool = False
    balancer_columns: int | None = Field(default=None, ge=1, le=6)
    reverse_inputs: bool = False
    reverse_outputs: bool = False


class DeployRequest(BaseModel):
    blueprint_name: str = "Custom Blueprint"
    save_folder: str | None = None


class MultiLevelRequest(BaseModel):
    blueprint_name: str = "Multi-Level Tower"
    foundation_style: str = "ficsit"
    levels: list[GenerateRequest]


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/metadata")
def get_metadata() -> dict[str, Any]:
    bp_root = find_blueprints_root()
    docs_path = find_docs_path()
    folders = list_save_blueprint_folders()
    missing_docs = bool(_METADATA.get("missing_docs"))
    missing_bp = bp_root is None
    return {
        "recipes": _METADATA["recipes"],
        "conveyor_belts": _METADATA["conveyor_belts"],
        "output_dir": str(DEFAULT_OUTPUT_DIR),
        "blueprints_dir": str(bp_root) if bp_root else "",
        "docs_path": str(docs_path) if docs_path else "",
        "save_folders": folders,
        "default_save_folder": folders[0] if folders else "",
        "needs_setup": missing_docs or missing_bp,
        "missing_docs": missing_docs,
        "missing_blueprints": missing_bp,
    }


class ConfigUpdateRequest(BaseModel):
    blueprints_dir: str | None = None
    docs_path: str | None = None


class BrowseRequest(BaseModel):
    kind: str = "dir"  # "dir" | "docs"


@app.post("/api/browse")
def api_browse(req: BrowseRequest) -> dict[str, Any]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if req.kind == "docs":
            chosen = filedialog.askopenfilename(
                title="Select Satisfactory en-US.json",
                filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            )
        else:
            chosen = filedialog.askdirectory(
                title="Select Satisfactory blueprints folder (Saved/SaveGames/blueprints)"
            )
        root.destroy()
        return {"path": chosen or ""}
    except Exception as exc:
        return {"path": "", "error": str(exc)}


@app.post("/api/config")
def api_save_config(req: ConfigUpdateRequest) -> dict[str, Any]:
    global _METADATA
    cfg = load_config()
    if req.blueprints_dir is not None and req.blueprints_dir.strip():
        bp_p = Path(req.blueprints_dir.strip())
        if not bp_p.exists() or not bp_p.is_dir():
            raise HTTPException(status_code=400, detail=f"Blueprints folder not found: {bp_p}")
        cfg["blueprints_dir"] = str(bp_p)
    if req.docs_path is not None and req.docs_path.strip():
        dp = Path(req.docs_path.strip())
        if not dp.exists() or not dp.is_file():
            raise HTTPException(status_code=400, detail=f"en-US.json file not found: {dp}")
        cfg["docs_path"] = str(dp)
        parse_docs(docs_path=dp, output_path=METADATA_PATH)
    save_config(cfg)
    _METADATA = _load_or_init_metadata()
    return {"ok": True, "needs_setup": bool(_METADATA.get("missing_docs")) or (find_blueprints_root() is None)}


@app.get("/api/staged")
def list_staged() -> list[dict[str, Any]]:
    if not DEFAULT_OUTPUT_DIR.exists():
        return []
    items = []
    for p in sorted(DEFAULT_OUTPUT_DIR.glob("*.sbp")):
        cfg = p.with_suffix(".sbpcfg")
        items.append(
            {
                "name": p.stem,
                "sbp_bytes": p.stat().st_size,
                "has_cfg": cfg.exists(),
            }
        )
    return items


@app.post("/api/preview")
def preview_plan(req: PlanRequest) -> dict[str, Any]:
    recipe = next(
        (r for r in _METADATA["recipes"] if r["class_name"] == req.recipe_class),
        None,
    )
    if recipe is None:
        raise HTTPException(status_code=404, detail=f"Recipe not found: {req.recipe_class}")

    plan = compute_production_plan(
        recipe=recipe,
        belts=_METADATA["conveyor_belts"],
        target_output_per_min=req.target_output_per_min if req.mode == "target" else None,
        machine_count=req.machine_count if req.mode == "machines" else None,
        clock_speed_pct=req.clock_speed_pct,
        linear_overclock=req.linear_overclock,
        max_belt_tier=req.max_belt_tier,
        max_pipe_tier=req.max_pipe_tier,
    )
    return {
        "machine_count": plan.machine_count,
        "clock_speed_pct": plan.clock_speed_pct,
        "total_output_per_min": plan.total_output_per_min,
        "outputs": plan.outputs,
        "inputs": plan.inputs,
        "peak_solid_flow_per_min": plan.peak_solid_flow_per_min,
        "recommended_belt": plan.recommended_belt,
        "belt_exceeds_max": plan.belt_exceeds_max,
        "peak_fluid_flow_per_min": plan.peak_fluid_flow_per_min,
        "recommended_pipe": plan.recommended_pipe,
        "pipe_exceeds_max": plan.pipe_exceeds_max,
        "power_per_machine_mw": plan.power_per_machine_mw,
        "total_power_mw": plan.total_power_mw,
        "was_capped": plan.was_capped,
        "cap_reason": plan.cap_reason,
        "max_output_for_caps": plan.max_output_for_caps,
    }


@app.post("/api/generate")
def api_generate(req: GenerateRequest) -> dict[str, Any]:
    try:
        res = generate_blueprint(
            recipe_class=req.recipe_class,
            blueprint_name=req.blueprint_name,
            target_output_per_min=req.target_output_per_min if req.mode == "target" else None,
            machine_count=req.machine_count if req.mode == "machines" else None,
            clock_speed_pct=req.clock_speed_pct,
            include_load_balancer=req.include_load_balancer,
            balancer_columns=req.balancer_columns,
            reverse_inputs=req.reverse_inputs,
            reverse_outputs=req.reverse_outputs,
            linear_overclock=req.linear_overclock,
            max_belt_tier=req.max_belt_tier,
            max_pipe_tier=req.max_pipe_tier,
            foundation_style=req.foundation_style,
            lanes=req.lanes,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "blueprint_name": res.blueprint_name,
        "sbp_path": str(res.sbp_path),
        "sbpcfg_path": str(res.sbpcfg_path),
        "dimensions": list(res.dimensions),
        "object_count": res.object_count,
        "plan": {
            "machine_count": res.plan.machine_count,
            "clock_speed_pct": res.plan.clock_speed_pct,
            "total_output_per_min": res.plan.total_output_per_min,
            "recommended_belt": res.plan.recommended_belt,
            "recommended_pipe": res.plan.recommended_pipe,
            "total_power_mw": res.plan.total_power_mw,
            "was_capped": res.plan.was_capped,
            "cap_reason": res.plan.cap_reason,
        },
        "validation": res.validation.to_dict(),
    }


@app.post("/api/generate_multilevel")
def api_generate_multilevel(req: MultiLevelRequest) -> dict[str, Any]:
    try:
        res = generate_multi_level_blueprint(
            levels=[lv.model_dump() for lv in req.levels],
            blueprint_name=req.blueprint_name,
            foundation_style=req.foundation_style,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return res


@app.post("/api/deploy")
def api_deploy(req: DeployRequest) -> dict[str, Any]:
    try:
        dst_sbp, dst_cfg = deploy_blueprint(req.blueprint_name, save_folder=req.save_folder)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "deployed_sbp": str(dst_sbp),
        "deployed_sbpcfg": str(dst_cfg),
    }


def _find_free_port(start: int = 8792, end: int = 8820) -> int:
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start


def main() -> None:
    port = _find_free_port(8792, 8820)
    url = f"http://127.0.0.1:{port}"
    print(f"Starting Satisfactory Blueprint Maker at {url}")
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
