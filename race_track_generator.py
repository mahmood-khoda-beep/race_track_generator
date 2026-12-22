bl_info = {
    "name": "Race Track Generator",
    "author": "Mahmood Creates",
    "version": (1, 5, 0),
    "blender": (3, 0, 0),
    "location": "3D Viewport > Sidebar (N) > Road",
    "description": "Generates hilly terrain with a race-track loop, supports multiple "
                   "roads parented to the terrain, live terrain flattening and "
                   "point-spacing resampling",
    "category": "Object",
}

"""
Road generator add-on.

What it builds:
  * Terrain:  a subdivided grid with a Displace modifier driven by a Clouds texture.
  * "Track":  a closed Bezier loop extruded into a flat road, parented to the terrain.
  * Road base: terrain under every road is flattened to the road's height and eases
              back into the hills (Displace masked by a vertex group).
  * Start/finish line on the "Track" loop.

MULTIPLE ROADS
  Every CURVE object PARENTED TO THE TERRAIN is a road. Use "Add Road Curve" in the
  Road tab, or parent your own curve (select it, shift-select the Terrain last,
  Ctrl+P > Object (Keep Transform)). A newly parented curve with no bevel/extrude
  of its own is turned into a road automatically.

LIVE UPDATES
  Edit any road curve and, shortly after you stop, the terrain is rebuilt. Unparented
  or deleted a road? Press "Update Terrain Now".

APPLY SETTINGS
  With Live update on, settings apply by themselves. "Apply Settings" does it by hand.
  It pushes Width, Thickness, Lift, Shoulder, Blend, Sample step, Hill
  height and Noise scale to the existing scene without regenerating it, so your road
  curves are kept (and keep their heights). Track Shape, Margin and Resolution still
  need "Generate Track & Terrain".

ROAD SIZE
  Each road's Extrude and Bevel Depth (Curve properties) may be edited by hand; the
  terrain follows them. Changing Width or Thickness in the panel overwrites them on
  all roads.

EXPORT
  "Export FBX" saves the visible terrain, roads and start line, with the hills and
  road shapes converted to meshes. Your scene is not changed.

POINT SPACING
  "Resample" buttons rebuild the Bezier splines of roads with evenly spaced points.
  Leave Edit Mode first.

INSTALL
  Edit > Preferences > Add-ons > Install (or "Install from Disk" in 4.2+), pick this
  file, enable "Race Track & Road Generator". The panel is in the 3D viewport
  sidebar (N) > Road tab.
"""

import bisect
import math
import random
import time

import bpy
import numpy as np
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, FloatProperty, IntProperty, PointerProperty,
                       StringProperty)
from bpy_extras.io_utils import ExportHelper
from mathutils import Vector
from mathutils.geometry import interpolate_bezier

COLLECTION_NAME = "RaceTrack"
TRACK_NAME = "Track"
TERRAIN_NAME = "Terrain"
PROFILE_NAME = "RoadProfile"  # only used to convert older scenes
START_NAME = "StartLine"
MASK_NAME = "TrackMask"
MAX_TRACK_POINTS = 2000


# ----------------------------------------------------------------- settings --
def _schedule_update():
    """(Re)start the quiet period; one timer serves road edits and setting changes."""
    _LIVE["last"] = time.time()
    if not _LIVE["pending"]:
        _LIVE["pending"] = True
        bpy.app.timers.register(_live_timer, first_interval=cfg().update_delay)


_RESIZE = set()  # "width" / "thickness" changed in the panel but not applied yet


def _width_changed(self, context):
    _RESIZE.add("width")
    _setting_changed(self, context)


def _thickness_changed(self, context):
    _RESIZE.add("thickness")
    _setting_changed(self, context)


def _setting_changed(self, context):
    if self.live_update and bpy.data.objects.get(TERRAIN_NAME):
        _LIVE["apply"] = True
        _schedule_update()


