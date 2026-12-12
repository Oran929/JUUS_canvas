"""Bounded, self-contained STL and GLB imports for the interactive canvas.

The attachment store also accepts opaque CAD files for handoff. Only files
passing the checks here may become interactive model nodes.
"""
import json
import math
import re
import struct
from pathlib import Path

from . import handoff_files

MAX_SIZE = 64 * 1024 * 1024
MAX_TRIANGLES = 1_300_000
MAX_JSON = 4 * 1024 * 1024
MAX_ITEMS = 4096
MAX_PIXELS = 32 * 1024 * 1024
MAX_PINS = 200
MAX_COORD = 1_000_000_000
UNSUPPORTED = {"KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_meshopt_compression",
               "EXT_mesh_gpu_instancing", "KHR_texture_basisu", "EXT_texture_webp", "EXT_texture_avif"}
NUMBER = rb"([+-]?[0-9.]{1,40}(?:[Ee][+-]?[0-9]{1,4})?)"
VECTOR = (rb"\s+" + NUMBER) * 3
FACET = re.compile(rb"facet\s+normal" + VECTOR + rb"\s+outer\s+loop" +
                   (rb"\s+vertex" + VECTOR) * 3 + rb"\s+endloop\s+endfacet\s+")
SOLID = re.compile(rb"solid(?:[ \t]+[^\r\n]{0,1024})?[\r\n]\s*")
END = re.compile(rb"endsolid(?:[ \t]+[^\r\n]{0,1024})?(?:[\r\n]\s*|$)")


def require(ok, message="GLB 结构或几何数据无效，请重新导出完整的 GLB 2.0 文件。"):
    if not ok:
        raise ValueError(message)


def validate_stl(data):
    invalid = "STL 网格不完整或坐标无效，请重新导出。"
    limit = "STL 最多支持 130 万个三角面。"
    if len(data) >= 84:
        count, = struct.unpack_from("<I", data, 80)
        if len(data) == 84 + count * 50:
            require(count > 0, invalid)
            require(count <= MAX_TRIANGLES, limit)
            for triangle in struct.iter_unpack("<12f2x", memoryview(data)[84:]):
                require(max(map(abs, triangle)) <= MAX_COORD and all(map(math.isfinite, triangle)), invalid)
            return
    # Walk one facet at a time so a big ASCII STL does not become a list of
    # millions of Python strings. Blender and OpenSCAD may emit multiple solids.
    start = re.match(rb"(?:\xef\xbb\xbf)?\s*", data).end()
    require(start < 4096 and b"\0" not in data, invalid)
    count = 0
    while start < len(data):
        solid = SOLID.match(data, start)
        require(solid, invalid)
        pos = solid.end()
        while (facet := FACET.match(data, pos)):
            count += 1
            require(count <= MAX_TRIANGLES, limit)
            try:
                require(all(abs(float(n)) <= MAX_COORD for n in facet.groups()), invalid)
            except ValueError as error:
                raise ValueError(invalid) from error
            pos = facet.end()
        end = END.match(data, pos)
        require(end and pos > solid.end(), invalid)
        start = end.end()
    require(count, invalid)


def items(obj, field):
    values = obj.get(field, [])
    require(isinstance(values, list) and len(values) <= MAX_ITEMS and all(isinstance(v, dict) for v in values))
    return values


def index(value, size):
    require(type(value) is int and 0 <= value < size)
    return value


