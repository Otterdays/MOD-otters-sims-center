# Otter's Ride — drivable car design notes

Otter's Ride is the car feature of Otter's Sims Center. It adds a **Drive** pie-menu
bubble to car-like objects, lets your Sim drive around the world with the car
following them, and can send you to another world with a car waiting on arrival.

## How it works

The Sims 4 has no vehicle simulation for cars, so Otter's Ride rides on top of the
Sim's own routing:

1. **Car discovery** (`driving.py`) scans every loaded OBJECT tuning for car-like
   class names (`car`, `vehicle`, `automobile`, `truck`, `van`, `sedan`, ...) and
   injects our `OttersDriveCarInteraction` into their `_super_affordances`.
   This is the same injection pattern the ground-click Otter's Center menu uses.
2. **The Drive bubble** is a custom interaction tuning (`otters_sims_center:drive_car`)
   defined in the script and generated into the `.package` by `tools/package_builder.py`.
3. **Free drive**: a 0.25s real-time alarm follows the active Sim. Every tick the car
   is placed at the Sim's position and rotated toward the Sim's movement direction.
   You steer by telling the Sim where to go (Go Here, walk somewhere, etc.), so the
   car skirts along the world's own navmesh with no custom pathfinding.
   A route-speed multiplier (default 3x) makes the ride feel faster than walking.
4. **Drive to another world**: reuses the game's Travel flow (queued from the
   phone's Travel affordance), then re-spawns a car next to your Sim after the new
   zone loads.

Everything engine-facing is wrapped defensively: on a patch where an API is missing
the feature logs once and degrades, and the rest of Otter's Sims Center keeps working.

## Files

| File | Purpose |
| --- | --- |
| `mod/otters_sims_center/driving.py` | Car discovery/injection, drive state machine, travel, spawn |
| `assets/car/otter_car.sculta` | Sculta-Pipe source for the car mesh |
| `assets/car/otter_car.obj` | Exported low-poly car mesh (3020 faces, watertight) |
| `assets/car/otter_car_preview.png` | Sculta 4-view studio render of the car |
| `tools/game_package_scan.py` | Read-only DBPF/RCOL/OBJD scanner for the installed game files |
| `tools/car_package_builder.py` | Rebuilds a host object's model with the car mesh (RCOL/MLOD/VBUF/IBUF encoder) |
| `tools/package_builder.py` | Adds the `Drive` interaction tuning + STBL strings |

## Mesh override pipeline (Otter's Ride in-game model)

The Sims 4 ships **no car object at all** (verified by scanning every installed package for car-named OBJECT tunings), so the car rides the game's own **rideable bicycle** mechanics:

1. `tools/game_package_scan.py` finds the host: `object_Vehicle_Bike`'s OBJD points at MODL `0x4eadad976e3b4880`.
2. `tools/car_package_builder.py` reads that MODL (an RCOL container with MODL, MLOD, MTST, VRTF, VBUF, IBUF, SKIN and MATD chunks) directly from the game files.
3. It packs the Sculta car vertices in the host's exact VRTF layout (Position Short4 / Normal UByte4N / UV Short2 / BlendIndex / BlendWeight / Tangent, stride 28), converts Z-up to Y-up, computes normals, cylindrical UVs and tangents.
4. It rebuilds VBUF + IBUF and collapses the MLOD to a single group that reuses group 0's material and skinning, then reassembles the RCOL keeping every other chunk byte-identical (so all private chunk references stay valid).
5. The result is written as a DBPF override package: `dist/OttersRide.package`.

Rebuild and deploy:

```powershell
python tools/car_package_builder.py --deploy
```

In game: place a bicycle (or use one already owned) - it renders as the Otter car while keeping the bike's ride interactions, footprint and seat. Delete `OttersRide.package` from the Mods folder to revert.

Known limitations of this first in-game pass: footprint/shadow remain bike-sized, the MODL header bounding box is still the bike's, and the VBUF swizzle-info reference is written as null. If the car renders garbled in game, try preserving the original swizzle reference before anything else.

## Regenerating the car model with Sculta

The car is modeled with [Sculta](https://github.com/wrong-nebula/sculta), a pure-Rust headless
3D engine for AI agents. Edit `assets/car/otter_car.sculta`, then:

```powershell
npx -y sculta-3d eval --strict --out assets/car/otter_car.obj --render assets/car/otter_car_preview.png assets/car/otter_car.sculta
```

`--strict` rejects booleans that silently shift, so a clean run means the car is watertight
(`WT=ok NM=0`). The script is written in metres, Z-up while modeling (Y = car length).

## Getting the placeholder model into the game

The OBJ is a starting point, not a packaged mesh yet. To use it:

1. Open the OBJ in Blender (or any DCC) and adjust proportions if you like.
2. Open Sims 4 Studio, clone a car object from the game (or a CC car you own).
3. In the Meshes tab, import the OBJ as the LOD0 mesh (and optionally lower LODs).
4. Save the package, drop it in your Mods folder, then use `otter.car status` in game
   to confirm the car class was found and the Drive bubble attached.

Until then, any existing car object (debug/CC) already gets the Drive bubble, because
the feature attaches itself to whatever car-like tunings the game has loaded.

## In-game testing checklist

1. Load a lot, press `Ctrl+Shift+C`, run `otter.car status`.
   - It should report cars on the lot (if you placed one) and whether car tunings were found.
2. Place or spawn a car: `otter.car spawn` (or place one from build/debug).
3. Click the car → **Drive** bubble should appear.
4. Click Drive, then click the ground somewhere far away (Go Here).
   - The car should follow your Sim and rotate toward the direction of travel.
5. Run `otter.drive` again (or click the bubble) to stop.
6. Set speed with `otter.carspeed 5` and compare.
7. Open **Otter's Center → Car & Driving → Drive to Another World...**
   - Travel UI should open; after arriving, a car should spawn near your Sim.

## Known limitations / next iteration

- The Sim walks inside the car rather than playing a true "sitting while driving"
  animation; making the Sim sit and moving the car itself would need custom
  pathfinding or a mount-style interaction. Next step: try the game's sit affordance
  while parked and a "ride" interaction while driving.
- Steering is "wherever you send your Sim" rather than direct car controls
  (WASD-style input is not exposed to script mods).
- Travel requires the phone's Travel affordance; if the game can't find it, a
  notification tells you to use the Map screen manually.
- The speed boost attaches to route-speed attributes if the patch exposes them;
  otherwise the car still follows at normal walking speed.
