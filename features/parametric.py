"""Trusted, dimension-driven mm/Z-up geometry for the Canvas model editor.

Only the bundled cassette uses OpenSCAD. The local stand and the slab use
the same section/extrusion code, with no executable or third-party dependency.
Assembly is an inspection mesh with contiguous facet ranges, not a solid union.
"""
from functools import lru_cache
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading

from . import model_nodes


def _field(group, key, label, default, low, high, step, unit="mm"):
    return dict(key=key, label=label, default=default, min=low, max=high,
                step=step, unit=unit, group=group)


_STAND = [
    _field("基础尺寸", "width", "底座宽度", 96, 70, 140, 1),
    _field("基础尺寸", "depth", "底座进深", 42, 30, 60, 1),
    _field("基础尺寸", "height", "底座高度", 18, 10, 42, 0.5),
    _field("卡槽", "gap", "卡槽净宽", 1.4, 0.6, 5, 0.1),
    _field("卡槽", "slot_depth", "开槽深度", 12, 2, 30, 0.5),
    _field("卡槽", "tilt", "后倾角", 12, 0, 20, 1, "°"),
    _field("边缘", "radius", "上沿圆角", 6, 0, 15, 0.5),
    _field("边缘", "bevel", "底边倒角", 1.2, 0, 3, 0.1),
]
_CASSETTE = [
    _field("透明卡壳", "slab_height", "卡壳高度", 140, 90, 220, 0.1),
    _field("透明卡壳", "slab_width", "卡壳宽度", 81, 70, 140, 0.1),
    _field("透明卡壳", "slab_thickness", "卡壳厚度", 7, 3, 16, 0.1),
    _field("配合间隙", "side_clearance", "每侧间隙", 0.4, 0.05, 2, 0.05),
    _field("配合间隙", "face_clearance", "每面间隙", 0.3, 0.05, 2, 0.05),
    _field("卡托结构", "side_wall", "侧壁厚度", 2.2, 1.8, 6, 0.1),
    _field("卡托结构", "back_wall", "背板厚度", 2.6, 1.6, 6, 0.1),
    _field("卡托结构", "front_wall", "前挡板厚度", 1.8, 1.6, 6, 0.1),
    _field("卡托结构", "seat_thickness", "承托底板厚度", 3, 2, 8, 0.1),
    _field("卡托结构", "exposed_at_top", "顶部露出高度", 33, 0, 90, 0.5),
    _field("卡托结构", "seat_base_z", "底面标高", 26, 6, 100, 0.5),
]
_ASSEMBLY = [
    _field("装配预览", "show_slab", "显示卡壳占位", 1, 0, 1, 1, ""),
    _field("装配预览", "body_x", "主体左右 X", 0, -200, 200, 0.1),
    _field("装配预览", "body_y", "主体前后 Y", 0, -200, 200, 0.1),
    _field("装配预览", "body_z", "主体上下 Z", 0, -200, 200, 0.1),
] + _CASSETTE
_TEMPLATES = {
    "stand": ("桌面卡座", _STAND),
    "cassette": ("共用卡托", _CASSETTE),
    "assembly": ("展示架装配", _ASSEMBLY),
}


def _openscad():
    for path in ("/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD",
                 "/opt/homebrew/bin/openscad", "/usr/local/bin/openscad"):
        if Path(path).is_file() and os.access(path, os.X_OK):
            return path
    return shutil.which("openscad")


def catalog():
    return dict(openscad=bool(_openscad()), templates=[
        dict(kind=kind, name=name, fields=[dict(f) for f in fields])
        for kind, (name, fields) in _TEMPLATES.items()
    ])


