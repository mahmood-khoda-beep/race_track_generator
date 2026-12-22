# Race Track Generator

A Blender add-on that generates hilly terrain with a race-track loop, then keeps the ground flattened under any roads you draw. Edit a road curve and the terrain updates live.

## Features

- **Procedural terrain**: a subdivided grid displaced by a Clouds texture.
- **Race-track loop**: a closed, non-self-intersecting Bezier circuit swept into a flat road slab, with a start/finish line.
- **Multiple roads**: any curve parented to the terrain becomes a road automatically (curve Extrude for width, Bevel Depth for thickness, 90° tilt to lie flat, asphalt material).
- **Road base**: the terrain under every road is flattened to the road's height and eases back into the hills (Displace masked by a vertex group).
- **Live updates**: edit a road in Edit Mode or move it, and the terrain rebuilds shortly after you stop.
- **Point spacing**: resample roads to evenly spaced Bezier points.
- **Everything configurable** from the sidebar and saved with the .blend file.

## Requirements

- Blender 3.0 or newer (written against the 3.x / 4.x Python API)
- NumPy (bundled with Blender)

## Installation

1. Download `race_track_generator.py`.
2. In Blender, open **Edit > Preferences > Add-ons > Install** (in Blender 4.2+, use **Install from Disk**).
3. Select `race_track_generator.py` and enable **Race Track Generator**.

The panel appears in the 3D viewport sidebar (press `N`) under the **Road** tab.

## Quick start

1. Open the **Road** tab and click **Generate Track & Terrain**.
2. Orbit around: you now have a hilly terrain with a track loop laid over it.
3. Select the `Track` curve, enter Edit Mode, and move some points. The terrain follows after a short delay.

## Do not scale the terrain or roads

**Do not scale the `Terrain` or road objects** (with `S` or the Scale fields), and do not use **Apply > Scale** on them. Scaling also stretches the road widths and hills, so they no longer match the values in the panel.

To change the size of the track, use **Radius** instead:

1. Open the **Road** tab and expand **Track Shape**.
2. Set **Radius**.
3. Click **Generate Track & Terrain**.

Generating replaces everything in the `RaceTrack` collection, including roads you added, so choose the radius before adding your own roads. For more ground around the track use **Margin** (under **Terrain**), and for wider roads use **Width** (under **Road**).

## Adding more roads

Every **curve object parented to the terrain** is a road. Curves that are not parented to it are ignored.

- Click **Add Road Curve** to add a Bezier curve at the 3D cursor, already parented to the terrain, or
- Add your own curve (Bezier, Poly or NURBS), select it, shift-select the `Terrain` last, and press `Ctrl+P > Object (Keep Transform)`.

A newly parented curve with no bevel or extrude of its own is turned into a road automatically. NURBS splines are followed as a straight-line control polygon, and a curve may contain several splines. All roads share the same width.

The terrain follows each road's **height**: raise or lower a point and the ground is cut or filled to meet it.

## Panel reference

| Control | What it does |
| --- | --- |
| **Generate Track & Terrain** | Builds terrain and the track loop from scratch. Replaces everything in the `RaceTrack` collection (asks for confirmation). |
| **Add Road Curve** | Adds a Bezier curve at the 3D cursor, parented to the terrain. |
| **Apply Settings** | Runs automatically while Live update is on; the button does it by hand. Applies Width, Thickness, Lift, Shoulder, Blend, Sample step, Hill height and Noise scale to the existing scene without regenerating. Road curves and their heights are kept. A road's own Extrude / Bevel Depth is only overwritten if you changed Width / Thickness; the terrain follows each road's own size. |
| **Max grid** | Most terrain vertices per side (default 1000). Large tracks get a coarser grid, with a wider flat area around roads, instead of freezing Blender. |
| **Export FBX** | Saves the visible terrain, roads and start line to an `.fbx` file, with hills and roads converted to meshes. The scene is not changed. |
| **Update Terrain Now** | Rebuilds the road base manually. Use after unparenting or deleting a road. |
| **Point spacing** | Distance in metres between curve points. Used when the loop is generated and by the Resample buttons. |
| **Resample (Selected / All)** | Rebuilds the Bezier splines of those roads with evenly spaced points (same shape, auto handles). Replaces hand-tuned handles; `Ctrl+Z` undoes it. Leave Edit Mode first. |
| **Live update / Delay** | Toggle live terrain updates and set how long to wait after an edit before updating. |

### Settings (collapsible sub-panels)

- **Track Shape**: seed, radius, stretch, harmonics, variation.
- **Road**: width, thickness, lift, shoulder, blend, sample step.
- **Terrain**: margin, resolution, hill height, noise scale.

## Notes and limitations

- To change the road width on an existing scene, set **Width** and press **Apply Settings**. Track Shape, Margin and Resolution still require regenerating.
- Generating replaces the contents of the `RaceTrack` collection, including any roads you added to it.
- The terrain must stay a square grid (the one the add-on creates) for flattening to work.
- Lower **Resolution** values give smoother terrain but slower updates.

## License

No license
