# Otter’s Sims Center

Otter’s Sims Center is a **The Sims 4 gameplay mod for managing customers and visitors on lots**. Its in-game menu lets you control how busy a business or venue gets, while an optional desktop overlay shows live lot activity and offers quick controls.

## What it does

- Adjust the customer and visitor spawn multiplier from **0× to 10×**, using presets or a custom value.
- Apply visitor scaling to supported businesses and, optionally, regular venues such as gyms, parks, bars, and lounges.
- Increase the lot’s NPC soft cap automatically with the multiplier or choose a manual cap.
- Force-spawn 1, 3, or 5 customers or visitors.
- View live counts and business activity in a floating Windows HUD, including customers, staff, lot population, and revenue metrics where available.
- **Otter's Ride:** drive a car around the world and travel to other worlds with it, including speed control, nearby car spawning, and a placeholder low-poly car model ready for refinement.
- Save settings between sessions and access a status report and diagnostics.

## Install and use

### Install from the included build

1. Copy `dist/OttersSimsCenter.ts4script` and `dist/OttersSimsCenter.package` into a folder in your Sims 4 Mods directory, for example:
   `%USERPROFILE%\Documents\Electronic Arts\The Sims 4\Mods\OttersSimsCenter\`
2. Copy `hud/overlay_hud.py` into that same `OttersSimsCenter` folder to use the floating HUD.
3. In The Sims 4, open **Game Options → Other** and enable **Custom Content and Mods** and **Script Mods Allowed**. Restart the game if prompted.
4. For the floating HUD, set the game’s display mode to **Windowed Fullscreen**. The HUD is an optional Windows desktop overlay.
5. Load a lot and click the ground to open **Otter’s Center**. Choose its controls to adjust the multiplier, lot cap, venue behavior, spawning, or HUD.

### Build and install automatically (Windows)

The build script compiles the mod, creates both package files in `dist/`, then copies them and the HUD into the current user’s Sims 4 Mods folder. On its first run it downloads the Python 3.7.9 embeddable runtime into `.tools/py37/`.

```powershell
python build.py
```

To build the files without copying them into the Mods folder:

```powershell
python build.py --no-deploy
```

### In-game cheat commands

Open the cheat console with `Ctrl + Shift + C`, then enter a command:

- `otter.menu` — open the Otter’s Center menu.
- `otter.mult 2.5` — set the customer multiplier to 2.5×; valid values range from 0 to 10.
- `otter.cap 40` — set the lot NPC cap override. Use `0` for automatic scaling or `-1` for the game default.
- `otter.spawn 3` — request 3 customers or visitors (the command accepts 1–10).
- `otter.status` — show a lot and business status report.
- `otter.hud` — turn the floating HUD on or off.
- `otter.drive` — start or stop driving the nearest car (Otter's Ride).
- `otter.car [status|spawn|travel]` — inspect cars on the lot, spawn one nearby, or open Travel to drive to another world.
- `otter.carspeed <1-8>` — set the driving speed multiplier.
- `otter.diag` — write a diagnostics snapshot to the mod data folder.
- `otter.unstick` — send waiting customers into the business when possible.

## Project and technical details

- **Game compatibility target:** The Sims 4 patch `1.130.60.1030`.
- **Script runtime:** Python 3.7 bytecode, built with the Python 3.7.9 Windows embeddable runtime.
- **Mod source:** `mod/otters_sims_center/`.
- **HUD source:** `hud/overlay_hud.py` (Windows Tkinter overlay).
- **Car model source:** `assets/car/otter_car.sculta` (Sculta-Pipe), exported to `otter_car.obj` with a rendered preview; see `CAR_MOD.md` for the design notes and how to import it.
- **Package builder:** `tools/package_builder.py`; creates the interaction tuning and localized strings without external build dependencies.
- **Build entry point:** `build.py`; writes `dist/OttersSimsCenter.ts4script` and `dist/OttersSimsCenter.package`.
- **Runtime data:** The game writes settings, HUD state, and logs under `Documents\Electronic Arts\The Sims 4\Mods\OttersSimsCenter\`. These are local files and are not part of the project source.

The mod is an independent community project and is not affiliated with or endorsed by Electronic Arts or Maxis.