class RoadGenSettings(bpy.types.PropertyGroup):
    # Track shape
    seed: IntProperty(name="Seed", default=3, min=0)
    track_radius: FloatProperty(name="Radius", description="Average radius of the loop",
                                default=100.0, min=10.0, unit="LENGTH")
    track_stretch: FloatProperty(name="Stretch", description="Elongate along X (1 = roundish)",
                                 default=1.35, min=0.5, max=3.0)
    harmonics: IntProperty(name="Harmonics", description="Shape complexity",
                           default=5, min=1, max=12)
    shape_variation: FloatProperty(name="Variation", description="Fraction of the radius",
                                   default=0.22, min=0.0, max=0.4)

    # Road
    track_width: FloatProperty(name="Width", description="Road width", default=12.0, min=1.0, unit="LENGTH",
        update=_width_changed)
    track_thickness: FloatProperty(name="Thickness", default=0.4, min=0.01, unit="LENGTH",
        update=_thickness_changed)
    track_lift: FloatProperty(name="Lift", description="Road surface height above flattened ground",
                              default=0.15, min=0.0, unit="LENGTH",
        update=_setting_changed)
    point_spacing: FloatProperty(name="Point spacing",
                                 description="Distance between curve points (used when generating "
                                             "the loop and by the Resample buttons)",
                                 default=4.0, min=0.5, max=100.0, unit="LENGTH")

    # Terrain
    terrain_margin: FloatProperty(name="Margin", description="Empty terrain beyond the loop",
                                  default=45.0, min=0.0, unit="LENGTH")
    terrain_res: FloatProperty(name="Resolution", description="Metres per terrain vertex "
                               "(smaller = smoother, slower)", default=1.0, min=0.25, unit="LENGTH")
    terrain_max_cuts: IntProperty(name="Max grid", description="Most terrain vertices per side. "
                                  "Large tracks get a coarser grid instead of freezing Blender",
                                  default=1000, min=100, max=4000)
    hill_height: FloatProperty(name="Hill height", default=14.0, min=0.0, unit="LENGTH",
        update=_setting_changed)
    noise_scale: FloatProperty(name="Noise scale", description="Larger = broader hills",
                               default=60.0, min=1.0,
        update=_setting_changed)

    # Road base
    base_shoulder: FloatProperty(name="Shoulder", description="Flat ground beyond each road edge",
                                 default=6.0, min=0.0, unit="LENGTH",
        update=_setting_changed)
    base_blend: FloatProperty(name="Blend", description="Distance over which the base eases into the hills",
                              default=25.0, min=0.1, unit="LENGTH",
        update=_setting_changed)
    sample_step: FloatProperty(name="Sample step", description="Metres between samples used to "
                               "flatten the terrain", default=1.0, min=0.25, unit="LENGTH",
        update=_setting_changed)

    # Live update
    live_update: BoolProperty(name="Live update", description="Update automatically after road edits and setting changes",
                              default=True)
    update_delay: FloatProperty(name="Delay", description="Seconds of calm after an edit before updating",
                                default=0.3, min=0.05, max=5.0)


def cfg(scene=None):
    return (scene or bpy.context.scene).road_gen


# ------------------------------------------------------------------ helpers --
def get_clean_collection(name):
    """Create (or empty) the collection that holds everything we generate."""
    coll = bpy.data.collections.get(name)
    if coll:
        for obj in list(coll.objects):
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if data and data.users == 0:
                if isinstance(data, bpy.types.Mesh):
                    bpy.data.meshes.remove(data)
                elif isinstance(data, bpy.types.Curve):
                    bpy.data.curves.remove(data)
    else:
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
    return coll


def make_material(name, color, roughness=0.9):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (*color, 1.0)
        bsdf.inputs["Roughness"].default_value = roughness
    return mat


def smooth_cyclic(values, radius):
    """Moving average that wraps around, so the loop closes without a seam."""
    n = len(values)
    window = 2 * radius + 1
    return [
        sum(values[(i + k) % n] for k in range(-radius, radius + 1)) / window
        for i in range(n)
    ]


# --------------------------------------------------------------- track shape --
def make_track_function(rng, s):
    """Return f(theta) -> Vector(x, y, 0). r(theta) = R * (1 + sum of harmonics);
    a radial function never crosses itself."""
    weights = [rng.uniform(0.5, 1.0) / k for k in range(1, s.harmonics + 1)]
    total = sum(weights)
    amps = [w / total * s.shape_variation for w in weights]
    phases = [rng.uniform(0, math.tau) for _ in amps]
    radius, stretch = s.track_radius, s.track_stretch

    def f(theta):
        r = 1.0
        for k, (a, ph) in enumerate(zip(amps, phases), start=2):
            r += a * math.cos(k * theta + ph)
        r *= radius
        return Vector((r * math.cos(theta) * stretch, r * math.sin(theta), 0.0))

    return f


def track_length(f, samples=2000):
    pts = [f(math.tau * i / samples) for i in range(samples)]
    return sum((pts[i] - pts[i - 1]).length for i in range(samples))


