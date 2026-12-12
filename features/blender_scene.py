"""Headless Blender worker for Canvas. The only input is a local job descriptor.

Run with a factory scene and disabled script auto-execution. One Blender unit
is one mm, +Z is up and the front is -Y. No external .blend is evaluated.
"""
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Quaternion
from mathutils.bvhtree import BVHTree
import numpy as np


def select(obj):
    for old in bpy.context.selected_objects:
        old.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def coordinates(mesh):
    xyz = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", xyz.ravel())
    return xyz


def set_coordinates(mesh, xyz):
    mesh.vertices.foreach_set("co", np.ascontiguousarray(xyz, dtype=np.float32).ravel())
    mesh.update()


def bounds(obj):
    corners = np.array(obj.bound_box, dtype=float)
    return corners.min(axis=0), corners.max(axis=0)


def half(obj, height, upper):
    """Intersect with a box aligned exactly to the requested horizontal plane."""
    low, high = bounds(obj)
    low -= 2
    high += 2
    if upper:
        low[2] = height
    else:
        high[2] = height
    bpy.ops.mesh.primitive_cube_add(size=2, location=(low + high) / 2)
    box = bpy.context.object
    box.scale = (high - low) / 2
    select(obj)
    modifier = obj.modifiers.new("分割", 'BOOLEAN')
    modifier.operation = 'INTERSECT'
    options = {i.identifier for i in modifier.bl_rna.properties['solver'].enum_items}
    modifier.solver = 'MANIFOLD' if 'MANIFOLD' in options else 'EXACT'
    modifier.object = box
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    bpy.data.objects.remove(box, do_unlink=True)
    if not obj.data.polygons:
        raise ValueError("分割没有产生有效的实体，请检查切面位置和主体网格。")
    lo, hi = bounds(obj)
    if abs((lo[2] if upper else hi[2]) - height) > .001:
        raise ValueError("切面未能正确生成，请先在 Blender 中修复主体或改变切面位置。")
    # The STL exporter's fan can overlap on a long concave cap (including
    # the eyelid folds). Triangulate n-gons explicitly in the editable scene.
    tri = obj.modifiers.new("剖面三角化", 'TRIANGULATE')
    tri.ngon_method = 'BEAUTY'
    tri.min_vertices = 5
    bpy.ops.object.modifier_apply(modifier=tri.name)


def sleep_relief(xyz, eye_gap):
    """Carve the sleep mask into the front, following the curved surface."""
    x, y, z = xyz.T
    front = np.clip((-y - 12) / 6, 0, 1)
    ax = np.abs(x)

    def stroke(px, py, radius):
        return np.exp(-(px * px + py * py) / (radius * radius))

    def arch(cx, cz, span, bend, radius):
        t = (ax - cx) / span
        v = np.clip(t, -1, 1)
        return stroke((t - v) * span, z - cz - bend * v * v, radius)

    # Curved eyelids, little muzzle, two whisker dots on either cheek.
    gap = eye_gap / 2
    detail = -1.8 * arch(gap, 28.1, min(5.7, .46 * gap), 2.25, 1.04)
    detail -= 1.3 * arch(2.05, 23.75, 2.05, 1.35, .74)
    detail += 2.1 * stroke(ax / 1.5, z - 26, 1.65)
    for offset, dz in ((0, 23.9), (3.1, 24.8), (6.2, 25.7)):
        detail += 1.25 * stroke(ax - max(14, gap + 1) - offset, z - dz, .95)

    # A raised, off-axis crescent with a tapered inner edge and two sparks.
    moon = np.minimum(5.8 - np.hypot(x, z - 40),
                      np.hypot(x - 2.45, z - 41.95) - 5.2)
    detail += 1.65 * np.clip(.5 + .56 * moon, 0, 1)
    for cx, cz, size in ((5.1, 42.2, 2.55), (9.5, 39.2, 1.25)):
        sparkle = np.abs(x - cx) * 1.25 + np.abs(z - cz) * .78
        detail += 1.65 * np.clip(.5 + .66 * (size - sparkle), 0, 1)
    y -= front * detail