def normalize(kind, params):
    """Accept numeric dimensions only. The same limits apply to UI and AI edits."""
    if not isinstance(kind, str) or kind not in _TEMPLATES:
        raise ValueError("请选择已有的建模模板。")
    fields = _TEMPLATES[kind][1]
    if not isinstance(params, dict) or set(params).difference(f["key"] for f in fields):
        raise ValueError("参数与所选模板不匹配。")
    values = {}
    for f in fields:
        value = params.get(f["key"], f["default"])
        lo, hi, step = f["min"], f["max"], f["step"]
        if type(value) not in (int, float) or not lo <= value <= hi:
            raise ValueError(f"{f['label']}须在 {lo} 至 {hi} {f['unit']} 之间。")
        rounded = round(lo + round((value - lo) / step) * step, 4)
        if abs(value - rounded) > 1e-7:
            raise ValueError(f"{f['label']}请按 {step} {f['unit']} 调整。")
        values[f["key"]] = rounded
    if kind == "stand":
        h, drop = values["height"], values["slot_depth"]
        if h - drop < 1:
            raise ValueError("槽底须保留至少 1 mm，请减小开槽深度或加高底座。")
        if h - values["radius"] - values["bevel"] < 0.5:
            raise ValueError("圆角和倒角过大，请减小半径或加高底座。")
        angle = math.radians(values["tilt"])
        # Check both ends of each inclined wall against a rectangle inside
        # the rounded profile. Gap is measured perpendicular to the walls.
        half_gap = values["gap"] / (2 * math.cos(angle))
        reach = max(1, abs(1 - drop * math.tan(angle))) + half_gap
        if reach + max(values["radius"], values["bevel"]) + 1 > values["depth"] / 2:
            raise ValueError("卡槽离外壁太近，请增加进深或减小后倾角、槽宽或圆角。")
    elif values["slab_height"] - values["exposed_at_top"] <= 48:
        raise ValueError("卡壳高度扣除顶部露出后须超过 48 mm。")
    return values


# Counter-clockwise profile, seen from the high end of the extrusion axis.
def _arc(x, y, radius, start, steps):
    if not radius:
        yield x, y
        return
    for i in range(steps + 1):
        t = math.radians(start + 90 * i / steps)
        yield x + radius * math.cos(t), y + radius * math.sin(t)


def _stand_section(p):
    l, h, r, b = p["depth"] / 2, p["height"], p["radius"], p["bevel"]
    a = math.radians(p["tilt"])
    half = p["gap"] / (2 * math.cos(a))
    bottom, z = 1 - p["slot_depth"] * math.tan(a), h - p["slot_depth"]
    yield -l + b, 0
    yield l - b, 0
    if b:
        yield l, b
    yield from _arc(l - r, h - r, r, 0, 16)
    yield 1 + half, h
    yield bottom + half, z
    yield bottom - half, z
    yield 1 - half, h
    yield from _arc(-l + r, h - r, r, 90, 16)
    if b:
        yield -l, b


def _slab_section(p):
    x = p["slab_width"] / 2 - 4
    low = p["seat_base_z"] + p["seat_thickness"] + 4
    high = low + p["slab_height"] - 8
    for cx, cy, angle in ((x, low, -90), (x, high, 0), (-x, high, 90), (-x, low, 180)):
        yield from _arc(cx, cy, 4, angle, 12)


def _cross(a, b, c):
    return (b[0]-a[0]) * (c[1]-a[1]) - (b[1]-a[1]) * (c[0]-a[0])


def _triangles(points):
    # Ear clipping for the concave slot. A vertex on an ear's diagonal
    # disqualifies that ear, otherwise a T-junction can occur on a flat edge.
    loop = list(range(len(points)))
    while len(loop) > 2:
        for i, mid in enumerate(loop):
            left, right = loop[i - 1], loop[(i + 1) % len(loop)]
            a, b, c = points[left], points[mid], points[right]
            if _cross(a, b, c) <= 1e-8:
                continue
            if any(min(_cross(a, b, points[j]), _cross(b, c, points[j]),
                       _cross(c, a, points[j])) >= -1e-8
                   for j in loop if j not in (left, mid, right)):
                continue
            yield left, mid, right
            del loop[i]
            break
        else:
            raise ValueError("截面无法封闭，请检查开槽和边缘尺寸。")


def binary_header(count):
    return struct.pack("<80sI", b"Juu Studio Canvas | mm Z-up", count)


def _normal(a, b, c):
    u = (b[0]-a[0], b[1]-a[1], b[2]-a[2])
    v = (c[0]-a[0], c[1]-a[1], c[2]-a[2])
    return u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]


def _extrude(section, half, slab=False, center_y=0):
    points = list(section)

    def plane(d):
        return [(u, center_y-d, v) if slab else (d, u, v) for u, v in points]

    low, high = plane(-half), plane(half)
    data = bytearray(binary_header(4 * len(points) - 4))

    def facet(a, b, c):
        x, y, z = _normal(a, b, c)
        length = math.hypot(x, y, z)
        if length <= 1e-10:
            raise ValueError("截面上出现零面积三角形。")
        data.extend(struct.pack("<12f2x", x/length, y/length, z/length, *a, *b, *c))

    for i, j, k in _triangles(points):
        facet(high[i], high[j], high[k])
        facet(low[k], low[j], low[i])
    for i in range(len(points)):
        facet(low[i - 1], low[i], high[i])
        facet(low[i - 1], high[i], high[i - 1])
    return bytes(data)