def check_json(value, depth=0):
    require(depth <= 64)
    if isinstance(value, dict):
        require(not any(k.lower() in ("uri", "url") for k in value),
                "GLB 请将贴图和几何数据全部嵌入文件，不可链接外部资源。")
        require(not ({"__proto__", "constructor", "prototype"} & value.keys()))
        require(not (UNSUPPORTED & value.keys()), "请导出未压缩、未启用 GPU 实例化的 GLB 模型。")
        for child in value.values():
            check_json(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            check_json(child, depth + 1)
    elif isinstance(value, float):
        require(math.isfinite(value))


def texture_pixels(data, mime):
    if mime == "image/png":
        require(len(data) >= 33 and data[:16] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
        width, height = struct.unpack_from(">II", data, 16)
    else:
        require(mime == "image/jpeg" and data[:2] == b"\xff\xd8", "GLB 仅支持内嵌 PNG 或 JPEG 贴图。")
        pos = 2
        while pos + 9 <= len(data) and data[pos] == 255:
            marker, length = struct.unpack_from(">BH", data, pos + 1)
            require(length >= 2 and pos + 2 + length <= len(data))
            if marker in (0xC0, 0xC1, 0xC2):
                height, width = struct.unpack_from(">HH", data, pos + 5)
                break
            pos += 2 + length
        else:
            raise ValueError("GLB 内嵌的 JPEG 文件无效。")
    require(0 < width <= 8192 and 0 < height <= 8192, "模型贴图单边不应超过 8192 像素。")
    return width * height


def accessors(doc, binary):
    buffers = items(doc, "buffers")
    require(len(buffers) == 1)
    size = buffers[0].get("byteLength")
    require(type(size) is int and 0 < size <= len(binary) < size + 4)
    views = items(doc, "bufferViews")
    slices = []
    total = 0
    for view in views:
        index(view.get("buffer"), 1)
        offset = index(view.get("byteOffset", 0), size)
        length = view.get("byteLength")
        require(type(length) is int and 0 < length <= size - offset)
        total += length
        require(total <= 2 * MAX_SIZE, "模型缓冲区总量过大。")
        slices.append(binary[offset:offset + length])
    pixels = 0
    for image in items(doc, "images"):
        data = slices[index(image.get("bufferView"), len(views))]
        pixels += texture_pixels(data, image.get("mimeType"))
        require(pixels <= MAX_PIXELS, "GLB 贴图总像素过多，请降低贴图分辨率。")

    # No inferred empty accessors or sparse expansion. A tiny file with a
    # huge count must be refused before the renderer allocates typed arrays.
    result = []
    total = 0
    for entry in items(doc, "accessors"):
        require("sparse" not in entry, "请关闭 GLB 稀疏数据选项后重新导出。")
        view_id = index(entry.get("bufferView"), len(views))
        view, data = views[view_id], slices[view_id]
        offset = index(entry.get("byteOffset", 0), len(data))
        kind, component = entry.get("type"), entry.get("componentType")
        require(isinstance(kind, str) and type(component) is int)
        count = entry.get("count")
        require(type(count) is int and 0 < count <= MAX_TRIANGLES * 3)
        code = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}.get(component)
        dimension = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}.get(kind)
        require(code and dimension)
        row = struct.Struct("<" + code * dimension)
        stride = view.get("byteStride", row.size)
        require(type(stride) is int and row.size <= stride <= 252 and
                ("byteStride" not in view or stride % 4 == 0))
        require((view.get("byteOffset", 0) + offset) % struct.calcsize(code) == 0)
        require(offset + (count - 1) * stride + row.size <= len(data))
        total += count * row.size
        require(total <= 2 * MAX_SIZE, "模型属性数据量过大。")
        maximum = None
        if kind == "SCALAR" and code in "BHI":
            # Mac and Windows targets are little-endian. Use a zero-copy view
            # for the common densely packed index stream.
            if stride == row.size:
                maximum = max(data[offset:offset + count * stride].cast(code))
            else:
                maximum = max(row.unpack_from(data, offset + i * stride)[0] for i in range(count))
        if kind == "VEC3" and code == "f":
            for i in range(count):
                require(all(map(math.isfinite, row.unpack_from(data, offset + i * stride))))
        result.append((kind, count, maximum))
    return result


