# Satisfactory Blueprint Maker

A local Python + FastAPI web app that procedurally generates valid **Satisfactory 1.0+ (UE5 / SaveVersion 60)** blueprints (`.sbp` + `.sbpcfg`), validates them, and deploys them directly to any Satisfactory save folder.

## Features
- **Recipes Mode:** All 291 standard & alternate recipes tiled from single-cell `Machine_ref/` templates with automatic belt/lift (`Mk.1–Mk.6`) and pipeline (`Mk.1–Mk.2`) tier upgrades, underclocking/overclocking (`1%–250%`), unused port pruning, parallel lanes (`1–8`), and independent input/output direction reversal.
- **Power Mode:** Biomass Burners (`30 MW`), Coal Generators (`75 MW`), Fuel Generators (`250 MW`), and Nuclear Power Plants (`2500 MW`) scaled to target MW output.
- **Load Balancer Mode:** Vertical Clos (Beneš) N-to-N load balancers (`2x2` through `27x27`) with configurable columns (`1–6`).
- **Multi-Level Tower Builder:** Queue recipes, power plants, and load balancers, reorder floors bottom-to-top, and stack them on `+4` Z foundation layers (`1, 5, 9, ...`) skipping any layer that would clip machines below.
- **Foundation Layer & Caps:** Optional 8m × 1m foundation styles (`FICSIT`, `Concrete`, `Grip Metal`, `Coated Concrete`, `Asphalt`), Belt/Pipe tier caps with `Max Out for Caps`, and `Linear Overclock` mod support.

## Quick Start (Windows)
1. Install **Python 3.11+** (with "Add Python to PATH" checked).
2. Double-click `Launch Blueprint Maker.bat`.
   - On first run, it automatically creates a `.venv`, installs dependencies from `requirements.txt`, and opens the web UI in your browser (auto-selecting a free port starting at `8792`).
3. If your Satisfactory `blueprints` folder or `en-US.json` is in a custom location, the **Paths / Settings** prompt will let you browse to them and save to `config.json`.

## AI Disclaimer
This project was built with AI assistance. Generated blueprints are validated before export, but it's always a good idea to back up your Satisfactory saves before placing externally generated blueprints in-game.