def spirit(width, ear_height, eye_gap, split):
    """Sculpt a new mountain spirit in an 80 mm design space, then size it."""
    if not (40 <= width <= 120 and 6 <= ear_height <= 24 and
            12 <= eye_gap <= min(32, .5 * width)):
        raise ValueError("请核对造型参数，眼距不能超过宽度的一半。")
    scale = width / 80
    forms = []

    def lobe(center, radii, shape=None, angle=0):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=40)
        obj = bpy.context.object
        xyz = coordinates(obj.data)
        if shape:
            shape(*xyz.T)
        xyz *= radii
        if angle:
            c, s = math.cos(angle), math.sin(angle)
            xyz[:, (0, 2)] = xyz[:, (0, 2)] @ np.array([[c, s], [-s, c]])
        xyz += center
        set_coordinates(obj.data, xyz)
        forms.append(obj)

    def mountain(x, y, z):
        x *= 1 - .15 * z
        y *= 1 - .12 * z
        z[:] = np.sign(z) * np.abs(z) ** .9

    lobe((0, 0, 22), (39.5, 29.5, 30), mountain)
    for side in (-1, 1):
        def ear(x, y, z):
            x *= 1 - .63 * z
            y *= 1 - .35 * z
            y += .54 * np.exp(-5 * (x * x + (z - .27) ** 2)) * np.maximum(0, -y)
            x += side * .37 * z
        tip = 52 + ear_height / scale
        lobe((side * 23, -.2, (tip + 28) / 2), (11, 11, (tip - 28) / 2), ear)
        # Rounded paws tucked under the chin, with two shallow toe folds.
        def mitten(x, y, z):
            y += .12 * np.exp(-90 * (np.abs(x) - .24) ** 2) * np.maximum(-y, 0) * np.clip(.5 - z, 0, 1)
        lobe((side * 13, -25, 6.4), (9.1, 9.6, 10.2), mitten, -side * .47)

    # Curl the tapering tail across the back and turn the tip upwards.
    for i in range(21):
        t = i / 20
        p = (30 - 49 * t, 14 + 13.5 * math.sin(t * 2.32), 7 + 17 * t ** 4)
        r = 9.5 - 3.5 * t
        lobe(p, (r, r, r))

    select(forms[0])
    for part in forms[1:]:
        part.select_set(True)
    bpy.ops.object.join()
    obj = bpy.context.object
    obj.data.remesh_voxel_size = .39
    bpy.ops.object.voxel_remesh()
    smooth = obj.modifiers.new("光顺", 'SMOOTH')
    smooth.factor = .83
    smooth.iterations = 8
    bpy.ops.object.modifier_apply(modifier=smooth.name)
    xyz = coordinates(obj.data)
    xyz[:, 0] *= 80 / np.ptp(xyz[:, 0])
    sleep_relief(xyz, eye_gap / scale)
    set_coordinates(obj.data, xyz * scale)
    bpy.context.view_layer.update()
    if split:
        # Give both halves exactly the same diagonals on curved quads.
        # Unsplit scenes keep their quad surface for sculpting.
        tri = obj.modifiers.new("切面准备", 'TRIANGULATE')
        tri.quad_method = 'SHORTEST_DIAGONAL'
        bpy.ops.object.modifier_apply(modifier=tri.name)
    half(obj, 0, True)
    bpy.ops.object.shade_smooth_by_angle(angle=math.radians(38))
    return obj


def read_stl(path):
    before = set(bpy.context.scene.objects)
    bpy.ops.wm.stl_import(filepath=str(path), use_scene_unit=False, use_facet_normal=False)
    made = list(set(bpy.context.scene.objects) - before)
    if len(made) != 1 or not made[0].data.polygons:
        raise ValueError("Blender 无法载入 STL 的有效表面。")
    return made[0]


def edge_counts(mesh):
    # Count edge incidences entirely in Blender's embedded NumPy. Reading
    # millions of Python tuples here doubles the cost for studio-size sculpts.
    refs = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("edge_index", refs)
    counts = np.bincount(refs, minlength=len(mesh.edges))
    return int((counts == 1).sum()), int((counts > 2).sum())