# ------------------------------------------------------------------- terrain --
def create_terrain(coll, size, s):
    cuts = max(16, min(s.terrain_max_cuts, int(size / s.terrain_res)))
    bpy.ops.mesh.primitive_grid_add(
        x_subdivisions=cuts, y_subdivisions=cuts, size=size, location=(0, 0, 0)
    )
    terrain = bpy.context.active_object
    terrain.name = TERRAIN_NAME

    for c in terrain.users_collection:
        c.objects.unlink(terrain)
    coll.objects.link(terrain)

    tex = bpy.data.textures.get("TerrainNoise") or bpy.data.textures.new(
        "TerrainNoise", type="CLOUDS"
    )
    tex.noise_scale = s.noise_scale
    tex.noise_depth = 4
    tex.noise_basis = "BLENDER_ORIGINAL"

    mod = terrain.modifiers.new("Displace", type="DISPLACE")
    mod.texture = tex
    mod.texture_coords = "LOCAL"
    mod.strength = s.hill_height
    mod.mid_level = 0.5

    terrain.data.materials.append(make_material("TerrainMat", (0.18, 0.30, 0.12)))
    bpy.ops.object.shade_smooth()
    return terrain


def make_height_sampler(terrain, s):
    """f(x, y) -> z on the displaced (evaluated) terrain; used once at creation."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    terrain_eval = terrain.evaluated_get(depsgraph)
    down = Vector((0, 0, -1))

    def height(x, y):
        hit, loc, _normal, _idx = terrain_eval.ray_cast(
            Vector((x, y, s.hill_height * 4)), down
        )
        return loc.z if hit else 0.0

    return height


# --------------------------------------------------------------------- roads --
def set_road_size(curve, s):
    """Extrude gives the width and bevel depth the thickness (centred on the curve)."""
    depth = s.track_thickness / 2.0
    curve.bevel_depth = depth
    curve.extrude = max(0.0, s.track_width / 2.0 - depth)


def road_half_width(road, s):
    """Half width of the curve's own Extrude + Bevel Depth (the panel Width if it has neither)."""
    half = road.data.extrude + road.data.bevel_depth
    return half if half > 0.0 else s.track_width / 2.0


def ensure_road_setup(road, s):
    """Turn a plain curve into a road. Curves with their own bevel/extrude are left alone."""
    curve = road.data
    old_profile = curve.bevel_object
    if old_profile is not None and old_profile.name.startswith(PROFILE_NAME):
        curve.bevel_object = None  # road made by an older version: convert it
        if not any(c.bevel_object == old_profile for c in bpy.data.curves):
            data = old_profile.data
            bpy.data.objects.remove(old_profile, do_unlink=True)
            if data.users == 0:
                bpy.data.curves.remove(data)
    elif old_profile is not None or curve.bevel_depth != 0.0 or curve.extrude != 0.0:
        return

    curve.dimensions = "3D"
    curve.twist_mode = "Z_UP"
    curve.bevel_mode = "ROUND"
    curve.bevel_resolution = 0
    curve.use_fill_caps = True
    set_road_size(curve, s)
    # Extrude stands upright by default; a 90 degree tilt lays the road flat.
    for spline in curve.splines:
        for p in (spline.bezier_points if spline.type == "BEZIER" else spline.points):
            p.tilt = math.radians(90.0)
    curve["road_gen"] = True  # "Apply Settings" resizes curves marked like this
    if not curve.materials:
        curve.materials.append(make_material("AsphaltMat", (0.05, 0.05, 0.055), 0.6))


def find_roads(terrain):
    """Curve objects parented directly to the terrain (excluding bevel profiles)."""
    roads = [o for o in bpy.data.objects if o.type == "CURVE" and o.parent == terrain]
    profile_names = {o.data.bevel_object.name for o in roads if o.data.bevel_object}
    return [o for o in roads if o.name not in profile_names]


def create_track(coll, terrain, f, s):
    """The generated loop: one cyclic Bezier spline over the natural hills."""
    height = make_height_sampler(terrain, s)
    length = track_length(f)

    # Very long loops get wider point spacing; thousands of points make editing crawl.
    n = max(16, min(MAX_TRACK_POINTS, int(length / max(0.5, s.point_spacing))))
    m = n * 4
    dense = [f(math.tau * j / m) for j in range(m)]
    zs = smooth_cyclic([height(p.x, p.y) for p in dense], 4)

    curve = bpy.data.curves.new("TrackCurve", type="CURVE")
    curve.resolution_u = 8
    spline = curve.splines.new("BEZIER")
    spline.bezier_points.add(n - 1)
    spline.use_cyclic_u = True
    for i, bp in enumerate(spline.bezier_points):
        p = dense[i * 4]
        bp.co = (p.x, p.y, zs[i * 4] + s.track_lift)
        bp.handle_left_type = "AUTO"
        bp.handle_right_type = "AUTO"

    track = bpy.data.objects.new(TRACK_NAME, curve)
    coll.objects.link(track)
    track.parent = terrain
    track.matrix_parent_inverse = terrain.matrix_world.inverted()
    ensure_road_setup(track, s)
    return track


