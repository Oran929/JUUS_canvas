"""Inspect printable binary STLs and create an unsliced, portable 3MF.

The source meshes stay in assembly space. Each independent build item supplies
its own rigid plate transform. No printer preset, G-code or network connection.
"""
from array import array
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import struct
import tempfile
from typing import NamedTuple
from zipfile import ZIP_DEFLATED, ZipFile

from .model_nodes import MAX_COORD, MAX_SIZE, MAX_TRIANGLES


_NAMES = {"body": "主体", "lower": "主体下部", "upper": "主体上部", "cassette": "卡托"}
_PLATE = 256
_MARGIN = 8
_GAP = 8
_NOTICE = "通用 256 × 256 mm 参考排盘，未切片。请在 Bambu Studio 核对机型、打印板、耗材、支撑与逐层预览。"
_TYPES = b'''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
<Default Extension="json" ContentType="application/json"/>
</Types>'''
_RELS = b'''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>'''
_MODEL = ('''<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="zh-CN" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
<metadata name="Application">Juu Studio Canvas</metadata>
<metadata name="Title">打印件交接</metadata>
<metadata name="Description">''' + _NOTICE + '''</metadata>
<resources>''').encode()


class _Mesh(NamedTuple):
    info: dict
    coords: array
    indices: array
    base: list
    placed: list
    warning: str


def _check_edges(indices):
    # Each index fits in 22 bits for up to 3 × 1.3M vertices. Pack two
    # indices plus a direction bit per edge. Evaluate the hash table one
    # bucket at a time to avoid keeping millions of Python objects alive.
    buckets = [array("Q") for _ in range(32)]
    triangles = iter(indices)
    for a, b, c in zip(triangles, triangles, triangles):
        for u, v in ((a, b), (b, c), (c, a)):
            if u < v:
                buckets[u & 31].append((u << 23) | (v << 1))
            else:
                buckets[v & 31].append((v << 23) | (u << 1) | 1)
    # ±1 = one directed incidence, 0 = paired, 2 = paired but same direction,
    # 3 = more than two. A third or fourth incidence must never cancel a pair.
    boundary = crowded = flipped = 0
    for bucket in buckets:
        edges = {}
        for edge in bucket:
            key, direction = edge >> 1, -1 if edge & 1 else 1
            old = edges.get(key)
            if old is None:
                edges[key] = direction
            elif old == 1 or old == -1:
                edges[key] = 0 if old == -direction else 2
            else:
                edges[key] = 3
        for status in edges.values():
            if status == 3:
                crowded += 1
            elif status == 2:
                flipped += 1
            elif status:
                boundary += 1
    return boundary, crowded, flipped


def _components(indices, vertex_count):
    """Count vertex-connected shells; a high cut can leave two loose tips."""
    # Negative entries are root sizes. Keep only one int per vertex instead
    # of retaining a full face adjacency graph for large imported sculpts.
    groups = array("i", [-1]) * vertex_count
    count = vertex_count
    faces = iter(indices)
    for a, b, c in zip(faces, faces, faces):
        while groups[a] >= 0:
            a = groups[a]
        for v in (b, c):
            while groups[v] >= 0:
                v = groups[v]
            if v != a:
                if groups[a] > groups[v]:
                    a, v = v, a
                groups[a] += groups[v]
                groups[v] = a
                count -= 1
    return count


