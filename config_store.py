"""
Local user configuration & generic path discovery for Satisfactory Blueprint Maker.
Stores user-selected paths in ./config.json (gitignored) and falls back to
standard Steam / Epic / Windows SaveGames locations without hardcoded usernames.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).parent / "config.json"


def load_config() -> dict[str, Any]:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def find_blueprints_root() -> Path | None:
    cfg = load_config()
    custom = cfg.get("blueprints_dir")
    if custom:
        p = Path(custom)
        if p.exists() and p.is_dir():
            return p

    candidates = [
        Path.home() / "AppData" / "Local" / "FactoryGame" / "Saved" / "SaveGames" / "blueprints",
        Path.home() / ".config" / "Epic" / "FactoryGame" / "Saved" / "SaveGames" / "blueprints",
    ]
    for p in candidates:
        if p.exists() and p.is_dir():
            return p
    return None


def find_docs_path() -> Path | None:
    cfg = load_config()
    custom = cfg.get("docs_path")
    if custom:
        p = Path(custom)
        if p.exists() and p.is_file():
            return p

    rel = Path("CommunityResources") / "Docs" / "en-US.json"
    candidates = [
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Satisfactory") / rel,
        Path(r"C:\Program Files\Epic Games\SatisfactoryEarlyAccess") / rel,
        Path(r"C:\Program Files\Epic Games\Satisfactory") / rel,
    ]
    for drive in ("C", "D", "E", "F", "G"):
        candidates.append(Path(rf"{drive}:\SteamLibrary\steamapps\common\Satisfactory") / rel)
        candidates.append(Path(rf"{drive}:\Games\Satisfactory") / rel)

    for p in candidates:
        if p.exists() and p.is_file():
            return p
    return None