def sample_road(obj, mat, s, step):
    """Polylines (xs, ys, ground_z, cyclic) for every spline, in terrain-local space."""
    out = []
    for spline in obj.data.splines:
        cyclic = spline.use_cyclic_u
        xs, ys, gz = [], [], []

        def add(p):
            xs.append(p.x)
            ys.append(p.y)
            gz.append(p.z - s.track_lift)

        if spline.type == "BEZIER":
            pts = spline.bezier_points
            n = len(pts)
            if n < 2:
                continue
            for i in range(n if cyclic else n - 1):
                p0, p1 = pts[i], pts[(i + 1) % n]
                a, b = mat @ p0.co, mat @ p1.co
                hr, hl = mat @ p0.handle_right, mat @ p1.handle_left
                res = max(3, int((b - a).length / step) + 1)
                for p in interpolate_bezier(a, hr, hl, b, res)[:-1]:
                    add(p)
            if not cyclic:
                add(mat @ pts[n - 1].co)
        else:  # POLY / NURBS: follow the control polygon
            pts = spline.points
            if len(pts) < 2:
                continue
            for p in pts:
                add(mat @ Vector(p.co[:3]))
        out.append((xs, ys, gz, cyclic))
    return out


# ------------------------------------------- flattening the terrain (live) --
_STATE = {}   # cached terrain grid info


def _grid_info(terrain):
    """Read the grid from the mesh every time, so edits such as Apply Scale are kept.
    Only the last vertex-group weights are cached."""
    mesh = terrain.data
    nv = len(mesh.vertices)

    co = np.empty(nv * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)

    n = int(round(math.sqrt(nv)))
    if n * n != nv:
        raise RuntimeError("Terrain is not a square grid")
    x0, y0 = float(co[:, 0].min()), float(co[:, 1].min())
    # X and Y spacing differ after a non-uniform scale has been applied.
    step_x = (float(co[:, 0].max()) - x0) / (n - 1)
    step_y = (float(co[:, 1].max()) - y0) / (n - 1)
    ix = np.rint((co[:, 0] - x0) / step_x).astype(np.intp)
    iy = np.rint((co[:, 1] - y0) / step_y).astype(np.intp)

    old = _STATE.get(terrain.name)
    info = {
        "nv": nv, "N": n, "step_x": step_x, "step_y": step_y, "x0": x0, "y0": y0,
        "gx": x0 + np.arange(n) * step_x, "gy": y0 + np.arange(n) * step_y,
        "ix": ix, "iy": iy, "co": co,
        "w_prev": old["w_prev"] if old and old["nv"] == nv else None,
    }
    _STATE[terrain.name] = info
    return info