def _inspect(key, path):
    """Weld identical STL vertices, including signed zeros, without rounding."""
    with path.open("rb") as src:
        header = src.read(84)
        if len(header) != 84:
            raise ValueError("打印件 STL 文件头不完整。")
        count, = struct.unpack_from("<I", header, 80)
        if not 0 < count <= MAX_TRIANGLES or 84 + 50 * count > MAX_SIZE:
            raise ValueError("打印件需要 1 至 130 万个三角面的二进制 STL。")
        digest = hashlib.sha256(header)
        lookup = {}
        indices = array("I")
        volume6 = 0.0
        anchor = None
        degenerate = 0
        remaining = count
        while remaining:
            batch = min(8192, remaining)
            data = src.read(batch * 50)
            if len(data) != batch * 50:
                raise ValueError("打印件 STL 三角面数据不完整。")
            digest.update(data)
            remaining -= batch
            for face in struct.iter_unpack("<12f2x", data):
                if not all(map(math.isfinite, face)) or max(map(abs, face)) > MAX_COORD:
                    raise ValueError("打印件 STL 含无效或超限的坐标。")
                a, b, c = face[3:6], face[6:9], face[9:12]
                indices.append(lookup.setdefault(a, len(lookup)))
                indices.append(lookup.setdefault(b, len(lookup)))
                indices.append(lookup.setdefault(c, len(lookup)))
                # Translate to a local reference to limit cancellation.
                if anchor is None:
                    anchor = a
                ux, uy, uz = b[0]-a[0], b[1]-a[1], b[2]-a[2]
                vx, vy, vz = c[0]-a[0], c[1]-a[1], c[2]-a[2]
                nx, ny, nz = uy*vz-uz*vy, uz*vx-ux*vz, ux*vy-uy*vx
                if nx == ny == nz == 0:
                    degenerate += 1
                volume6 += nx*(a[0]-anchor[0]) + ny*(a[1]-anchor[1]) + nz*(a[2]-anchor[2])
        if src.read(1):
            raise ValueError("打印件 STL 文件长度与三角面数不一致。")
    # Keep only packed arrays while building the edge incidence table.
    coords = array("f", itertools.chain.from_iterable(lookup))
    del lookup
    boundary, crowded, flipped = _check_edges(indices)
    components = _components(indices, len(coords)//3)
    low = [min(coords[d::3]) for d in range(3)]
    high = [max(coords[d::3]) for d in range(3)]
    size = [b-a for a, b in zip(low, high)]
    closed = not (boundary or crowded or flipped or degenerate) and abs(volume6) > 0
    # Back wall faces +Y in assembly coordinates. X -90° maps +Y to -Z.
    flat = key == "cassette"
    base = [low[0], low[2], -high[1]] if flat else low
    placed = [size[0], size[2], size[1]] if flat else size
    info = dict(key=key, name=_NAMES[key], source=path.name, sha256=digest.hexdigest(),
                triangles=count, vertices=len(coords)//3, dimensions=[round(n, 5) for n in size],
                closed=closed, connectedComponents=components,
                boundaryEdges=boundary, nonManifoldEdges=crowded,
                windingErrors=flipped, degenerateFaces=degenerate,
                signedVolumeMm3=round(volume6/6, 6) if closed else None,
                plateDimensions=[round(n, 5) for n in placed],
                orientation="背板朝下，绕 X 轴 −90°" if flat else "保持装配朝向，Z 轴向上")
    issues = []
    for n, label in ((boundary, "条开口边"), (crowded, "条多面共用边"),
                     (flipped, "条面朝向冲突边"), (degenerate, "个退化面")):
        if n:
            issues.append(f"{n} {label}")
    if not issues and volume6 <= 0:
        issues.append("整体朝向反转或体积为零")
    if components > 1:
        issues.append(f"{components} 组独立网格（请核对是否有悬空或需要单独排盘的部分）")
    warning = f"{info['name']}存在{'、'.join(issues)}，请在 Blender 复核。" if issues else ""
    return _Mesh(info, coords, indices, base, placed, warning)


def _arrange(meshes):
    """Try all row layouts (at most three pieces), without scaling the parts."""
    choices = []
    for order in itertools.permutations(range(len(meshes))):
        for breaks in range(1 << (len(order)-1)):
            shifts = {}
            x = y = row_height = width = 0
            for i, index in enumerate(order):
                if i and breaks & (1 << (i-1)):
                    x, y, row_height = 0, y + row_height + _GAP, 0
                w, h, _ = meshes[index].placed
                shifts[index] = x, y
                width, row_height = max(width, x+w), max(row_height, h)
                x += w + _GAP
            height = y + row_height
            choices.append((max(width, height), width, height, shifts))
    extent, width, height, shifts = min(choices, key=lambda p: p[0])
    for i, mesh in enumerate(meshes):
        part, base = mesh.info, mesh.base
        x, y = shifts[i]
        rot = ([1, 0, 0, 0, 0, -1, 0, 1, 0] if part["key"] == "cassette" else
               [1, 0, 0, 0, 1, 0, 0, 0, 1])
        part["transform"] = rot + [x + (_PLATE-width)/2 - base[0],
                                   y + (_PLATE-height)/2 - base[1], -base[2]]
    return extent + 2*_MARGIN <= _PLATE


def _write_geometry(stream, meshes):
    stream.write(_MODEL)
    for i, mesh in enumerate(meshes, start=1):
        part, coords, indices = mesh.info, mesh.coords, mesh.indices
        stream.write(f'<object id="{i}" type="model" name="{part["name"]}"><mesh><vertices>\n'.encode())
        # Nine significant decimal digits round-trip all binary32 coordinates.
        # Batch XML to keep peak memory independent of uncompressed XML size.
        for values, template, end in (
            (coords, b'<vertex x="%.9g" y="%.9g" z="%.9g"/>\n', b'</vertices><triangles>\n'),
            (indices, b'<triangle v1="%d" v2="%d" v3="%d"/>\n', b'</triangles></mesh></object>\n'),
        ):
            for start in range(0, len(values), 3*4096):
                seq = iter(values[start:start+3*4096])
                stream.write(b''.join(template % xyz for xyz in zip(seq, seq, seq)))
            stream.write(end)
    stream.write(b'</resources><build>\n')
    for i, mesh in enumerate(meshes, start=1):
        transform = " ".join(map(str, mesh.info["transform"]))
        stream.write(f'<item objectid="{i}" transform="{transform}"/>\n'.encode())
    stream.write(b'</build></model>')


def build(parts, output, *, analysis=None):
    """Write a geometry-only 3MF and return a JSON-compatible preflight report."""
    keys = set(parts) - {"cassette"}
    if keys not in ({"body"}, {"lower", "upper"}):
        raise ValueError("只接收独立主体或完整的上下分割件，可另附卡托。")
    output = Path(output)
    if output.suffix.lower() != ".3mf" or any(Path(p).resolve() == output.resolve() for p in parts.values()):
        raise ValueError("请为打印交接另存一个 3MF 文件。")
    meshes = [_inspect(key, Path(parts[key])) for key in _NAMES if key in parts]
    fits = _arrange(meshes)
    # Blender checks the scene before STL triangulation. Keep its results
    # alongside (never in place of) measurements on the actual print files.
    analysis = analysis or {}
    scene = {row["id"]: row for row in analysis.get("parts", [])}
    for mesh in meshes:
        part = mesh.info
        row = scene.get(part["key"])
        if row:
            part.update(id=row["id"], samples=row.get("samples", 0),
                        thinSamples=row.get("thinSamples", 0),
                        openEdges=row.get("openEdges"), sceneTriangles=row.get("triangles"),
                        sceneNonManifoldEdges=row.get("nonManifoldEdges"))
    warnings = list(analysis.get("warnings", []))
    warnings.extend(mesh.warning for mesh in meshes if mesh.warning)
    if not fits:
        warnings.append("超出参考盘可用范围，请按实际打印板重新排盘或分盘。零件保留原尺寸。")
    report = dict(parts=[m.info for m in meshes], warnings=list(dict.fromkeys(warnings)),
                  contacts=analysis.get("contacts", []), sliced=False, notice=_NOTICE,
                  plate=dict(sizeMm=[_PLATE, _PLATE], marginMm=_MARGIN, gapMm=_GAP,
                             fits=fits, material=None, support=None, process=None))
    # Keep the old export intact if conversion is interrupted.
    with tempfile.TemporaryDirectory(dir=output.parent) as workspace:
        staged = Path(workspace) / "handoff.3mf"
        with ZipFile(staged, "w", compression=ZIP_DEFLATED, compresslevel=1) as archive:
            archive.writestr("[Content_Types].xml", _TYPES)
            archive.writestr("_rels/.rels", _RELS)
            with archive.open("3D/3dmodel.model", "w") as stream:
                _write_geometry(stream, meshes)
            archive.writestr("Metadata/juu-handoff.json", json.dumps(report, ensure_ascii=False).encode())
        os.replace(staged, output)
    return report
