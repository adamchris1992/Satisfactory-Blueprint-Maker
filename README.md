# Satisfactory Blueprint Maker

A local web tool for building ready-to-place Satisfactory 1.0+ blueprints (`.sbp` + `.sbpcfg`) without spending hours hand-tiling manifolds, setting clock speeds, or wiring up power poles. Pick what you want to make, choose how much of it you need, and send the finished blueprint straight into any of your save folders.

## What It Can Do
- **Factory Rows (Recipes Mode):** Generates manifolded production lines for all 291 standard and alternate recipes using single-machine reference templates. It automatically picks the right belt, lift, and pipe tiers, sets exact underclocking/overclocking (`1%–250%`), removes unused input/output ports on multi-port machines, lets you split big builds into parallel lanes (`1–8`), and lets you flip input or output directions independently.
- **Power Plants (Power Mode):** Tiles Biomass Burners, Coal Generators, Fuel Generators, or Nuclear Power Plants to hit whatever MW target you enter (with underclocking when you don't need full machines).
- **Vertical Load Balancers (LB Mode):** Builds compact N-to-N Clos (Beneš) vertical load balancers (`2x2` up to `27x27`) with adjustable column counts (`1–6`) so they don't turn into giant towers.
- **Multi-Level Towers:** Queue up different recipes, power plants, or load balancers, arrange them from bottom floor to top, and build them as one stacked tower with proper `+4` foundation spacing that automatically skips any layer that would clip a tall machine.
- **Foundations, Caps & Mod Support:** Optionally add a foundation floor underneath (`FICSIT`, `Concrete`, `Grip Metal`, `Coated Concrete`, or `Asphalt`), cap builds to a specific belt or pipe tier (with a one-click **Max Out for Caps** button), and toggle **Linear Overclock** mod support.

## Quick Start (Windows)
1. Install **Python 3.11+** (with "Add Python to PATH" checked).
2. Double-click `Launch Blueprint Maker.bat`.
   - On first run, it automatically creates a `.venv`, installs dependencies from `requirements.txt`, and opens the web UI in your browser (auto-selecting a free port starting at `8792`).
3. If your Satisfactory `blueprints` folder or `en-US.json` is in a custom location, the **Paths / Settings** prompt will let you browse to them and save to `config.json`.

## AI Disclaimer
This project was built with AI assistance. Generated blueprints are validated before export, but it's always a good idea to back up your Satisfactory saves before placing externally generated blueprints in-game.