def update_terrain(terrain, roads, s):
    """Level the terrain under all roads (see module docstring)."""
    info = _grid_info(terrain)
    cell = max(info["step_x"], info["step_y"])
    sample = max(s.sample_step, cell / 2.0)
    to_terrain = terrain.matrix_world.inverted()

    polylines = []
    for road in roads:
        mat = to_terrain @ road.matrix_world
        # Object scale widens the road too (e.g. after applying the terrain's scale).
        scale = (mat.col[0].xyz.length + mat.col[1].xyz.length) / 2.0
        flat_radius = road_half_width(road, s) * scale + max(s.base_shoulder, 1.5 * cell)
        polylines.extend((flat_radius, line) for line in sample_road(road, mat, s, sample))

    blend = max(1e-3, s.base_blend, 2.0 * cell)
    size, x0, y0 = info["N"], info["x0"], info["y0"]
    step_x, step_y = info["step_x"], info["step_y"]
    gx, gy = info["gx"], info["gy"]

    best_d = np.full((size, size), np.inf)
    best_z = np.zeros((size, size))

    # best_d is the distance beyond a road's flat area, so wide and narrow roads mix.
    for flat_radius, (xs, ys, gz, cyclic) in polylines:
        reach = flat_radius + blend
        n = len(xs)
        for k in range(n if cyclic else n - 1):
            k2 = (k + 1) % n
            ax, ay, az = xs[k], ys[k], gz[k]
            bx, by, bz = xs[k2], ys[k2], gz[k2]
            i0 = max(0, int((min(ax, bx) - reach - x0) // step_x))
            i1 = min(size, int((max(ax, bx) + reach - x0) // step_x) + 2)
            j0 = max(0, int((min(ay, by) - reach - y0) // step_y))
            j1 = min(size, int((max(ay, by) + reach - y0) // step_y) + 2)
            if i0 >= i1 or j0 >= j1:
                continue

            X = gx[i0:i1, None]
            Y = gy[None, j0:j1]
            dx, dy = bx - ax, by - ay
            l2 = dx * dx + dy * dy
            if l2 > 1e-9:
                t = np.clip(((X - ax) * dx + (Y - ay) * dy) / l2, 0.0, 1.0)
            else:
                t = np.zeros((i1 - i0, j1 - j0))
            d = np.hypot(X - (ax + t * dx), Y - (ay + t * dy)) - flat_radius
            z = az + t * (bz - az)

            sub_d = best_d[i0:i1, j0:j1]
            sub_z = best_z[i0:i1, j0:j1]
            closer = d < sub_d
            sub_d[closer] = d[closer]
            sub_z[closer] = z[closer]

    t = np.clip(best_d / blend, 0.0, 1.0)
    w = t * t * (3.0 - 2.0 * t)
    base = (1.0 - w) * best_z

    ix, iy = info["ix"], info["iy"]
    co = info["co"]
    co[:, 2] = base[ix, iy]
    mesh = terrain.data
    mesh.vertices.foreach_set("co", co.ravel())
    mesh.update()

    group = terrain.vertex_groups.get(MASK_NAME) or terrain.vertex_groups.new(name=MASK_NAME)
    w_v = np.round(w[ix, iy] * 200.0) / 200.0  # 201 levels, so vertices share calls
    prev = info["w_prev"]
    changed = np.arange(len(w_v)) if prev is None else np.nonzero(w_v != prev)[0]
    if len(changed):
        order = changed[np.argsort(w_v[changed], kind="stable")]
        values, starts = np.unique(w_v[order], return_index=True)
        for value, ids in zip(values, np.split(order, starts[1:])):
            group.add(ids.tolist(), float(value), "REPLACE")
    info["w_prev"] = w_v.copy()
    mod = terrain.modifiers.get("Displace")
    if mod:
        mod.vertex_group = group.name


def update_start_line(roads, s):
    """White strip across the generated loop at its first control point."""
    track = next((r for r in roads if r.name == TRACK_NAME), None)
    if track is None:
        return
    splines = [sp for sp in track.data.splines if sp.type == "BEZIER" and len(sp.bezier_points) > 1]
    if not splines:
        return
    pts = splines[0].bezier_points

    obj = bpy.data.objects.get(START_NAME)
    if obj is None:
        half_len, half_w = 0.75, road_half_width(track, s)
        mesh = bpy.data.meshes.new("StartLineMesh")
        mesh.from_pydata(
            [(-half_len, -half_w, 0), (half_len, -half_w, 0),
             (half_len, half_w, 0), (-half_len, half_w, 0)],
            [], [(0, 1, 2, 3)],
        )
        mesh.update()
        mesh.materials.append(make_material("LineMat", (0.95, 0.95, 0.95), 0.5))
        obj = bpy.data.objects.new(START_NAME, mesh)
        track.users_collection[0].objects.link(obj)

    half_w = road_half_width(track, s)
    for v in obj.data.vertices:
        v.co.y = math.copysign(half_w, v.co.y)

    mw = track.matrix_world
    p0, p1 = mw @ pts[0].co, mw @ pts[1].co
    obj.location = (p0.x, p0.y, p0.z + track.data.bevel_depth + 0.03)
    obj.rotation_euler = (0, 0, math.atan2(p1.y - p0.y, p1.x - p0.x))


_LIVE = {"last": 0.0, "pending": False, "apply": False, "busy": False, "roads": set()}


def update_all(terrain, s=None):
    """Set up any new roads, then rebuild the terrain and start line."""
    s = s or cfg()
    roads = find_roads(terrain)
    for road in roads:
        ensure_road_setup(road, s)
    update_terrain(terrain, roads, s)
    update_start_line(roads, s)
    _LIVE["roads"] = {r.name for r in roads}
    return len(roads)


# ------------------------------------------------------------ apply settings --
def apply_settings(terrain, s):
    """Push the panel values to the existing objects, then rebuild the road base."""
    # Only touch Extrude / Bevel Depth if Width or Thickness was changed, so sizes
    # edited by hand on a curve survive.
    for road in find_roads(terrain):
        curve = road.data
        if not curve.get("road_gen"):
            continue
        half = road_half_width(road, s)
        if "width" in _RESIZE:
            half = s.track_width / 2.0
        if "thickness" in _RESIZE:
            curve.bevel_depth = s.track_thickness / 2.0
        if _RESIZE:
            curve.extrude = max(0.0, half - curve.bevel_depth)
    _RESIZE.clear()

    mod = terrain.modifiers.get("Displace")
    if mod:
        mod.strength = s.hill_height
        if mod.texture:
            mod.texture.noise_scale = s.noise_scale

    # The start line is built to the road width, so remove it and let it be rebuilt.
    line = bpy.data.objects.get(START_NAME)
    if line:
        mesh = line.data
        bpy.data.objects.remove(line, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)

    _STATE.clear()  # the cache can be out of date after an undo
    return update_all(terrain, s)


# ---------------------------------------------------- point spacing (resample) --
def resample_road(obj, spacing):
    """Rebuild every Bezier spline of a road with evenly spaced points."""
    curve = obj.data
    rebuilt = 0
    for old in list(curve.splines):
        if old.type != "BEZIER":
            continue
        pts = old.bezier_points
        n = len(pts)
        cyclic = old.use_cyclic_u
        if n < 2:
            continue

        dense = []
        for i in range(n if cyclic else n - 1):
            p0, p1 = pts[i], pts[(i + 1) % n]
            res = max(3, int((p1.co - p0.co).length / 0.5) + 1)
            dense.extend(interpolate_bezier(p0.co, p0.handle_right, p1.handle_left, p1.co, res)[:-1])
        dense.append(pts[0].co.copy() if cyclic else pts[n - 1].co.copy())

        cum = [0.0]
        for a, b in zip(dense, dense[1:]):
            cum.append(cum[-1] + (b - a).length)
        total = cum[-1]
        if total < 1e-6:
            continue

        count = max(3 if cyclic else 2, int(round(total / spacing)))
        targets = [total * k / count for k in range(count if cyclic else count + 1)]
        positions = []
        for dist in targets:
            j = min(bisect.bisect_right(cum, dist) - 1, len(dense) - 2)
            seg = cum[j + 1] - cum[j]
            t = (dist - cum[j]) / seg if seg > 1e-9 else 0.0
            positions.append(dense[j].lerp(dense[j + 1], t))

        tilt = pts[0].tilt
        new = curve.splines.new("BEZIER")
        new.bezier_points.add(len(positions) - 1)
        for bp, p in zip(new.bezier_points, positions):
            bp.co = p
            bp.tilt = tilt
            bp.handle_left_type = "AUTO"
            bp.handle_right_type = "AUTO"
        new.use_cyclic_u = cyclic
        new.resolution_u = old.resolution_u
        curve.splines.remove(old)
        rebuilt += 1
    return rebuilt


# ---------------------------------------------------------------- operators --
class ROAD_OT_generate(bpy.types.Operator):
    bl_idname = "road.generate"
    bl_label = "Generate Track & Terrain"
    bl_description = ("Build terrain and the track loop from scratch. Replaces everything "
                      f'inside the "{COLLECTION_NAME}" collection')
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        if bpy.data.collections.get(COLLECTION_NAME) and \
                bpy.data.collections[COLLECTION_NAME].objects:
            return context.window_manager.invoke_confirm(self, event)
        return self.execute(context)

    def execute(self, context):
        s = cfg(context.scene)
        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        _STATE.clear()
        rng = random.Random(s.seed)
        f = make_track_function(rng, s)

        extent = s.track_radius * (1.0 + s.shape_variation) * max(s.track_stretch, 1.0)
        size = 2.0 * (extent + s.terrain_margin)

        coll = get_clean_collection(COLLECTION_NAME)
        terrain = create_terrain(coll, size, s)
        create_track(coll, terrain, f, s)

        context.view_layer.update()
        count = update_all(terrain, s)
        self.report({"INFO"}, f"Generated terrain with {count} road(s)")
        return {"FINISHED"}


class ROAD_OT_update_terrain(bpy.types.Operator):
    bl_idname = "road.update_terrain"
    bl_label = "Update Terrain Now"
    bl_description = "Rebuild the road base from all curves parented to the terrain"

    def execute(self, context):
        terrain = bpy.data.objects.get(TERRAIN_NAME)
        if terrain is None:
            self.report({"ERROR"}, f'No "{TERRAIN_NAME}" object found')
            return {"CANCELLED"}
        count = update_all(terrain, cfg(context.scene))
        self.report({"INFO"}, f"Updated terrain for {count} road(s)")
        return {"FINISHED"}


class ROAD_OT_apply_settings(bpy.types.Operator):
    bl_idname = "road.apply_settings"
    bl_label = "Apply Settings"
    bl_description = ("Apply road and hill settings to the existing track without "
                      "regenerating it")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        terrain = bpy.data.objects.get(TERRAIN_NAME)
        if terrain is None:
            self.report({"ERROR"}, f'No "{TERRAIN_NAME}" object found')
            return {"CANCELLED"}
        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        count = apply_settings(terrain, cfg(context.scene))
        self.report({"INFO"}, f"Applied settings to {count} road(s)")
        return {"FINISHED"}


class ROAD_OT_export_fbx(bpy.types.Operator, ExportHelper):
    bl_idname = "road.export_fbx"
    bl_label = "Export FBX"
    bl_description = "Save the terrain, roads and start line as an FBX file"

    filename_ext = ".fbx"
    filter_glob: StringProperty(default="*.fbx", options={"HIDDEN"})

    def execute(self, context):
        terrain = bpy.data.objects.get(TERRAIN_NAME)
        if terrain is None:
            self.report({"ERROR"}, f'No "{TERRAIN_NAME}" object found')
            return {"CANCELLED"}
        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        # Don't export a stale terrain if an automatic update is still waiting.
        if _LIVE["pending"]:
            if bpy.app.timers.is_registered(_live_timer):
                bpy.app.timers.unregister(_live_timer)
            _LIVE["last"] = 0.0
            _live_timer()

        wanted = [terrain, *find_roads(terrain), bpy.data.objects.get(START_NAME)]
        objects = [o for o in wanted if o and o.visible_get()]
        if not objects:
            self.report({"ERROR"}, "Nothing visible to export")
            return {"CANCELLED"}

        view_layer = context.view_layer
        selected, active = list(context.selected_objects), view_layer.objects.active
        try:
            bpy.ops.object.select_all(action="DESELECT")
            for obj in objects:
                obj.select_set(True)
            view_layer.objects.active = terrain
            bpy.ops.export_scene.fbx(
                filepath=self.filepath,
                use_selection=True,
                object_types={"MESH", "OTHER"},  # "OTHER" turns road curves into meshes
                use_mesh_modifiers=True,         # bakes the Displace hills
                apply_scale_options="FBX_SCALE_ALL",
            )
        finally:
            bpy.ops.object.select_all(action="DESELECT")
            for obj in selected:
                obj.select_set(True)
            view_layer.objects.active = active
        self.report({"INFO"}, f"Exported {len(objects)} object(s) to {self.filepath}")
        return {"FINISHED"}


class ROAD_OT_add_road(bpy.types.Operator):
    bl_idname = "road.add_road"
    bl_label = "Add Road Curve"
    bl_description = "Add a Bezier curve at the 3D cursor and parent it to the terrain"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        terrain = bpy.data.objects.get(TERRAIN_NAME)
        if terrain is None:
            self.report({"ERROR"}, f'No "{TERRAIN_NAME}" object found')
            return {"CANCELLED"}
        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.curve.primitive_bezier_curve_add(
            radius=10.0, location=context.scene.cursor.location, align="WORLD")
        road = context.active_object
        road.name = "Road"
        for c in road.users_collection:
            c.objects.unlink(road)
        terrain.users_collection[0].objects.link(road)
        road.parent = terrain
        road.matrix_parent_inverse = terrain.matrix_world.inverted()
        update_all(terrain, cfg(context.scene))
        return {"FINISHED"}


class ROAD_OT_resample_points(bpy.types.Operator):
    bl_idname = "road.resample_points"
    bl_label = "Resample Road Points"
    bl_description = "Rebuild road curves with evenly spaced points (uses 'Point spacing')"
    bl_options = {"REGISTER", "UNDO"}

    only_selected: BoolProperty(name="Only Selected", default=True)

    def execute(self, context):
        terrain = bpy.data.objects.get(TERRAIN_NAME)
        if terrain is None:
            self.report({"ERROR"}, f'No "{TERRAIN_NAME}" object found')
            return {"CANCELLED"}
        roads = find_roads(terrain)
        if self.only_selected:
            roads = [r for r in roads if r.select_get()]
        if not roads:
            self.report({"WARNING"}, "No matching road curves (parented to the terrain)")
            return {"CANCELLED"}
        if any(r.mode != "OBJECT" for r in roads):
            self.report({"WARNING"}, "Leave Edit Mode first")
            return {"CANCELLED"}

        s = cfg(context.scene)
        spacing = max(0.5, s.point_spacing)
        rebuilt = sum(resample_road(r, spacing) for r in roads)
        update_all(terrain, s)
        self.report({"INFO"}, f"Resampled {rebuilt} spline(s) at {spacing:g} m")
        return {"FINISHED"}


# ----------------------------------------------------------------------- UI --
class ROAD_PT_main(bpy.types.Panel):
    bl_idname = "ROAD_PT_main"
    bl_label = "Road Tools"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Road"

    def draw(self, context):
        layout = self.layout
        s = cfg(context.scene)

        layout.operator("road.generate", icon="MESH_GRID")
        layout.operator("road.apply_settings", icon="CHECKMARK")
        layout.operator("road.export_fbx", icon="EXPORT")
        layout.separator()

        col = layout.column(align=True)
        col.operator("road.add_road", icon="CURVE_BEZCURVE")
        col.operator("road.update_terrain", icon="FILE_REFRESH")

        layout.separator()
        layout.prop(s, "point_spacing")
        row = layout.row(align=True)
        row.operator("road.resample_points", text="Selected").only_selected = True
        row.operator("road.resample_points", text="All").only_selected = False

        layout.separator()
        row = layout.row(align=True)
        row.prop(s, "live_update", toggle=True)
        sub = row.row(align=True)
        sub.active = s.live_update
        sub.prop(s, "update_delay", text="Delay")

        terrain = bpy.data.objects.get(TERRAIN_NAME)
        count = len(find_roads(terrain)) if terrain else 0
        layout.label(text=f"Roads parented to terrain: {count}")


class ROAD_PT_track(bpy.types.Panel):
    bl_idname = "ROAD_PT_track"
    bl_label = "Track Shape"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Road"
    bl_parent_id = "ROAD_PT_main"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        s = cfg(context.scene)
        col = self.layout.column(align=True)
        for name in ("seed", "track_radius", "track_stretch", "harmonics", "shape_variation"):
            col.prop(s, name)


class ROAD_PT_road(bpy.types.Panel):
    bl_idname = "ROAD_PT_road"
    bl_label = "Road"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Road"
    bl_parent_id = "ROAD_PT_main"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        s = cfg(context.scene)
        col = self.layout.column(align=True)
        for name in ("track_width", "track_thickness", "track_lift",
                     "base_shoulder", "base_blend", "sample_step"):
            col.prop(s, name)


class ROAD_PT_terrain(bpy.types.Panel):
    bl_idname = "ROAD_PT_terrain"
    bl_label = "Terrain"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Road"
    bl_parent_id = "ROAD_PT_main"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        s = cfg(context.scene)
        col = self.layout.column(align=True)
        for name in ("terrain_margin", "terrain_res", "terrain_max_cuts", "hill_height", "noise_scale"):
            col.prop(s, name)


# --------------------------------------------------------- live update hook --
def _live_timer():
    scene = bpy.context.scene
    delay = cfg(scene).update_delay
    # Trailing debounce: wait until the edit has been quiet for `delay`.
    if time.time() - _LIVE["last"] < delay:
        return delay
    _LIVE["pending"] = False
    terrain = bpy.data.objects.get(TERRAIN_NAME)
    apply, _LIVE["apply"] = _LIVE["apply"], False
    if terrain is not None:
        _LIVE["busy"] = True  # ignore the depsgraph updates our own changes cause
        try:
            (apply_settings if apply else update_all)(terrain, cfg(scene))
            bpy.context.view_layer.update()
        except Exception as exc:  # never let a bad edit break the viewport
            print("Road live update failed:", exc)
        finally:
            _LIVE["busy"] = False
    return None


def _is_road_object(obj, terrain):
    return obj.type == "CURVE" and (obj.parent == terrain or obj.name in _LIVE["roads"])


@persistent
def _track_live_update(scene, depsgraph):
    if _LIVE["busy"] or not hasattr(scene, "road_gen") or not scene.road_gen.live_update:
        return
    terrain = bpy.data.objects.get(TERRAIN_NAME)
    if terrain is None:
        return
    for u in depsgraph.updates:
        if not (u.is_updated_geometry or u.is_updated_transform):
            continue
        ref = u.id.original
        if isinstance(ref, bpy.types.Object):
            hit = _is_road_object(ref, terrain)
        elif isinstance(ref, bpy.types.Curve):
            hit = any(o.data == ref and _is_road_object(o, terrain)
                      for o in bpy.data.objects if o.type == "CURVE")
        else:
            hit = False
        if hit:
            _schedule_update()
            return


@persistent
def _on_load_post(_dummy):
    """Cached grid data belongs to the previous file; start clean."""
    _STATE.clear()
    _RESIZE.clear()
    _LIVE.update(pending=False, apply=False, roads=set())


# ------------------------------------------------------------- registration --
_CLASSES = (
    RoadGenSettings,
    ROAD_OT_generate,
    ROAD_OT_update_terrain,
    ROAD_OT_add_road,
    ROAD_OT_export_fbx,
    ROAD_OT_apply_settings,
    ROAD_OT_resample_points,
    ROAD_PT_main,
    ROAD_PT_track,
    ROAD_PT_road,
    ROAD_PT_terrain,
)


def _remove_handlers():
    for lst, name in ((bpy.app.handlers.depsgraph_update_post, "_track_live_update"),
                      (bpy.app.handlers.load_post, "_on_load_post")):
        for h in list(lst):
            if getattr(h, "__name__", "") == name:
                lst.remove(h)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.road_gen = PointerProperty(type=RoadGenSettings)

    _remove_handlers()
    bpy.app.handlers.depsgraph_update_post.append(_track_live_update)
    bpy.app.handlers.load_post.append(_on_load_post)


def unregister():
    _remove_handlers()
    if bpy.app.timers.is_registered(_live_timer):
        bpy.app.timers.unregister(_live_timer)
    _STATE.clear()
    _LIVE.update(pending=False, apply=False, roads=set())

    if hasattr(bpy.types.Scene, "road_gen"):
        del bpy.types.Scene.road_gen
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    try:
        unregister()
    except Exception:
        pass
    register()