_STAND_SOURCE = """
slot_center = 1;
steps = 16;
l = depth / 2;
half_gap = gap / (2 * cos(tilt));
offset = slot_depth * tan(tilt);

function shoulder(x, start) = radius == 0 ? [[x, height]] : [
    for (i = [0:steps]) let(a = start + 90 * i / steps)
    [x + radius * cos(a), height - radius + radius * sin(a)]
];

section = concat(
    [[-l+bevel,0], [l-bevel,0]], bevel > 0 ? [[l,bevel]] : [],
    shoulder(l-radius, 0),
    [[slot_center+half_gap, height],
     [slot_center-offset+half_gap, height-slot_depth],
     [slot_center-offset-half_gap, height-slot_depth],
     [slot_center-half_gap, height]],
    shoulder(-l+radius, 90),
    bevel > 0 ? [[-l,bevel]] : []
);
assert(height-slot_depth >= 1 && height-radius-bevel >= 0.5);
assert(max(1, abs(1-offset))+half_gap+max(radius,bevel)+1 <= l);
rotate([90, 0, 90])
    linear_extrude(height = width, center = true, convexity = 4)
        polygon(points = section);
"""

# Keep the original rear peg face fixed to the mounting plane of the
# studio's 02_Card_Cassette.scad, even when the inserted slab gets thicker.
_MOUNT_Y = 6.4  # 7 / 2 + 0.30 face clearance + 2.60 back wall
_CASSETTE_SOURCE = """
$fn = 48;
eps = 0.02;
clear_width = slab_width + 2 * side_clearance;
clear_depth = slab_thickness + 2 * face_clearance;
inside_x = clear_width / 2;
inside_y = clear_depth / 2;
outside_x = inside_x + side_wall;
front_y = -inside_y - front_wall;
back_y = inside_y + back_wall;
// 以原卡托的插销后平面为基准，加厚时保持与底座的定位关系。
offset_y = mount_y - back_y;
seat_z = seat_base_z + seat_thickness;
top_z = seat_z + slab_height - exposed_at_top;
wall_height = top_z - seat_base_z;
peg_positions = [-26, 26];
peg_widths = [12, 9];
peg_height = 6;
peg_depth = 6;

assert(slab_height > exposed_at_top + 48 && clear_width > 69,
       "Slab dimensions outside this holder's design range");
assert(side_wall >= 1.6 && front_wall >= 1.6 && back_wall >= 1.6);

// Rounded rectangle with its lower left corner at (0,0).
module rounded_rect(w, h, r) {
    translate([r, r]) offset(r = r)
        square([w - 2*r, h - 2*r]);
}

// Extrude an XZ section from y1 to y0.
module section_xz(y0, y1) {
    translate([0, y1, 0]) rotate([90, 0, 0])
        linear_extrude(height = y1 - y0, convexity = 8) children();
}

module back_profile(inset) {
    translate([-outside_x + inset, seat_base_z + inset])
        rounded_rect(2*(outside_x - inset), wall_height - 2*inset, 4.2 - inset);
}

module back_plate() {
    // Small bevels soften both rims while retaining a broad flat print face.
    edge = 0.45;
    hull() {
        section_xz(inside_y, inside_y + eps) back_profile(edge);
        section_xz(inside_y + edge, back_y - edge) back_profile(0);
        section_xz(back_y - eps, back_y) back_profile(edge);
    }
}

module seat() {
    translate([-outside_x, front_y, seat_base_z])
        linear_extrude(height = seat_thickness)
            rounded_rect(2*outside_x, back_y - front_y, 1.6);
}

// Side wall thins and recedes towards the open end for easier insertion.
module right_guide() {
    foot_z = seat_z - 0.35;
    guide_z = top_z - 15;
    outer = outside_x - 0.12;
    top_outer = outside_x - 0.25;
    hull() {
        translate([inside_x, -inside_y, foot_z])
            cube([outer-inside_x, 2*inside_y+0.65, guide_z-foot_z]);
        translate([inside_x+0.60, -inside_y+1.7, guide_z+3.0])
            cube([top_outer-inside_x-0.60, 2*inside_y-1.05, 0.35]);
        translate([inside_x+0.85, inside_y-0.4, guide_z+5.2])
            cube([top_outer-inside_x-0.85, 1.05, 0.28]);
    }
}

// Low side catches prevent the card tipping forward. Rounded ends guide removal.
module right_catch() {
    root = inside_x - 1.45;
    outer = outside_x - 0.12;
    catch_bottom = seat_z - 0.30;
    catch_h = min(47, wall_height * 0.42);
    hull() {
        section_xz(front_y+0.20, -inside_y-0.78)
            translate([root, catch_bottom])
                rounded_rect(outer-root, catch_h, 1.35);
        // At the back of the catch, attach only to the side guide. This
        // preserves the full rectangular insertion envelope up to the seat.
        section_xz(-inside_y-eps, -inside_y)
            translate([inside_x + eps, catch_bottom])
                rounded_rect(outer-inside_x-eps, catch_h-0.6, 0.80);
    }
    section_xz(-inside_y-eps, -inside_y+0.62)
        translate([inside_x + eps, catch_bottom])
            rounded_rect(outer-inside_x-eps, catch_h-0.6, 0.80);
}

module toe_lip() {
    lip_width = clear_width * 0.80;
    lip_height = 7.2;
    section_xz(front_y, -inside_y)
        translate([-lip_width/2, seat_z-1.2])
            rounded_rect(lip_width, lip_height+1.2, 2.4);
}

module locator(x, width) {
    // Back face is coplanar with the print bed. Chamfers guide the peg in.
    peg_front = back_y - peg_depth;
    hull() {
        translate([x-width/2, peg_front, seat_base_z-peg_height+0.9])
            cube([width, peg_depth, peg_height-0.9 + 0.35]);
        translate([x-width/2+0.65, peg_front+0.65, seat_base_z-peg_height])
            cube([width-1.3, peg_depth-0.65, eps]);
    }
}

color([0.105, 0.105, 0.12])
translate([0, offset_y, 0])
union() {
    back_plate();
    seat();
    right_guide();
    mirror([1,0,0]) right_guide();
    right_catch();
    mirror([1,0,0]) right_catch();
    toe_lip();
    for (i = [0,1]) locator(peg_positions[i], peg_widths[i]);
}

if (show_slab)
    translate([0, offset_y, 0])
    %section_xz(-slab_thickness/2, slab_thickness/2)
        translate([-slab_width/2, seat_z])
            rounded_rect(slab_width, slab_height, 4);
"""