def check_geometry(doc, attributes):
    meshes = []
    for mesh in items(doc, "meshes"):
        faces = vertices = 0
        for part in items(mesh, "primitives"):
            attrs = part.get("attributes")
            require(isinstance(attrs, dict))
            kind, count, _ = attributes[index(attrs.get("POSITION"), len(attributes))]
            require(kind == "VEC3")
            vertices += count
            for attr in attrs.values():
                require(attributes[index(attr, len(attributes))][1] == count)
            if "indices" in part:
                _, elements, maximum = attributes[index(part["indices"], len(attributes))]
                require(maximum is not None and maximum < count)
                count = elements
            mode = part.get("mode", 4)
            require(mode in (4, 5, 6) and count >= 3 and (mode != 4 or count % 3 == 0))
            faces += count // 3 if mode == 4 else count - 2
        require(faces)
        meshes.append((faces, vertices))
    nodes = items(doc, "nodes")
    scenes = items(doc, "scenes")
    active = scenes[index(doc.get("scene", 0), len(scenes))]
    parents = {}
    for i, node in enumerate(nodes):
        children = node.get("children", [])
        require(isinstance(children, list) and len(children) <= len(nodes))
        for child in children:
            index(child, len(nodes))
            require(child not in parents)
            parents[child] = i
    for scene in scenes:
        roots = scene.get("nodes", [])
        require(isinstance(roots, list) and len(roots) <= len(nodes))
        require(all(index(root, len(nodes)) not in parents for root in roots) and len(roots) == len(set(roots)))
    active_roots = set(active.get("nodes", []))
    total, vertices, visible = 0, 0, False
    for i, node in enumerate(nodes):
        depth = 1
        while i in parents:
            i = parents[i]
            depth += 1
            require(depth <= 128, "GLB 层级过深或存在循环引用。")
        if "mesh" in node:
            face_count, vertex_count = meshes[index(node["mesh"], len(meshes))]
            total += face_count
            vertices += vertex_count
            visible |= i in active_roots
    require(visible, "GLB 默认场景缺少可显示的三角网格。")
    require(max(total, sum(m[0] for m in meshes)) <= MAX_TRIANGLES, "GLB 最多支持 130 万个三角面，含重复实例。")
    require(vertices <= MAX_TRIANGLES * 3, "GLB 最多支持 390 万个顶点，含重复实例。")


def validate_glb(data):
    require(len(data) >= 32)
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", data)
    require((magic, version, length, kind) == (b"glTF", 2, len(data), b"JSON"))
    require(0 < size <= MAX_JSON and size % 4 == 0 and 28 + size < length)
    byte_count, kind = struct.unpack_from("<I4s", data, 20 + size)
    require(kind == b"BIN\0" and byte_count % 4 == 0 and byte_count == length - 28 - size)
    try:
        doc = json.loads(data[20:20 + size].decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise ValueError("GLB 场景描述无效。") from error
    require(isinstance(doc, dict) and isinstance(doc.get("asset"), dict) and doc["asset"].get("version") == "2.0")
    check_json(doc)
    for key in ("materials", "textures", "skins", "cameras", "animations", "samplers"):
        items(doc, key)
    for key in ("extensionsUsed", "extensionsRequired"):
        values = doc.get(key, [])
        require(isinstance(values, list) and all(isinstance(v, str) for v in values))
        require(UNSUPPORTED.isdisjoint(values), "请导出未压缩、未启用 GPU 实例化的 GLB 模型。")
    check_geometry(doc, accessors(doc, memoryview(data)[28 + size:]))


def validate(name, data):
    require(handoff_files.valid_name(name), "请选择普通文件名的 STL 或 GLB 模型。")
    fmt = Path(name).suffix.lower()[1:]
    require(fmt in ("stl", "glb"), "画布模型仅支持 STL 或 GLB 文件。")
    require(0 < len(data) <= MAX_SIZE, "模型文件须非空且不超过 64 MiB。")
    (validate_glb if fmt == "glb" else validate_stl)(data)
    return fmt