def inspect(obj, tree, key):
    mesh = obj.data
    boundary, crowded = edge_counts(mesh)
    # A normal ray gives a conservative list of places to look, not proof of
    # wall thickness. The sampling budget is independent of mesh complexity.
    samples = min(4096, len(mesh.polygons))
    thin = 0
    for i in range(samples):
        face = mesh.polygons[i * len(mesh.polygons) // samples]
        inward = -face.normal
        _, normal, hit, distance = tree.ray_cast(face.center + inward * .001, inward, .799)
        if hit is not None and normal.dot(inward) > .50 and distance < .799:
            thin += 1
    return dict(id=key, triangles=len(mesh.loop_triangles), openEdges=boundary,
                nonManifoldEdges=crowded, samples=samples, thinSamples=thin)


def solid_bounds(bm, regions):
    """Ignore zero-thickness islands from coplanar contact at a support face."""
    low = np.full(3, np.inf)
    high = -low
    for seed in bm.verts:
        if seed.tag:
            continue
        stack = [seed]
        seed.tag = True
        points = []
        while stack:
            vert = stack.pop()
            points.append(vert.co[:])
            for edge in vert.link_edges:
                other = edge.other_vert(vert)
                if not other.tag:
                    other.tag = True
                    stack.append(other)
        lo, hi = np.min(points, axis=0), np.max(points, axis=0)
        if np.all(hi - lo > 1e-5):
            low = np.minimum(low, lo)
            high = np.maximum(high, hi)
            if len(regions) < 16:
                regions.append(np.round([lo, hi], 3).tolist())
    if np.isfinite(low).all():
        return np.round([low, high], 3).tolist()


def cassette_intersection(body, cassette, regions):
    """Quantify penetration separately from intended flush contact.

    Evaluate a disposable copy only. Skip unsupported or ambiguous meshes
    rather than converting a failed Boolean into a spurious zero volume.
    """
    if any(edge_counts(body.data)) or any(edge_counts(cassette.data)):
        return None, None
    probe = bpy.data.objects.new("接触检查", cassette.data)
    bpy.context.collection.objects.link(probe)
    bm = bmesh.new()
    try:
        mod = probe.modifiers.new("体积交集", 'BOOLEAN')
        if "MANIFOLD" not in mod.bl_rna.properties["solver"].enum_items.keys():
            return None, None
        mod.operation = 'INTERSECT'
        mod.solver = 'MANIFOLD'
        mod.object = body
        evaluated = probe.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = evaluated.data
        if len(mesh.polygons) > 100000:
            return None, None
        if not mesh.polygons:
            return 0, None
        # Guard against Boolean failures which silently return the operand.
        lo, hi = bounds(evaluated)
        for original in (body, cassette):
            a, b = bounds(original)
            if np.any(lo < a - .001) or np.any(hi > b + .001):
                return None, None
        bm.from_mesh(mesh)
        volume = abs(bm.calc_volume(signed=True))
        if not math.isfinite(volume):
            return None, None
        if volume < .0005:
            return 0, None
        return round(volume, 3), solid_bounds(bm, regions)
    except (RuntimeError, ValueError, ArithmeticError):
        return None, None
    finally:
        bm.free()
        bpy.data.objects.remove(probe, do_unlink=True)


def contacts(body, cassette, slab):
    # Detect surface contact, including intentional locating interfaces.
    # Sample a full upwards withdrawal without moving the object in the file.
    if not cassette:
        return []
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    tree = BVHTree.FromObject(body, graph)

    def compare(a, b, other, **details):
        check = BVHTree.FromObject(other, graph)
        return dict(a=a, b=b, intersects=bool(tree.overlap(check)), **details)

    results = [compare("body", "cassette", cassette)]
    if slab:
        lo = bounds(slab)[0][2]
        reach = max(0, bounds(body)[1][2] - lo) + 1
        original = coordinates(slab.data)
        for dz in np.linspace(0, reach, 17):
            set_coordinates(slab.data, original + (0, 0, dz))
            bpy.context.view_layer.update()
            results.append(compare("body", "slab", slab, dz=round(float(dz), 3)))
        set_coordinates(slab.data, original)
    regions = []
    volume, region = cassette_intersection(body, cassette, regions)
    results[0].update(overlapMm3=volume, boundsMm=region, regionsMm=regions)
    return results


def contact_warnings(tests):
    if not tests:
        return []
    warnings = []
    cassette = tests[0]
    volume, region = cassette["overlapMm3"], cassette["boundsMm"]
    if volume is None:
        state = "表面有交点，" if cassette["intersects"] else ""
        warnings.append(f"主体与卡托{state}重叠体积未能判定，请在 Blender 中复核。")
    elif volume > 0:
        where = ""
        if region:
            where = "（" + "，".join(f"{axis} {a:g} 至 {b:g}" for axis, a, b in
                                   zip("XYZ", *region)) + " mm）"
        warnings.append(f"主体与卡托重叠约 {volume:g} mm³{where}。请调整配合后再打样。")
    elif cassette["intersects"]:
        warnings.append("主体与卡托表面有接触，未测出明显重叠体积。请复核承托面和插销间隙。")
    hits = [p["dz"] for p in tests if p["b"] == "slab" and p["intersects"]]
    if hits:
        warnings.append(f"卡壳与主体表面有交点。向上抽出时，首个命中采样位置为 +{hits[0]:g} mm。")
    return warnings


def style(obj, key):
    names = {
        "body": "主体", "lower": "主体下部", "upper": "主体上部",
        "cassette": "共用卡托", "slab": "卡壳占位 · 不打印"
    }
    colors = {
        "body": (.50, .36, .73), "lower": (.30, .20, .55), "upper": (.65, .52, .91),
        "cassette": (.14, .55, .60), "slab": (1.0, .64, .31)
    }
    obj.name = obj.data.name = names[key]
    mat = bpy.data.materials.new(names[key])
    mat.diffuse_color = obj.color = (*colors[key], 1)
    obj.data.materials.append(mat)


def layout(parts, reference):
    limits = [bounds(obj) for obj in parts]
    low = np.min([p[0] for p in limits], axis=0)
    high = np.max([p[1] for p in limits], axis=0)
    center = (low + high) / 2
    span = max(high - low)
    if reference:
        image = bpy.data.images.load(str(reference))
        image.pack()
        image.filepath = "//Reference" + Path(reference).suffix
        guide = bpy.data.objects.new("设计参考 · 不打印", None)
        guide.empty_display_type = 'IMAGE'
        guide.data = image
        guide.empty_display_size = span
        guide.rotation_euler[0] = math.pi / 2
        guide.location = center - (span * 1.15, 0, 0)
        guide.hide_render = True
        bpy.context.collection.objects.link(guide)
        center[0] -= span * .575
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != 'VIEW_3D':
                continue
            space = area.spaces.active
            space.shading.color_type = 'MATERIAL'
            space.shading.show_cavity = True
            space.overlay.show_floor = False
            space.overlay.show_axis_x = space.overlay.show_axis_y = False
            space.overlay.show_cursor = False
            space.clip_end = max(3000, span * 10)
            region = space.region_3d
            region.view_distance = span * (1.65 if reference else 1.3)
            region.view_location = center
            region.view_perspective = 'ORTHO'
            region.view_rotation = Quaternion((1, 0, 0), math.pi / 2)


def build(path):
    root = path.parent
    job = json.loads(path.read_text(encoding="utf-8"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = .001
    scene.unit_settings.length_unit = 'MILLIMETERS'
    height = job.get("cutZ")
    body = (read_stl(job["body"]) if job.get("body") else
            spirit(job["width"], job["earHeight"], job["eyeGap"], height is not None))
    cassette = read_stl(job["cassette"]) if job.get("cassette") else None
    slab = read_stl(job["slab"]) if job.get("slab") else None
    if slab:
        style(slab, "slab")
        slab.display_type = 'WIRE'
        slab.hide_render = True
    tests = contacts(body, cassette, slab)
    warnings = contact_warnings(tests)
    parts = {"body": body}
    if height is not None:
        low, high = bounds(body)
        if not low[2] < height < high[2]:
            raise ValueError(f"分割高度须在主体的 {low[2]:.2f} 至 {high[2]:.2f} mm 之间。")
        if any(edge_counts(body.data)):
            raise ValueError("主体有开口或非流形边，请先在 Blender 中修复后再分割。")
        top = bpy.data.objects.new("切割副本", body.data.copy())
        bpy.context.collection.objects.link(top)
        half(body, height, False)
        half(top, height, True)
        parts = {"lower": body, "upper": top}
    if cassette:
        parts["cassette"] = cassette
    stats = []
    for key, obj in parts.items():
        style(obj, key)
        select(obj)
        bpy.context.view_layer.update()
        tree = BVHTree.FromObject(obj, bpy.context.evaluated_depsgraph_get())
        row = inspect(obj, tree, key)
        if row["openEdges"] or row["nonManifoldEdges"]:
            if key in ("lower", "upper"):
                raise ValueError("分割后存在未封闭的网格，请调整高度，或在 Blender 中修复。")
            warnings.append(f"{obj.name}出现开口或非流形边，请修复后再打印。")
        if row["thinSamples"]:
            warnings.append(f"{obj.name}有 {row['thinSamples']} 个法线抽样点疑似薄于 0.8 mm。")
        stats.append(row)
        if key != "cassette":
            bpy.ops.wm.stl_export(filepath=str(root / f"{key}.stl"), check_existing=False,
                                  export_selected_objects=True, use_scene_unit=False)
    select(body)
    layout(parts.values(), job.get("reference"))
    bpy.ops.wm.save_as_mainfile(filepath=str(root / "scene.blend"), compress=True)
    report = dict(parts=stats, contacts=tests, warnings=warnings)
    (root / "metadata.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    build(Path(sys.argv[sys.argv.index("--") + 1]))