def scad(kind, params):
    if kind not in ("stand", "cassette"):
        raise ValueError("装配预览不含主体的建模源文件，请分别导出零件。")
    p = normalize(kind, params)
    name, fields = _TEMPLATES[kind]
    lines = [f"// Juu Studio · {name} / mm / Z 向上"]
    group = None
    for f in fields:
        if group != f["group"]:
            group = f["group"]
            lines.append(f"\n/* [{group}] */")
        key = f["key"]
        lines.extend([f"// {f['label']} ({f['unit']})",
                      f"{key} = {p[key]:g}; // [{f['min']}:{f['step']}:{f['max']}]"])
    if kind == "cassette":
        lines.extend(["// 仅预览卡壳占位", "show_slab = false;"])
    lines.append("\n/* [Hidden] */")
    if kind == "cassette":
        lines.append(f"mount_y = {_MOUNT_Y:g};")
    return "\n".join(lines) + (_STAND_SOURCE if kind == "stand" else _CASSETTE_SOURCE)


def binary_count(data):
    if isinstance(data, bytes) and 84 <= len(data) <= model_nodes.MAX_SIZE:
        count, = struct.unpack_from("<I", data, 80)
        if 0 < count <= model_nodes.MAX_TRIANGLES and len(data) == 84 + count * 50:
            return count
    raise ValueError("请选择完整的二进制 STL 主体，单件不超过 130 万面。")


def _check_cassette(data):
    # Check the actual 32-bit export. Rendering to a lower precision can
    # collapse the small bevels even if the solid was valid before export.
    model_nodes.validate_stl(data)
    edges = set()
    invalid = "导出的卡托出现退化面或边缘未闭合，请调整尺寸后重试。"
    for row in struct.iter_unpack("<12f2x", memoryview(data)[84:]):
        a, b, c = row[3:6], row[6:9], row[9:]
        if not any(_normal(a, b, c)):
            raise ValueError(invalid)
        for edge in ((a, b), (b, c), (c, a)):
            if edge in edges:
                raise ValueError(invalid)
            edges.add(edge)
    if any((b, a) not in edges for a, b in edges):
        raise ValueError(invalid)


# Serialize only the small OpenSCAD job. A cache hit also avoids spawning
# another process when moving an assembly part or saving the last preview.
_CAD_LOCK = threading.Lock()


@lru_cache(maxsize=12)
def _compile_cassette(exe, source):
    try:
        with tempfile.TemporaryDirectory(prefix="juu-cassette-") as temp:
            root = Path(temp)
            (root / "cassette.scad").write_text(source, encoding="utf-8")
            # CGAL preserves the studio reference mesh. Newer OpenSCAD's
            # Manifold backend can collapse edges on this particular part.
            export = ["--export-format", "binstl", "-o", "cassette.stl", "cassette.scad"]
            options = dict(cwd=temp, timeout=20, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            result = subprocess.run([exe, "--backend", "CGAL", *export], **options)
            if result.returncode and b"--backend" in result.stderr:
                # Older, CGAL-only versions have no backend flag.
                result = subprocess.run([exe, *export], **options)
            output = root / "cassette.stl"
            if result.returncode or not output.is_file() or output.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("OpenSCAD 未能生成卡托，请检查尺寸和本机 OpenSCAD 安装。")
            data = output.read_bytes()
    except subprocess.TimeoutExpired as error:
        raise ValueError("OpenSCAD 生成卡托超时，请重试。") from error
    except OSError as error:
        raise ValueError("无法启动 OpenSCAD 或读取模型，请检查安装与本地目录。") from error
    binary_count(data)
    _check_cassette(data)
    return data


def _cassette(p):
    exe = _openscad()
    if not exe:
        raise ValueError("卡托与装配需要本机安装 OpenSCAD，请将 OpenSCAD.app 放入「应用程序」。")
    source = scad("cassette", {f["key"]: p[f["key"]] for f in _CASSETTE})
    if not _CAD_LOCK.acquire(timeout=20):
        raise ValueError("卡托生成任务繁忙，请稍后重试。")
    try:
        return _compile_cassette(exe, source)
    finally:
        _CAD_LOCK.release()


def _assemble(body, cassette, slab, count, p):
    # Keep normals and original facet attribute bytes. No per-face Python
    # objects survive the loop, including for the 1.23M-face studio body.
    x, y, z = p["body_x"], p["body_y"], p["body_z"]
    if not (x or y or z):
        model_nodes.validate_stl(body)
        return b"".join((binary_header(count), memoryview(body)[84:],
                         memoryview(cassette)[84:], memoryview(slab)[84:]))
    data = bytearray(body)
    data[:84] = binary_header(count)
    pack = struct.Struct("<9f").pack_into
    offset = 96
    for row in struct.iter_unpack("<12f2x", memoryview(body)[84:]):
        _, _, _, a, b, c, d, e, f, g, h, i = row
        moved = (a+x, b+y, c+z, d+x, e+y, f+z, g+x, h+y, i+z)
        if not all(map(math.isfinite, row)) or max(map(abs, row + moved)) > model_nodes.MAX_COORD:
            raise ValueError("主体坐标无效或移出模型范围。")
        pack(data, offset, *moved)
        offset += 50
    data.extend(memoryview(cassette)[84:])
    data.extend(memoryview(slab)[84:])
    return bytes(data)


def translate_body(body, offset):
    return _assemble(body, b"", b"", binary_count(body),
                     dict(zip(("body_x", "body_y", "body_z"), offset)))


def slab_preview(p):
    half = p["slab_thickness"] / 2
    center_y = _MOUNT_Y - (half + p["face_clearance"] + p["back_wall"])
    return _extrude(_slab_section(p), half, slab=True, center_y=center_y)


def generate(kind, params, body=None):
    """Return binary STL and ordered facet ranges for the preview renderer."""
    p = normalize(kind, params)
    if kind == "stand":
        model = _extrude(_stand_section(p), p["width"] / 2)
        return model, [dict(id=kind, count=binary_count(model))]
    if kind == "cassette":
        model = _cassette(p)
        return model, [dict(id=kind, count=binary_count(model))]
    n = binary_count(body)
    cassette = _cassette(p)
    parts = [dict(id="body", count=n), dict(id="cassette", count=binary_count(cassette))]
    slab = b""
    if p["show_slab"]:
        slab = slab_preview(p)
        parts.append(dict(id="slab", count=binary_count(slab)))
    total = sum(part["count"] for part in parts)
    if total > model_nodes.MAX_TRIANGLES or 84 + total * 50 > model_nodes.MAX_SIZE:
        raise ValueError("装配总量超过 130 万面或 64 MiB，请精简主体模型。")
    return _assemble(body, cassette, slab, total, p), parts
