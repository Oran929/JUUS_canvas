#!/usr/bin/env python3
"""Local project canvas and task-specific image inboxes (Python standard library)."""
import argparse
import copy
import errno
import filecmp
import hashlib
import json
import mimetypes
import os
import re
import shutil
import socket
from socketserver import TCPServer
import struct
import subprocess
import sys
import tempfile
import threading
import uuid
import webbrowser
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit
from urllib.request import ProxyHandler, build_opener

import agy_provider
import codex_provider
import variant_plan
from features import handoff_files, handoff_revision, model_designs, model_nodes, parametric, studio_skills, workshop
from features.sketch import render_sketch

if os.name == "nt":
    import msvcrt
else:
    import fcntl

APP_DIR = Path(__file__).resolve().parent
ORIGINALS = {"A": "fox_test_001.png", "B": "fox_test_002.png"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
STATIC_TYPES = {".html", ".css", ".js", ".mjs", ".svg", ".ico", ".woff", ".woff2", ".png", ".webp", ".jpg", ".jpeg"}
IMAGE_LIMIT = 48 * 1024 * 1024
GENERATION_PROMPT_LIMIT = 1024 * 1024  # Bytes, including multi-byte UTF-8.
REFERENCE_PROMPT_LIMIT = 32000
SKETCH_FORM_LIMIT = 2 * 1024 * 1024
HANDOFF_VIEWS = ("front", "top", "left", "right", "back")
PROVIDERS = {"Codex": codex_provider, "Antigravity": agy_provider}
PROVIDER_HINTS = {
    "Codex": "请确认已安装 Codex CLI，并在终端用 codex login 登录 ChatGPT 账号。",
    "Antigravity": "请确认已安装 Antigravity CLI，并已用个人 Google 账号登录。",
}


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def provider_status(name):
    adapter = PROVIDERS[name]
    if hasattr(adapter, "status"):
        return adapter.status()
    ready = adapter.available()
    return {"available": ready, "reason": "" if ready else PROVIDER_HINTS[name]}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def atomic_write(path, data):
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            temp_path = Path(tmp.name)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def image_extension(data):
    """Accept complete image containers so a polling reader skips in-progress writes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
        pos, has_pixels = 8, False
        while pos + 12 <= len(data):
            size = int.from_bytes(data[pos:pos + 4], "big")
            end = pos + 8 + size
            if end + 4 > len(data):
                break
            kind = data[pos + 4:pos + 8]
            checksum = int.from_bytes(data[end:end + 4], "big")
            if zlib.crc32(memoryview(data)[pos + 4:end]) != checksum:
                break
            if pos == 8 and (size != 13 or not all(struct.unpack(">II", data[16:24]))):
                break
            if kind == b"IDAT" and size:
                has_pixels = True
            if kind == b"IEND":
                return ".png" if has_pixels and size == 0 and end + 4 == len(data) else None
            pos = end + 4
    elif data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        pos, has_frame = 2, False
        while pos + 4 <= len(data) and data[pos] == 255:
            while pos < len(data) and data[pos] == 255:
                pos += 1
            if pos + 3 > len(data):
                break
            marker = data[pos]
            size = int.from_bytes(data[pos + 1:pos + 3], "big")
            if size < 2 or pos + 1 + size > len(data):
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                has_frame = size >= 8 and all(struct.unpack(">HH", data[pos + 4:pos + 8]))
            if marker == 0xDA:
                return ".jpg" if has_frame and pos + 1 + size < len(data) - 2 else None
            pos += 1 + size
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 24:
        if int.from_bytes(data[4:8], "little") + 8 != len(data):
            return None
        pos, has_pixels = 12, False
        while pos + 8 <= len(data):
            kind = data[pos:pos + 4]
            size = int.from_bytes(data[pos + 4:pos + 8], "little")
            if kind in (b"VP8 ", b"VP8L", b"ANMF") and size:
                has_pixels = True
            pos += 8 + size + size % 2
        if has_pixels and pos == len(data):
            return ".webp"
    return None


def clean_text(value, limit, name):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise RequestError(400, f"请填写{name}（最多 {limit} 字）。")
    return value.strip()


def checked_position(raw, axes="xy", limit=2**53 - 1):
    coords = {key: raw.get(key) for key in axes} if isinstance(raw, dict) else {}
    if not coords or any(type(v) not in (int, float) or not abs(v) <= limit for v in coords.values()):
        raise RequestError(400, "坐标无效。")
    return coords


def handoff_mark_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", value):
        raise RequestError(400, "交接标注编号无效。")
    return value


def handoff_point(point):
    if not isinstance(point, dict):
        raise RequestError(400, "交接标注缺少图片位置。")
    coords = {k: point.get(k) for k in ("x", "y")}
    if any(type(n) not in (int, float) or not 0 <= n <= 1 for n in coords.values()):
        raise RequestError(400, "交接标注须位于图片内。")
    return coords


def checked_handoff_mark(raw):
    if not isinstance(raw, dict):
        raise RequestError(400, "请提供一条交接标注。")
    key = handoff_mark_id(raw.get("id"))
    kind, status, view = (raw.get(k) for k in ("kind", "status", "view"))
    if kind not in ("dimension", "question") or status not in ("pending", "confirmed"):
        raise RequestError(400, "请选择有效的标注类型和确认状态。")
    if view not in (*HANDOFF_VIEWS, "reference", "bottom", "section"):
        raise RequestError(400, "请选择有效的视图。")
    mark = dict(id=key, kind=kind, status=status, view=view,
                title=clean_text(raw.get("title"), 240, "标注名称"), **handoff_point(raw))
    if raw.get("end") is not None:
        if kind != "dimension":
            raise RequestError(400, "只有尺寸标注可设置测量终点。")
        mark["end"] = handoff_point(raw["end"])
    if raw.get("axis") is not None:
        if kind != "dimension" or raw["axis"] not in ("width", "depth", "height"):
            raise RequestError(400, "总尺寸可标为宽、深或高。")
        mark["axis"] = raw["axis"]
    if "sourceNodeId" in raw:
        mark["sourceNodeId"] = clean_text(raw["sourceNodeId"], 120, "来源图片编号")
    value = raw.get("value")
    if value is not None:
        if (kind != "dimension" or raw.get("unit", "mm") != "mm"
                or type(value) not in (int, float) or not 0 <= value <= sys.float_info.max):
            raise RequestError(400, "尺寸值须为有效的非负毫米数。")
        if "axis" in mark and value == 0:
            raise RequestError(400, "总宽、总深和总高须大于零。")
        mark["value"] = value
    elif kind == "dimension" and status == "confirmed":
        raise RequestError(400, "请填写已确认的尺寸值（毫米）。")
    note = raw.get("note", "")
    if not isinstance(note, str) or len(note) > 2000:
        raise RequestError(400, "标注说明须为 2000 字以内的文本。")
    if note.strip():
        mark["note"] = note.strip()
    return mark


def reference_regions(record):
    if "references" in record:
        return record["references"]
    # Projects and pending requests created before multi-region selection.
    ref = record.get("reference")
    placement = record.get("placement")
    if ref is None:
        if placement is not None:
            raise RequestError(400, "请先选择底稿和要拼贴的参考区域。")
        return []
    if placement is not None and isinstance(ref, dict):
        return [dict(ref, placement=placement)]
    return [ref]


def reference_fields(regions):
    # Retain the single-region representation for existing clients.
    ref = regions[0] if len(regions) == 1 else {}
    return {"references": regions, "reference": {k: v for k, v in ref.items() if k != "placement"} or None,
            "placement": ref.get("placement")}


def checked_sketch(value, base_id):
    if value is None:
        return None
    if not base_id or not isinstance(value, dict) or value.get("nodeId") != base_id:
        raise RequestError(400, "手绘标注须与本轮底稿一致。")
    strokes = value.get("strokes")
    if not isinstance(strokes, list) or len(strokes) > 256:
        raise RequestError(400, "每轮可提交最多 256 笔手绘。")
    checked = []
    total = 0
    for stroke in strokes:
        points = stroke.get("points") if isinstance(stroke, dict) else None
        if not isinstance(points, list) or not points:
            raise RequestError(400, "手绘笔迹缺少坐标。")
        total += len(points)
        if total > 16000:
            raise RequestError(400, "每轮手绘最多包含 16000 个采样点。")
        for point in points:
            if (not isinstance(point, list) or len(point) != 2
                    or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in point)):
                raise RequestError(400, "手绘坐标须位于底稿内。")
        checked.append({"points": points})
    return {"nodeId": base_id, "strokes": checked} if checked else None


def prepare_sketch(source, sketch, directory):
    annotated = render_sketch(source, sketch, directory)
    description = (f"手绘标注图 {annotated.name}，在同一底稿上叠加了主理人的 {len(sketch['strokes'])} 笔标记。"
                   "编辑时以标注图为生图工具的底稿，结合指定的参考裁片。原始底稿可用于核对原有外观。"
                   "按本轮要求理解线条的位置、方向和轮廓。"
                   "洋红线和白边是画布的标注颜色。只有主理人明确指定时才将此颜色或描边做成产品细节。")
    return annotated, description


def crop_rectangle(region, width, height):
    left = min(width - 1, round(region["x"] * width))
    top = min(height - 1, round(region["y"] * height))
    crop_w = max(1, min(width - left, round((region["x"] + region["w"]) * width) - left))
    crop_h = max(1, min(height - top, round((region["y"] + region["h"]) * height) - top))
    return left, top, crop_w, crop_h


def crop_reference(source, region, destination):
    """Materialize the exact reference rectangle selected on the original image."""
    if os.name == "nt":
        from PIL import Image, ImageOps
        with Image.open(source) as original:
            image = ImageOps.exif_transpose(original)
            left, top, width, height = crop_rectangle(region, *image.size)
            crop = image.crop((left, top, left + width, top + height))
            if crop.mode not in ("1", "L", "LA", "P", "RGB", "RGBA", "I;16"):
                crop = crop.convert("RGB")
            crop.save(destination, "PNG")
        return
    sips = "/usr/bin/sips"
    metadata = subprocess.run([sips, "-g", "pixelWidth", "-g", "pixelHeight", str(source)],
                              capture_output=True, text=True, timeout=30, check=True).stdout
    dimensions = dict(re.findall(r"pixel(Width|Height):\s*(\d+)", metadata))
    left, top, crop_w, crop_h = crop_rectangle(region, int(dimensions["Width"]), int(dimensions["Height"]))
    subprocess.run([sips, "--cropToHeightWidth", str(crop_h), str(crop_w), "--cropOffset",
                    str(top), str(left), "-s", "format", "png", str(source), "--out", str(destination)],
                   capture_output=True, timeout=30, check=True)


def read_delivery_text(path, limit):
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            return None
        value = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return value if value.strip() else None


def generation_prompt_fields(folder, manual=False):
    """Keep the delivered tool input distinct from the canvas chat and variant brief."""
    prompt = read_delivery_text(folder / "result.prompt.txt", GENERATION_PROMPT_LIMIT)
    if prompt is None:
        return {"generationPromptSource": "unavailable"}
    fields = {"generationPrompt": prompt}
    if manual:
        fields["generationPromptSource"] = "task-delivery"
    else:
        source = (read_delivery_text(folder / "result.prompt.source", 64) or "").strip()
        if source in ("tool-call", "agent-reported"):
            fields["generationPromptSource"] = source
    return fields


def inbox_matches_result(folder, frozen):
    """Direct uploads lack an inbox file; replaced inbox images cannot attest a late prompt."""
    try:
        for suffix in IMAGE_TYPES:
            path = folder / ("result" + suffix)
            if path.is_symlink():
                return False
            if path.exists() and (not path.is_file() or not filecmp.cmp(path, frozen, shallow=False)):
                return False
    except OSError:
        return False
    return True


def read_turn_image(workspace, input_hashes):
    for suffix in IMAGE_TYPES:
        image = workspace / ("result" + suffix)
        if image.is_symlink() or not image.is_file():
            continue
        if image.stat().st_size <= IMAGE_LIMIT:
            with image.open("rb") as file:
                data = file.read(IMAGE_LIMIT + 1)
            ext = image_extension(data) if len(data) <= IMAGE_LIMIT else None
            if ext and hashlib.sha256(data).digest() not in input_hashes:
                return data, ext, generation_prompt_fields(workspace)
        raise ValueError("返回的文件不是有效的新图片，请重新出图。")
    return None


def failure_message(exc):
    return str(exc)[:600] if isinstance(exc, (ValueError, RuntimeError)) else "处理失败，请检查本地服务或重试。"


def acquire_canvas_lock(directory):
    lock_file = (directory / ".lock").open("a")
    try:
        if os.name == "nt":
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        lock_file.close()
        if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            raise
        raise RuntimeError("该画布已在另一个服务中打开。") from None
    return lock_file


class Canvas:
    def __init__(self, data_dir, originals_dir=None, project_id="default", initial_name="小狐狸摆件", use_lock=True):
        self.project_id = project_id
        self.directory = data_dir.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock_file = acquire_canvas_lock(self.directory) if use_lock else None
        self.removed = False
        self.originals = {}
        if originals_dir is not None:
            self.originals = {key: originals_dir / filename for key, filename in ORIGINALS.items()}
            for path in self.originals.values():
                if not path.is_file():
                    raise RuntimeError(f"找不到原图：{path}")
        self.lock = threading.RLock()
        self.live_replies = {}
        self.model_jobs = 0
        self.proposing_agents = set()
        self.tasks_dir = self.directory / "tasks"
        self.images_dir = self.directory / "images"
        self.tasks_dir.mkdir(exist_ok=True)
        self.images_dir.mkdir(exist_ok=True)
        self.state_file = self.directory / "project.json"
        if self.state_file.exists():
            self.state = json.loads(self.state_file.read_text(encoding="utf-8"))
        else:
            self.state = {"project": initial_name, "nodes": [], "tasks": [], "finalId": None}
            for key in self.originals:
                self.state["nodes"].append({"id": key, "label": key, "source": "原稿",
                    "url": f"/images/{self.project_id}/{key}", "parentId": None, "reference": None})
            self.save(self.state)
        # A submitted turn is never silently billed a second time after a restart.
        interrupted = [t for t in self.state.get("turns", []) if t["status"] == "running"]
        if interrupted:
            for turn in interrupted:
                turn.pop("activeAgent", None)
                turn.update(status="error", error="画布服务已重启，本轮对话中断。可重新发送。")
                for variant in turn.get("variants", []):
                    if variant["status"] in ("queued", "running"):
                        variant.update(status="error", error="画布服务已重启，此方向未完成。")
            self.save(self.state)

    @contextmanager
    def access(self):
        with self.lock:
            if self.removed:
                raise RequestError(404, "该项目已从画布删除。")
            yield

    def rename(self, name):
        clean = clean_text(name, 60, "项目名称")
        with self.access():
            self.save(dict(self.state, project=clean))
            return clean

    def set_node_position(self, form):
        if form.get("projectId") != self.project_id:
            raise RequestError(400, "请指定图卡所在的项目。")
        position = checked_position(form.get("position"))
        with self.access():
            node = self.node(form.get("nodeId"))
            if node.get("boardPosition") != position:
                nodes = [dict(n, boardPosition=position) if n is node else n for n in self.state["nodes"]]
                self.save(dict(self.state, nodes=nodes))
            return {"projectId": self.project_id, "nodeId": node["id"], "position": position}

    def delete_node(self, form):
        if form.get("projectId") != self.project_id:
            raise RequestError(400, "请指定图卡所在的项目。")
        key = form.get("nodeId")
        if not isinstance(key, str) or not key:
            raise RequestError(400, "请指定要删除的图卡。")
        with self.access():
            deleted = self.state.get("deletedNodes", {})
            node = self.recorded_node(key)
            parent_id = node.get("parentId")
            if key not in deleted:
                # Each removed card remembers its nearest visible ancestor, so later
                # results from an already submitted turn join the same branch.
                def reconnect(item):
                    return dict(item, parentId=parent_id) if item.get("parentId") == key else item

                nodes = [reconnect(n) for n in self.state["nodes"] if n["id"] != key]
                deleted = {k: reconnect(n) for k, n in deleted.items()}
                deleted[key] = node
                final_id = self.state.get("finalId")
                models = [dict(m, sourceNodeId=None) if m.get("sourceNodeId") == key else m
                          for m in self.state.get("models", [])]
                self.save(dict(self.state, nodes=nodes, deletedNodes=deleted, models=models,
                               finalId=None if final_id == key else final_id))
            return {"projectId": self.project_id, "nodeId": key, "parentId": parent_id}

    def add_model(self, name, data, source_node_id=None, position=None):
        # Parse bytes outside the project lock. A large mesh should not hold
        # up saving a finished AI turn, and a deleted source must not be bound.
        if position is not None:
            position = checked_position(position)
        try:
            fmt = model_nodes.validate(name, data)
        except ValueError as error:
            raise RequestError(422, str(error)) from error
        return self._store_model(name, fmt, data, source_node_id, position)

    def _store_model(self, name, fmt, data, source_node_id, position, *, artifacts=None, **metadata):
        with self.access():
            if source_node_id is not None:
                self.node(source_node_id)
            parent_id = metadata.get("parentModelId")
            model_id = "m-" + uuid.uuid4().hex
            if artifacts is not None:
                if parent_id is not None:
                    self._lookup_model(parent_id)
                metadata["workshop"].update(workshop.store_files(
                    artifacts, self.directory, self.project_id, model_id))
            elif parent_id is not None:
                self._model_parent(parent_id)
            try:
                info = handoff_files.store_model(self.directory, name, data)
            except ValueError as error:
                raise RequestError(400, str(error)) from error
            model = dict(id=model_id, name=name, format=fmt, fileId=info["id"],
                         url=f"/api/handoff/models/{self.project_id}/{info['id']}", size=info["size"],
                         sourceNodeId=source_node_id, boardPosition=position, pins=[], createdAt=now(), **metadata)
            self.save(dict(self.state, models=[*self.state.get("models", []), model]))
            return model

    def _lookup_model(self, key):
        for model in self.state.get("models", ()):
            if model["id"] == key:
                return model
        raise RequestError(404, "找不到当前项目的模型版本。")

    def blender(self, action, form):
        if form.get("projectId") != self.project_id:
            raise RequestError(400, "请指定建模项目。")
        with self.access():
            if action == "create":
                name = clean_text(form.get("name"), 60, "名称")
                if not name.lower().endswith(".stl"):
                    name += ".stl"
                if not handoff_files.valid_name(name) or re.search(r"[\ud800-\udfff]", name):
                    raise RequestError(400, "请使用普通文件名保存模型。")
                source, parent = form.get("sourceNodeId"), form.get("parentModelId")
                if parent is not None:
                    self._lookup_model(parent)
                image = None
                if source is not None:
                    self.node(source)
                    image = self.image_path(source)
                design = workshop.recipe(form.get("recipe"), self.state, self.directory)
            else:
                model = self._lookup_model(form.get("modelId"))
                if "workshop" not in model:
                    raise RequestError(400, "请选择一个 Blender 工坊版本。")
                if action == "sample":
                    entry = workshop.checked_sample(form, now())
                    if form.get("fileId") is not None:
                        info = handoff_files.model_info(self.directory, form["fileId"])
                        if Path(info["name"]).suffix.lower() != ".3mf":
                            raise RequestError(422, "打样记录只接受 3MF 工程附件。")
                        name = form.get("fileName", info["name"])
                        if (not handoff_files.valid_name(name) or Path(name).suffix.lower() != ".3mf"
                                or re.search(r"[\ud800-\udfff]", name)):
                            raise RequestError(422, "请使用普通的 3MF 工程文件名。")
                        entry.update(fileId=info["id"], fileName=name,
                                     fileUrl=f"/api/handoff/models/{self.project_id}/{info['id']}")
                    current = model["workshop"]
                    if len(current["samples"]) >= 200:
                        raise RequestError(400, "此版本已记录 200 次试样，请新建版本。")
                    updated = dict(model, workshop=dict(current, samples=[*current["samples"], entry]))
                    self.save(dict(self.state, models=[
                        updated if m is model else m for m in self.state["models"]]))
                    return updated
                if action != "open":
                    raise RequestError(404, "未知的工坊操作。")
            self.model_jobs += 1
        try:
            if action == "open":
                return workshop.open_copy(model, self.directory, form.get("file"))

            def publish(mesh, ranges, report, paths):
                # Revalidate the project, reference and parent under the lock
                # after the worker exits. Failed jobs never publish a card.
                return self._store_model(name, "stl", mesh, source, None, artifacts=paths,
                                         parts=ranges, workshop=report, parentModelId=parent)

            return workshop.build(design, self.directory, image, publish)
        finally:
            with self.lock:
                self.model_jobs -= 1

    def _model_parent(self, key):
        for model in self.state.get("models", []):
            if model["id"] == key and "design" in model:
                return model
        raise RequestError(404, "找不到作为分支起点的参数化模型。")

    def model_design(self, action, form):
        if form.get("projectId") != self.project_id:
            raise RequestError(400, "请指定建模项目。")
        with self.access():
            presets = self.state.get("modelPresets", [])
            if action == "delete-preset":
                key = form.get("presetId")
                remaining = [p for p in presets if p["id"] != key]
                if len(remaining) == len(presets):
                    raise RequestError(404, "找不到这个模型预设。")
                self.save(dict(self.state, modelPresets=remaining))
                return {"presetId": key}

            design = model_designs.checked_design(form.get("design"), self.state, self.directory)
            if action == "scad":
                return {"scad": parametric.scad(design["kind"], design["params"])}
            if action in ("preset", "create"):
                name = clean_text(form.get("name"), 60, "名称")
                if re.search(r"[\ud800-\udfff\x00-\x1f\x7f]", name):
                    raise RequestError(400, "名称含有无效字符。")
            if action == "preset":
                if any(p["name"] == name for p in presets):
                    raise RequestError(409, "项目内已有同名预设，请换个名称。")
                preset = dict(id="preset-" + uuid.uuid4().hex, name=name, design=design, createdAt=now())
                self.save(dict(self.state, modelPresets=[*presets, preset]))
                return preset

            source = form.get("sourceNodeId")
            if action == "create":
                if not name.lower().endswith(".stl"):
                    name += ".stl"
                if not handoff_files.valid_name(name):
                    raise RequestError(400, "请使用普通文件名保存模型。")
                parent_id = form.get("parentModelId")
                if parent_id is not None:
                    parent = self._model_parent(parent_id)
                    source = form.get("sourceNodeId", parent.get("sourceNodeId"))
                if source is not None:
                    self.node(source)
            self.model_jobs += 1
        # A slow OpenSCAD or model provider may outlive the current selection.
        # Keep the project responsive and re-check all links on commit.
        try:
            if action == "propose":
                return self._propose_parameters(design, form, source)
            data, parts = model_designs.generate(design, self.directory)
            if action == "preview":
                return data, parts
            return self._store_model(name, "stl", data, source, None,
                                     design=design, parts=parts, parentModelId=parent_id)
        finally:
            with self.lock:
                self.model_jobs -= 1

    def _propose_parameters(self, design, form, source):
        agent = form.get("agent")
        if not isinstance(agent, str) or agent not in PROVIDERS:
            raise RequestError(400, "请选择 Codex 或 Antigravity。")
        instruction = clean_text(form.get("instruction"), 4000, "调整需求")
        if re.search(r"[\ud800-\udfff\x00]", instruction):
            raise RequestError(400, "调整需求包含无效字符。")
        with self.access():
            if source is not None:
                self.node(source)
                original = self.image_path(source)
                if (original.is_symlink() or not original.is_file() or
                        original.resolve() != original or original.stat().st_size > IMAGE_LIMIT):
                    raise RequestError(400, "无法附加这张设计图，请重新导入。")
            if self.agent_busy(agent):
                raise RequestError(409, agent + " 正在处理其他请求。")
            availability = provider_status(agent)
            if not availability["available"]:
                raise RequestError(503, availability["reason"])
            self.proposing_agents.add(agent)
        try:
            with tempfile.TemporaryDirectory(prefix="juu-model-proposal-") as tmp:
                folder = Path(tmp).resolve()
                images = []
                if source is not None:
                    image = folder / ("reference" + original.suffix.lower())
                    shutil.copyfile(original, image)
                    images.append(image)
                prompt = model_designs.proposal_prompt(design, instruction)
                # Antigravity's planner cannot read attachments. Its text-only
                # discussion mode can read just this request's reference image.
                reply = PROVIDERS[agent].run(workspace=folder, prompt=prompt, images=images,
                                             on_text=lambda _: None, text_only=True, want_image=False,
                                             planning=not images or agent == "Codex")
        except Exception as error:
            raise RequestError(502, failure_message(error)) from error
        finally:
            with self.lock:
                self.proposing_agents.remove(agent)
        return model_designs.parse_proposal(design, reply)

    @staticmethod
    def update_pins(pins, form):
        creating = "pin" in form
        if creating == ("deletePinId" in form) or (creating and not isinstance(form["pin"], dict)):
            raise RequestError(400, "每次只能添加或删除一条模型标注。")
        key = form["pin"].get("id") if creating else form["deletePinId"]
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", key):
            raise RequestError(400, "模型标注编号无效。")
        if not creating:
            return [pin for pin in pins if pin["id"] != key]
        point = checked_position(form["pin"].get("point"), "xyz", model_nodes.MAX_COORD)
        direction = None
        if "direction" in form["pin"]:
            direction = checked_position(form["pin"]["direction"], "xyz", 1.001)
            if abs(sum(v * v for v in direction.values()) - 1) > .001:
                raise RequestError(400, "标注的观察方向无效。")
        text = clean_text(form["pin"].get("text"), 500, "改动说明")
        if re.search(r"[\ud800-\udfff]", text):
            raise RequestError(400, "改动说明包含无效字符。")
        for pin in pins:
            if pin["id"] == key:
                if pin["point"] == point and pin["text"] == text and pin.get("direction") == direction:
                    return pins
                raise RequestError(409, "此模型标注编号已使用，请重新加载模型。")
        if len(pins) >= model_nodes.MAX_PINS:
            raise RequestError(400, f"每个模型最多添加 {model_nodes.MAX_PINS} 条改动标注。")
        saved = dict(id=key, point=point, text=text, createdAt=now())
        if direction is not None:
            saved["direction"] = direction
        return [*pins, saved]

    def update_model(self, action, form):
        if form.get("projectId") != self.project_id:
            raise RequestError(400, "请指定模型所在的项目。")
        with self.access():
            models = self.state.get("models", [])
            model = next((m for m in models if m["id"] == form.get("modelId")), None)
            if model is None:
                raise RequestError(404, "找不到这个模型节点。")
            if action == "delete":
                # The same immutable original may be referenced by a handoff
                # revision, a sample or another independent model card.
                self.save(dict(self.state, models=[m for m in models if m is not model]))
                return {"projectId": self.project_id, "modelId": model["id"]}
            if action == "position":
                updated = dict(model, boardPosition=checked_position(form.get("position")))
            elif action == "source" and "sourceNodeId" in form:
                source = form["sourceNodeId"]
                if source is not None:
                    self.node(source)
                updated = dict(model, sourceNodeId=source)
            elif action == "pin":
                updated = dict(model, pins=self.update_pins(model["pins"], form))
            else:
                raise RequestError(400, "模型修改内容不完整。")
            if updated != model:
                self.save(dict(self.state, models=[updated if m is model else m for m in models]))
            return updated

    def set_reference_prompt(self, form):
        value = form.get("referencePrompt")
        if not isinstance(value, str) or len(value) > REFERENCE_PROMPT_LIMIT:
            raise RequestError(400, f"形象参考提示词须为不超过 {REFERENCE_PROMPT_LIMIT} 字的文本。")
        with self.access():
            current = self.state.get("referencePrompt", "")
            if value != current:
                if "previousReferencePrompt" in form and current != form["previousReferencePrompt"]:
                    raise RequestError(409, "形象参考提示词已在其他窗口修改，请重新查看后再保存。")
                self.save(dict(self.state, referencePrompt=value))
            return {"projectId": self.project_id, "referencePrompt": value}

    def handoff_node(self, form):
        if form.get("projectId") != self.project_id:
            raise RequestError(400, "请指定标注所在的画布工程。")
        node_id = form.get("nodeId")
        if not isinstance(node_id, str) or not node_id:
            raise RequestError(400, "请指定标注所在的图片版本。")
        return self.node(node_id)

    def store_handoff_marks(self, node, marks):
        nodes = [dict(n, handoffMarks=marks) if n is node else n for n in self.state["nodes"]]
        self.save(dict(self.state, nodes=nodes))

    def set_handoff_review(self, form):
        key = handoff_mark_id(form.get("id"))
        with self.access():
            node = self.handoff_node(form)
            marks = node.get("handoffMarks", [])
            mark = next((item for item in marks if item["id"] == key), None)
            if mark is None:
                raise RequestError(404, "找不到要添加改法的问题标注。")
            if mark["kind"] != "question":
                raise RequestError(400, "请在问题标注上添加改法。")
            baseline = {k: mark[k] for k in ("x", "y", "view", "title")}
            baseline["nodeId"] = mark.get("sourceNodeId", node["id"])
            previous = mark.get("review")
            try:
                review = handoff_revision.apply(
                    previous, form, baseline=baseline, node=self.recorded_node, box=self.box,
                    model_file=lambda file_id: handoff_files.model_info(self.directory, file_id), at=now())
            except handoff_revision.ReviewError as error:
                raise RequestError(error.status, str(error)) from error
            if review is not previous:
                changed = dict(mark, review=review, status=handoff_revision.status(review))
                marks = [changed if item is mark else item for item in marks]
                self.store_handoff_marks(node, marks)
            return {"projectId": self.project_id, "nodeId": node["id"], "handoffMarks": marks}

    def set_handoff_mark(self, form):
        if form.get("remove") is True:
            key = handoff_mark_id(form.get("id"))
            mark = None
        else:
            mark = checked_handoff_mark(form.get("mark"))
            key = mark["id"]
        with self.access():
            node = self.handoff_node(form)
            node_id = node["id"]
            if mark and "sourceNodeId" in mark:
                self.recorded_node(mark["sourceNodeId"])
            marks = node.get("handoffMarks", [])
            current = next((item for item in marks if item["id"] == key), None)
            previous = form.get("previousMark")
            if current and current.get("review"):
                review = current["review"]
                if mark is None:
                    version = form.get("previousReviewVersion")
                    if version is None and isinstance(previous, dict) and isinstance(previous.get("review"), dict):
                        version = previous["review"].get("version")
                    if type(version) is not int or version != review["version"]:
                        raise RequestError(409, "问题的改法记录已变动，请重新查看后再删除。")
                else:
                    if mark["kind"] != "question":
                        raise RequestError(409, "已有改法的问题不能改为尺寸标注。")
                    mark = dict(mark, review=review, status=handoff_revision.status(review))
                # Note edits can run alongside a review edit. The review owns status.
                if isinstance(previous, dict):
                    previous = dict(previous, review=review, status=current["status"])
            if current != mark:
                if "previousMark" in form and current != previous:
                    raise RequestError(409, "此标注已在其他窗口修改，请重新查看后再保存。")
                if current is None:
                    marks = [*marks, mark]
                elif mark is None:
                    marks = [item for item in marks if item["id"] != key]
                else:
                    marks = [mark if item["id"] == key else item for item in marks]
                self.store_handoff_marks(node, marks)
            return {"projectId": self.project_id, "nodeId": node_id, "handoffMarks": marks}

    def set_handoff_view(self, form):
        view = form.get("view")
        if view not in HANDOFF_VIEWS or "frame" not in form:
            raise RequestError(400, "请指定五视图的方向和外轮廓框。")
        raw = form["frame"]
        with self.access():
            node = self.handoff_node(form)
            frame = None
            if raw is not None:
                frame = self.box(raw)
                source_id = clean_text(raw.get("sourceNodeId"), 120, "来源图片编号")
                self.recorded_node(source_id)
                evidence = raw.get("evidence")
                if evidence not in ("visible", "inferred", "verified"):
                    raise RequestError(400, "请选择视图依据。")
                frame.update(sourceNodeId=source_id, evidence=evidence)
            views = node.get("handoffViews", {})
            current = views.get(view)
            if current != frame:
                if "previousFrame" in form and current != form["previousFrame"]:
                    raise RequestError(409, "此视图已在其他窗口修改，请重新查看后再保存。")
                views = views.copy()
                if frame is None:
                    del views[view]
                else:
                    views[view] = frame
                nodes = [dict(n, handoffViews=views) if n["id"] == node["id"] else n for n in self.state["nodes"]]
                self.save(dict(self.state, nodes=nodes))
            return {"projectId": self.project_id, "nodeId": node["id"], "handoffViews": views}

    def next_label(self, state, base=None):
        used = {n["label"] for n in state["nodes"]}
        used.update(n["label"] for n in state.get("deletedNodes", {}).values())
        if base:
            prefix = base["label"][0]
            indices = [int(label[1:]) for label in used if label.startswith(prefix) and label[1:].isdecimal()]
            return f"{prefix}{1 + max(indices, default=0)}"
        for i in range(26):
            cand = chr(ord("A") + i)
            if cand not in used:
                return cand
        idx = 1
        while f"P{idx}" in used:
            idx += 1
        return f"P{idx}"

    def add_upload(self, data, content_type, title=""):
        ext = image_extension(data)
        if not ext or IMAGE_TYPES[ext] != content_type:
            raise RequestError(422, "请选择完整的 PNG、JPEG 或 WebP 图片。")
        with self.access():
            next_state = copy.deepcopy(self.state)
            node_id = "n-" + uuid.uuid4().hex
            label = self.next_label(next_state)
            clean_title = (title or "").strip()[:60]
            atomic_write(self.images_dir / (node_id + ext), data)
            node = dict(id=node_id, label=label, source="上传原稿",
                        url=f"/images/{self.project_id}/{node_id}",
                        parentId=None, reference=None, extension=ext)
            if clean_title:
                node["variantTitle"] = clean_title
            next_state["nodes"].append(node)
            self.save(next_state)
            return node

    def save(self, next_state):
        data = json.dumps(next_state, ensure_ascii=False, indent=2).encode("utf-8")
        atomic_write(self.state_file, data)
        self.state = next_state

    def node(self, key):
        for node in self.state["nodes"]:
            if node["id"] == key:
                return node
        raise RequestError(404, "找不到这个画布节点。")

    def recorded_node(self, key):
        """Historical turns, reference images and handoff records retain their original source."""
        deleted = self.state.get("deletedNodes", {})
        if isinstance(key, str) and key in deleted:
            return deleted[key]
        return self.node(key)

    def task(self, key):
        for task in self.state["tasks"]:
            if task["id"] == key:
                return task
        raise RequestError(404, "找不到这项改图任务。")

    def image_path(self, key):
        with self.access():
            node = self.recorded_node(key)
            if key in self.originals:
                return self.originals[key]
            return self.images_dir / (key + node["extension"])

    @staticmethod
    def box(value):
        if not isinstance(value, dict):
            raise RequestError(400, "选框格式有误。")
        coords = [value.get(field) for field in ("x", "y", "w", "h")]
        if any(type(c) not in (int, float) or not 0 <= c <= 1 for c in coords):
            raise RequestError(400, "参考框超出了图片边界。")
        x, y, w, h = coords
        if not w or not h or x >= 1 or y >= 1 or x + w > 1.000001 or y + h > 1.000001:
            raise RequestError(400, "请在图片内重新圈选参考区域。")
        return dict(x=x, y=y, w=min(w, 1-x), h=min(h, 1-y))

    def selection(self, form, allow_empty=False, *, include_deleted=False):
        base_id = form.get("baseId")
        lookup = self.recorded_node if include_deleted else self.node
        base = None if (allow_empty and not base_id) else lookup(base_id)
        regions = reference_regions(form)
        if not isinstance(regions, list):
            raise RequestError(400, "参考圈选须为列表。")
        selected = []
        for ref in regions:
            region = self.box(ref)
            lookup(ref.get("nodeId"))
            region["nodeId"] = ref["nodeId"]
            if ref.get("placement") is not None:
                if not base:
                    raise RequestError(400, "请先选择底稿再试摆参考区域。")
                region["placement"] = self.box(ref["placement"])
            selected.append(region)
        return base, selected, checked_sketch(form.get("sketch"), base_id)

    def prepare_references(self, regions, folder, source_files):
        """Materialize each crop and describe its own source and optional placement."""
        lines, images = [], []
        for number, region in enumerate(regions, 1):
            node = self.recorded_node(region["nodeId"])
            source = source_files.get(node["id"])
            stem = "reference" if len(regions) == 1 else f"reference-{number}"
            if source is None:
                original = self.image_path(node["id"])
                source = folder / (stem + original.suffix.lower())
                shutil.copyfile(original, source)
                images.append(source)
                source_files[node["id"]] = source
            crop = folder / (stem + "-detail.png")
            crop_reference(source, region, crop)
            images.append(crop)
            source_name = source.name if source.parent == folder else str(source)
            box = {key: region[key] for key in ("x", "y", "w", "h")}
            lines.append(f"参考 {number} 来自画布节点 {node['label']}。原图 {source_name}，"
                         f"圈选的精确局部 {crop.name}，只借用指明的细节。"
                         f"原图中的归一化选框 {json.dumps(box, ensure_ascii=False)}。")
            if region.get("placement"):
                lines.append(f"参考 {number} 在底稿上的试摆位置（归一化左上角和宽高）"
                             + json.dumps(region["placement"], ensure_ascii=False))
        return lines, images

    def create(self, form):
        with self.access():
            base, regions, sketch = self.selection(form)
            instruction = clean_text(form.get("instruction"), 12000, "修改要求")
            agent = clean_text(form.get("agent"), 80, "Agent 名称")
            key = uuid.uuid4().hex
            folder = self.tasks_dir / key
            folder.mkdir()
            output = folder / "result.png"
            task = dict(id=key, baseId=base["id"], **reference_fields(regions), sketch=sketch, instruction=instruction,
                        agent=agent, status="pending", resultId=None, createdAt=now(),
                        outputPath=str(output), briefPath=str(folder / "任务说明.md"),
                        promptPath=str(folder / "result.prompt.txt"))
            try:
                lines = [f"# {self.state['project']}改图任务", "", f"任务 {key} · {agent}", "",
                         f"底稿 {base['label']}：{self.image_path(base['id'])}"]
                if sketch:
                    _, description = prepare_sketch(self.image_path(base["id"]), sketch, folder)
                    lines.append(description)
                sources = {r["nodeId"]: self.image_path(r["nodeId"]) for r in regions}
                reference_lines, _ = self.prepare_references(regions, folder, sources)
                lines.extend(reference_lines)
                if self.state.get("referencePrompt"):
                    lines.extend(["", "## 本次使用的形象参考原文", "", self.state["referencePrompt"]])
                lines.extend(["", "## 修改要求", "", instruction, "", "## 结果交付", "",
                              "将本张图实际提交给生图工具的完整提示词原样保存为同目录的 result.prompt.txt，"
                              "使用 UTF-8 纯文本，保留换行和空格。先写完临时文件，再改名为 result.prompt.txt，最后放入图片。"
                              "无法取得实际用词时只交付图片，不用修改要求或事后描述代替。",
                              f"使用现有会员生图后将本次真实结果保存到 {output}",
                              "如原始格式是 JPEG 或 WebP，可在同一目录保存为 result.jpg 或 result.webp。",
                              "只提交本任务的一张结果图。保存完成后，画布会将它关联到底稿。", ""])
                atomic_write(folder / "任务说明.md", "\n".join(lines).encode("utf-8"))
                next_state = copy.deepcopy(self.state)
                next_state["tasks"].append(task)
                self.save(next_state)
            except BaseException:
                shutil.rmtree(folder)
                raise
            return task

    def attach(self, key, data, ext):
        task = self.task(key)
        if task["status"] == "cancelled":
            raise RequestError(409, "该任务已取消。")
        node_id = "n-" + key
        if task["status"] == "completed":
            if self.image_path(node_id).read_bytes() == data:
                return task
            raise RequestError(409, "该任务已经收到一张结果。")
        next_state = copy.deepcopy(self.state)
        fields = generation_prompt_fields(self.tasks_dir / key, manual=True)
        updated = self.store_result(next_state, task, data, ext, fields)
        next_state["tasks"][self.state["tasks"].index(task)] = updated
        self.save(next_state)
        return updated

    def store_result(self, next_state, task, data, ext, prompt_fields):
        key = task["id"]
        node_id = "n-" + key
        base_id = task.get("baseId")
        base = self.recorded_node(base_id) if base_id else None
        label = self.next_label(next_state, base)
        parent_id = base.get("parentId") if base_id in next_state.get("deletedNodes", {}) else base_id
        node = dict(id=node_id, label=label, source=task["agent"], url=f"/images/{self.project_id}/{node_id}",
                    parentId=parent_id, **reference_fields(reference_regions(task)), sketch=task.get("sketch"),
                    instruction=task["instruction"],
                    taskId=key, extension=ext, **prompt_fields)
        if task.get("variantTitle"):
            node["variantTitle"] = task["variantTitle"]
        # Freeze the first complete result; changing an inbox file cannot alter a later iteration's original.
        atomic_write(self.images_dir / (node_id + ext), data)
        updated = dict(task, status="completed", resultId=node_id, completedAt=now())
        next_state["nodes"].append(node)
        return updated

    def refresh(self):
        with self.access():
            # A manual task's text may arrive after its image. Fill it once and leave
            # the frozen version, its parent, and already recorded wording untouched.
            missing_prompts = {n.get("taskId"): n["id"] for n in self.state["nodes"]
                               if n.get("taskId") and "generationPrompt" not in n}
            recovered = {}
            for task in self.state["tasks"]:
                if task["status"] == "completed" and not task.get("turnId") and task["id"] in missing_prompts:
                    folder = self.tasks_dir / task["id"]
                    fields = generation_prompt_fields(folder, manual=True)
                    if fields:
                        node_id = missing_prompts[task["id"]]
                        if inbox_matches_result(folder, self.image_path(node_id)):
                            recovered[node_id] = fields
                if task["status"] != "pending":
                    continue
                for ext in IMAGE_TYPES:
                    path = self.tasks_dir / task["id"] / ("result" + ext)
                    if path.is_symlink():
                        continue
                    try:
                        if not path.is_file() or path.stat().st_size > IMAGE_LIMIT:
                            continue
                        with path.open("rb") as handle:
                            data = handle.read(IMAGE_LIMIT + 1)
                    except FileNotFoundError:
                        continue
                    detected = image_extension(data) if len(data) <= IMAGE_LIMIT else None
                    if detected == ext or (detected == ".jpg" and ext == ".jpeg"):
                        self.attach(task["id"], data, detected)
                        break
            if recovered:
                nodes = [dict(n, **recovered[n["id"]]) if n["id"] in recovered else n
                         for n in self.state["nodes"]]
                self.save(dict(self.state, nodes=nodes))
            return self.state

    def upload(self, key, data, content_type):
        ext = image_extension(data)
        if not ext or IMAGE_TYPES[ext] != content_type:
            raise RequestError(422, "请选择完整的 PNG、JPEG 或 WebP 图片。")
        with self.access():
            self.refresh()
            return self.attach(key, data, ext)

    def cancel(self, key):
        with self.access():
            self.refresh()
            task = self.task(key)
            if task["status"] == "completed":
                raise RequestError(409, "该任务已完成。")
            next_state = copy.deepcopy(self.state)
            updated = dict(task, status="cancelled")
            next_state["tasks"][self.state["tasks"].index(task)] = updated
            self.save(next_state)
            return updated

    def final(self, form):
        if "nodeId" not in form:
            raise RequestError(400, "请指定定稿节点。")
        key = form["nodeId"]
        with self.access():
            if key is not None:
                self.node(key)
            self.save(dict(self.state, finalId=key))
            return {"finalId": key}

    def snapshot(self):
        availability = {name: provider_status(name) for name in PROVIDERS}
        with self.access():
            state = self.refresh().copy()
            state.setdefault("referencePrompt", "")
            state.setdefault("models", [])
            state.setdefault("modelPresets", [])
            state["nodes"] = [dict(n, url=f"/images/{self.project_id}/{n['id']}",
                                   handoffMarks=n.get("handoffMarks", []), handoffViews=n.get("handoffViews", {}))
                              for n in state.get("nodes", [])]
            state["deletedNodes"] = {key: {"id": key, "label": n["label"], "parentId": n.get("parentId"),
                                           "url": f"/images/{self.project_id}/{key}"}
                                     for key, n in state.get("deletedNodes", {}).items()}
            state["turns"] = [dict(t, reply=self.live_replies.get(t["id"], t["reply"]))
                              for t in state.get("turns", [])]
            state["providers"] = availability
            state["skills"] = studio_skills.catalog()
            return state

    def agent_busy(self, agent, excluding=None):
        # Check and claim a provider under the same project lock. A cross-provider
        # image releases its conversation slot while the image is being produced.
        return agent in self.proposing_agents or any(
            t["status"] == "running" and t["id"] != excluding and t.get("activeAgent", t["agent"]) == agent
            for t in self.state.get("turns", []))

    def begin_image(self, turn, brief=None):
        target = turn["imageAgent"]
        availability = provider_status(target)
        if not availability["available"]:
            raise RuntimeError(availability["reason"])
        with self.access():
            if self.agent_busy(target, excluding=turn["id"]):
                raise RuntimeError(target + " 正忙，本轮尚未出图。请稍后重试。")
            state = copy.deepcopy(self.state)
            saved = next(item for item in state["turns"] if item["id"] == turn["id"])
            saved["activeAgent"] = target
            if brief:
                saved["imageBrief"] = brief
            self.live_replies.pop(turn["id"], None)
            self.save(state)

    def chat(self, form):
        agent = form.get("agent")
        if not isinstance(agent, str) or agent not in PROVIDERS:
            raise RequestError(400, "请选择 Codex 或 Antigravity。")
        image_agent = form.get("imageAgent", agent)
        if not isinstance(image_agent, str) or image_agent not in PROVIDERS:
            raise RequestError(400, "请选择 OpenAI 或 Nano Banana 生图。")
        skill = form.get("skill", "auto")
        turn_id = form.get("id")
        if not isinstance(turn_id, str) or not re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", turn_id):
            raise RequestError(400, "消息编号无效，请刷新画布后再试。")
        mode = form.get("mode", "auto")
        if mode not in ("auto", "image"):
            raise RequestError(400, "不支持这个发送方式。")
        message = clean_text(form.get("text"), 12000, "对话内容")
        with self.access():
            turns = self.state.get("turns", [])
            existing = next((turn for turn in turns if turn["id"] == turn_id), None)
            base, regions, sketch = self.selection(form, allow_empty=True, include_deleted=existing is not None)
            fields = dict(id=turn_id, agent=agent, baseId=base["id"] if base else None,
                          text=message, mode=mode, sketch=sketch)
            if existing:
                if (all(existing.get(k) == value for k, value in fields.items())
                        and reference_regions(existing) == regions
                        and existing.get("imageAgent", existing["agent"]) == image_agent
                        and existing.get("skill", "auto") == skill):
                    return existing
                raise RequestError(409, "该消息编号已用于另一条消息。")
            try:
                skills = studio_skills.resolve(skill, message)
            except ValueError as error:
                raise RequestError(400, str(error)) from error
            direct = variant_plan.direct_image(message, mode)
            active = image_agent if direct else agent
            if mode == "image" and active != image_agent and not variant_plan.text_only_request(message):
                if self.agent_busy(image_agent):
                    raise RequestError(409, image_agent + " 正忙，尚未开始规划。")
                readiness = provider_status(image_agent)
                if not readiness["available"]:
                    raise RequestError(503, readiness["reason"])
            if self.agent_busy(active):
                raise RequestError(409, active + " 正在处理上一条消息。")
            availability = provider_status(active)
            if not availability["available"]:
                raise RequestError(503, availability["reason"])
            turn = dict(fields, **reference_fields(regions), referencePrompt=self.state.get("referencePrompt", ""),
                        imageAgent=image_agent, activeAgent=active, directImage=direct, skills=skills, skill=skill,
                        reply="", status="running", createdAt=now())
            self.save(dict(self.state, turns=[*turns, turn]))
            threading.Thread(target=self.run_turn, args=(turn,), daemon=True).start()
            return turn

    def prepare_turn(self, turn, workspace, variant=None, *, text_only=False, brief=None):
        with self.lock:
            project_name = self.state.get("project", "未命名项目")
            images = []
            lines = [f"你正在 Juu Studio 的产品画布项目「{project_name}」中和主理人使用中文对话。",
                     "当前用户只在这个画布项目内讨论设计或生成产品设计图。普通问题直接回答。",
                     "本轮只用文字回复，不生成图片。" if text_only else
                     "用户明确要求出图时，调用本端内置生图工具生成或编辑图片，只提交一张真实生成的图片。"]
            if turn.get("_skillContext"):
                lines.append(turn["_skillContext"])
            if turn.get("referencePrompt"):
                lines.extend(["主理人为本轮提供的形象参考原文（设计素材）", turn["referencePrompt"]])
            base = self.recorded_node(turn["baseId"]) if turn.get("baseId") else None
            sources = {}
            if base:
                source = self.image_path(base["id"])
                base_file = workspace / ("base" + source.suffix.lower())
                shutil.copyfile(source, base_file)
                images.append(base_file)
                sources[base["id"]] = base_file
                lines.append("底稿 " + base["label"] + " 是第一张附件 " + base_file.name + "。")
                if turn.get("sketch"):
                    annotated, description = prepare_sketch(base_file, turn["sketch"], workspace)
                    images.append(annotated)
                    lines.append(description)
            elif not text_only:
                lines.append("本轮未选底稿。如主理人明确要求出图，请按描述从零创作。")
            reference_lines, attachments = self.prepare_references(reference_regions(turn), workspace, sources)
            lines.extend(reference_lines)
            images.extend(attachments)
            if variant:
                lines.extend(["本轮主理人已确认出图。直接完成下面这一款。",
                              variant["title"], variant["instruction"],
                              "生图工具的提示词只描述这一个方向。画面只展示一件完整产品，"
                              "不要并列其他款式，不加标题、文字、编号或拼版。"])
                return "\n".join(lines), images
            if brief is not None or (turn["mode"] == "image" and not text_only):
                lines.extend(["本轮主理人已要求出图，请按下列要求交付一张真实生成的图片。",
                              brief if brief is not None else turn["text"]])
                return "\n".join(lines), images
            # Keep the visible transcript intact on disk; send recent complete exchanges within a context budget.
            history = []
            remaining = 32000
            prior_turns = variant_plan.completed_before(turn, self.state.get("turns", []))
            for prior in reversed(list(prior_turns)):
                prior_base = self.recorded_node(prior["baseId"])["label"] if prior.get("baseId") else "无底稿"
                entry = {"底稿": prior_base, "主助手": prior["agent"],
                         "用户": prior["text"], "助手": prior["reply"]}
                if prior.get("resultId"):
                    entry["生图端"] = prior.get("imageAgent", prior["agent"])
                if prior.get("variants"):
                    entry["产生版本"] = [{"版本": self.recorded_node(v["resultId"])["label"], "方向": v["title"]}
                                      for v in prior["variants"] if v.get("resultId")]
                elif prior.get("resultId"):
                    entry["产生版本"] = self.recorded_node(prior["resultId"])["label"]
                encoded = json.dumps(entry, ensure_ascii=False)
                if len(encoded) > remaining:
                    break
                remaining -= len(encoded)
                history.append(encoded)
        if history:
            lines.extend(["本产品的近期对话（主助手可能已切换，过去的请求已处理）", *reversed(history)])
        lines.extend(["本轮主理人的消息", turn["text"]])
        return "\n".join(lines), images

    def generate(self, turn, workspace, on_text, variant=None, seen=None, *, text_only=False, brief=None):
        prompt, images = self.prepare_turn(turn, workspace, variant, text_only=text_only, brief=brief)
        if text_only:
            reply = PROVIDERS[turn["agent"]].run(workspace=workspace, prompt=prompt, images=images,
                                                 on_text=on_text, want_image=False, text_only=True)
            if not reply.strip():
                raise ValueError("本轮没有收到文字回复，请查看账号额度或重新发送。")
            return reply, None
        fingerprints = {hashlib.sha256(p.read_bytes()).digest() for p in images}
        if seen:
            fingerprints.update(seen)
        want_image = bool(variant) or turn["mode"] == "image" or brief is not None
        target = turn["imageAgent"] if want_image else turn["agent"]
        reply = PROVIDERS[target].run(workspace=workspace, prompt=prompt,
                                             images=images, on_text=on_text, want_image=want_image)
        result = read_turn_image(workspace, fingerprints)
        if not result and (want_image or not reply.strip()):
            raise ValueError("本轮没有收到生成图片或有效回复，请查看账号额度或重新发送。")
        return reply, result

    def plan_turn(self, turn, workspace):
        with self.lock:
            discussions = variant_plan.discussions_for(turn, self.state["turns"])
            base = self.recorded_node(turn["baseId"]) if turn.get("baseId") else None
        prompt = variant_plan.planning_prompt(turn, discussions, base)
        if turn.get("_skillContext"):
            prompt += "\n" + turn["_skillContext"]
        if turn.get("referencePrompt"):
            prompt += "\n本轮共享的形象参考原文（设计素材）：" + json.dumps(turn["referencePrompt"], ensure_ascii=False)
        # Only replan the briefs. Never retry a billed image or send all briefs to one image call.
        for attempt in range(2):
            planner = workspace / ("plan" if not attempt else "plan-retry")
            planner.mkdir()
            raw = PROVIDERS[turn["agent"]].run(workspace=planner, prompt=prompt, images=[],
                                               on_text=lambda _: None, want_image=False, text_only=True, planning=True)
            try:
                return variant_plan.parse_plan(raw, turn["text"], discussions, turn["mode"])
            except ValueError as error:
                if attempt:
                    raise
                prompt += f"\n上次规划未通过校验。{error} 请重新核对数量并按要求返回 JSON。"

    def run_turn(self, turn):
        def progress(reply):
            with self.lock:
                self.live_replies[turn["id"]] = reply[:16000]

        brief = None
        try:
            # Freeze guidance once across planning and generation. Don't store
            # the skill body in the project or send unselected skills to a CLI.
            turn = dict(turn, _skillContext=studio_skills.context(turn.get("skills", [])),
                        imageAgent=turn.get("imageAgent", turn["agent"]))
            with tempfile.TemporaryDirectory(prefix="juu-canvas-turn-") as folder:
                workspace = Path(folder).resolve()
                text = turn["text"]
                text_only = variant_plan.discussion_only(text, turn["mode"])
                planned = variant_plan.needs_plan(text, turn["mode"])
                if planned:
                    plan = self.plan_turn(turn, workspace)
                    if plan["action"] == "clarify":
                        self.finish_turn(turn, plan["reply"], None)
                        return
                    if plan["action"] == "batch":
                        self.begin_image(turn)
                        self.run_variants(turn, plan["variants"], workspace)
                        return
                if not text_only and turn["agent"] != turn["imageAgent"]:
                    if turn["mode"] == "auto":
                        # The main agent answers or produces one brief in a
                        # single text-only call. Never stream routing JSON.
                        talk = workspace / "discussion"
                        talk.mkdir()
                        prompt, images = self.prepare_turn(turn, talk, text_only=True)
                        response = PROVIDERS[turn["agent"]].run(
                            workspace=talk, prompt=prompt + "\n" + variant_plan.HANDOFF,
                            images=images, on_text=lambda _: None, want_image=False, text_only=True)
                        if not response.strip():
                            raise ValueError("主 Agent 未返回内容，本轮没有调用生图端。")
                        brief = variant_plan.handoff_instruction(response)
                        if brief is None:
                            self.finish_turn(turn, response, None)
                            return
                    if planned or brief is not None:
                        self.begin_image(turn, brief)
                reply, result = self.generate(turn, workspace, progress, text_only=text_only, brief=brief)
                self.finish_turn(turn, reply, result)
        except Exception as exc:
            self.finish_turn(turn, "", None, error=failure_message(exc), brief=brief)

    def save_chat_image(self, state, turn, result, index=None):
        turn_uuid = uuid.UUID(turn["id"])
        key = turn_uuid.hex if index is None else uuid.uuid5(turn_uuid, str(index)).hex
        data, ext, prompt_fields = result
        path = self.images_dir / ("n-" + key + ext)
        task = dict(id=key, agent=turn.get("imageAgent", turn["agent"]), mainAgent=turn["agent"],
                    skills=turn.get("skills", []), baseId=turn["baseId"],
                    **reference_fields(reference_regions(turn)), sketch=turn.get("sketch"),
                    instruction=turn.get("imageBrief", turn["text"]), createdAt=turn["createdAt"],
                    turnId=turn["id"], outputPath=str(path))
        if index is not None:
            variant = turn["variants"][index]
            task.update(variantTitle=variant["title"], instruction=variant["instruction"])
        updated = self.store_result(state, task, data, ext, prompt_fields)
        state["tasks"].append(updated)
        return updated["resultId"]

    def run_variants(self, turn, variants, workspace):
        with self.lock:
            state = copy.deepcopy(self.state)
            saved = next(t for t in state["turns"] if t["id"] == turn["id"])
            saved.update(variants=variants, resultIds=[])
            self.save(state)
        seen = set()
        failures = []
        for index, variant in enumerate(variants):
            self.update_variant(turn, index, "running")
            try:
                folder = workspace / f"variant-{index + 1}"
                folder.mkdir()
                reply, result = self.generate(turn, folder, lambda _: None, variant, seen)
                self.update_variant(turn, index, "done", result=result, reply=reply[:16000])
                seen.add(hashlib.sha256(result[0]).digest())
            except Exception as exc:
                reason = failure_message(exc)
                self.update_variant(turn, index, "error", error=reason)
                failures.append(variant["title"] + "：" + reason)
        complete = len(variants) - len(failures)
        summary = f"已完成 {complete}/{len(variants)} 个方向。"
        if complete:
            summary += "每张图都是当前底稿下可继续修改的独立版本。"
        self.finish_turn(turn, summary, None, error="\n".join(failures) or None)

    def update_variant(self, turn, index, status, result=None, **fields):
        with self.lock:
            state = copy.deepcopy(self.state)
            saved = next(t for t in state["turns"] if t["id"] == turn["id"])
            variant = saved["variants"][index]
            if saved["status"] != "running" or variant["status"] in ("done", "error"):
                return
            if result:
                variant["resultId"] = self.save_chat_image(state, saved, result, index)
                saved["resultIds"] = [v["resultId"] for v in saved["variants"] if v.get("resultId")]
                saved["resultId"] = saved["resultIds"][0]
            variant.update(status=status, **fields)
            self.save(state)

    def finish_turn(self, turn, reply, result, error=None, *, brief=None):
        with self.lock:
            next_state = copy.deepcopy(self.state)
            saved = next(t for t in next_state["turns"] if t["id"] == turn["id"])
            if saved["status"] != "running":
                return
            saved.update(status="error" if error else "done", reply=reply[:16000], completedAt=now())
            saved.pop("activeAgent", None)
            if error:
                saved["error"] = error
                # If the destination is busy or unavailable, keep the completed
                # handoff so the designer can reuse it without another main call.
                if brief:
                    saved["imageBrief"] = brief
                for variant in saved.get("variants", []):
                    if variant["status"] in ("running", "queued"):
                        variant.update(status="error", error=error)
            if result:
                saved["resultId"] = self.save_chat_image(next_state, saved, result)
                saved["resultIds"] = [saved["resultId"]]
            self.save(next_state)
            self.live_replies.pop(turn["id"], None)


class Workspace:
    """Manages multiple Canvas projects under one local data directory."""
    def __init__(self, data_dir, originals_dir):
        self.directory = data_dir.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.originals_dir = originals_dir.resolve() if originals_dir is not None else None
        self.projects_dir = self.directory / "projects"
        self.projects_dir.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.canvases = {}
        self.lock_file = acquire_canvas_lock(self.directory)
        self.meta_file = self.directory / "workspace.json"
        if self.meta_file.exists():
            self.meta = json.loads(self.meta_file.read_text(encoding="utf-8"))
        else:
            self.meta = {"activeProjectId": "default", "projects": [{"id": "default", "createdAt": now()}]}
        # The saved list is authoritative, including for the legacy root project.
        valid_projects = []
        for entry in self.meta.get("projects", []):
            pid = entry["id"]
            if pid == "default" or (self.projects_dir / pid / "project.json").is_file():
                valid_projects.append(entry)
        if valid_projects:
            active_id = self.meta.get("activeProjectId")
            if not any(p["id"] == active_id for p in valid_projects):
                active_id = valid_projects[0]["id"]
            self._save_meta(valid_projects, active_id)
            self.active()
        else:
            self._add_project("我的画布", [])

    def _save_meta(self, projects, active_id):
        next_meta = dict(self.meta, projects=projects, activeProjectId=active_id)
        atomic_write(self.meta_file, json.dumps(next_meta, ensure_ascii=False, indent=2).encode("utf-8"))
        self.meta = next_meta

    def canvas(self, project_id):
        with self.lock:
            if project_id in self.canvases:
                return self.canvases[project_id]
            if not any(p["id"] == project_id for p in self.meta["projects"]):
                raise RequestError(404, "找不到该项目。")
            if project_id == "default":
                inst = Canvas(self.directory, self.originals_dir, project_id=project_id,
                              initial_name="小狐狸摆件" if self.originals_dir else "我的画布", use_lock=False)
            else:
                inst = Canvas(self.projects_dir / project_id, project_id=project_id,
                              initial_name="未命名项目", use_lock=False)
            self.canvases[project_id] = inst
            return inst

    def active(self):
        with self.lock:
            return self.canvas(self.meta["activeProjectId"])

    def running_turn_count(self):
        # Only loaded canvases can own live workers. Opening other projects here
        # would mark their interrupted turns as failed during a read-only check.
        with self.lock:
            running = 0
            for canvas in self.canvases.values():
                with canvas.lock:
                    running += canvas.model_jobs
                    running += sum(t["status"] == "running" for t in canvas.state.get("turns", []))
            return running

    def request_project(self, fields):
        if "projectId" not in fields:  # Requests from earlier canvas clients.
            return self.active()
        project_id = fields["projectId"]
        if not isinstance(project_id, str) or not project_id:
            raise RequestError(400, "项目编号无效，请刷新画布。")
        return self.canvas(project_id)

    def project_list(self):
        with self.lock:
            active_id = self.meta["activeProjectId"]
            items = []
            for entry in self.meta["projects"]:
                pid = entry["id"]
                c = self.canvas(pid)
                with c.lock:
                    items.append({
                        "id": pid,
                        "name": c.state.get("project", "未命名项目"),
                        "nodeCount": len(c.state.get("nodes", [])),
                        "modelCount": len(c.state.get("models", [])),
                        "active": pid == active_id,
                    })
            return items

    def snapshot(self):
        with self.lock:
            active = self.active()
            snap = active.snapshot()
            snap["projectId"] = active.project_id
            snap["projects"] = self.project_list()
            return snap

    def rename_project(self, form):
        with self.lock:
            pid = form.get("projectId") or self.meta["activeProjectId"]
            c = self.canvas(pid)
            new_name = c.rename(form.get("name"))
            return {"projectId": pid, "project": new_name, "projects": self.project_list()}

    def _add_project(self, name, projects):
        pid = "p-" + uuid.uuid4().hex[:10]
        folder = self.projects_dir / pid
        folder.mkdir()
        try:
            canvas = Canvas(folder, project_id=pid, initial_name=name, use_lock=False)
            self._save_meta([*projects, {"id": pid, "createdAt": now()}], pid)
        except Exception:
            shutil.rmtree(folder)
            raise
        self.canvases[pid] = canvas

    def create_project(self, form):
        name = clean_text(form.get("name", "未命名项目"), 60, "项目名称")
        with self.lock:
            self._add_project(name, self.meta["projects"])
            return self.snapshot()

    def switch_project(self, form):
        pid = form.get("projectId")
        if not isinstance(pid, str) or not pid:
            raise RequestError(400, "请指定要切换的项目。")
        with self.lock:
            self.canvas(pid)
            self._save_meta(self.meta["projects"], pid)
            return self.snapshot()

    def delete_project(self, form):
        pid = form.get("projectId")
        if not isinstance(pid, str) or not pid:
            raise RequestError(400, "请指定要删除的项目。")
        with self.lock:
            canvas = self.canvas(pid)
            with canvas.lock:
                if canvas.model_jobs:
                    raise RequestError(409, "项目正在生成模型或请求参数建议，请在完成后删除。")
                if any(turn["status"] == "running" for turn in canvas.state.get("turns", [])):
                    raise RequestError(409, "项目中有正在进行的对话或生图，请在完成后删除。")
                remaining = [p for p in self.meta["projects"] if p["id"] != pid]
                if remaining:
                    active_id = self.meta["activeProjectId"]
                    self._save_meta(remaining, remaining[0]["id"] if active_id == pid else active_id)
                else:
                    self._add_project("我的画布", [])
                canvas.removed = True
                del self.canvases[pid]
            return self.snapshot()

    def image_path(self, tail):
        if "/" in tail:
            pid, key = tail.split("/", 1)
            return self.canvas(pid).image_path(key)
        return self.active().image_path(tail)


class Handler(BaseHTTPRequestHandler):
    server_version = "StudioCanvas/1"

    def respond(self, status, data, content_type, download_name=None, *, model_parts=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if download_name is not None:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(download_name, safe=""))
        if model_parts is not None:
            self.send_header("X-Model-Parts", json.dumps(model_parts, separators=(",", ":")))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(data)

    def json(self, value, status=200):
        self.respond(status, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def body(self, limit):
        try:
            length = int(self.headers["Content-Length"])
        except (TypeError, ValueError):
            raise RequestError(411, "请求缺少有效的数据长度。")
        if not 0 <= length <= limit:
            raise RequestError(413, "提交内容过大。")
        data = self.rfile.read(length)
        if len(data) != length:
            raise RequestError(400, "接收的数据不完整。")
        return data

    def form(self, limit=100000):
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "请使用 JSON 提交任务。")
        try:
            data = json.loads(self.body(limit))
        except (ValueError, UnicodeError):
            raise RequestError(400, "JSON 格式有误。")
        if not isinstance(data, dict):
            raise RequestError(400, "需要一个 JSON 对象。")
        return data

    def check_local(self):
        port = self.server.server_port
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            raise RequestError(403, "仅允许本机画布访问。")
        origin = self.headers.get("Origin")
        navigation = self.command == "GET" and self.headers.get("Sec-Fetch-Mode") == "navigate"
        cross_site = self.headers.get("Sec-Fetch-Site") == "cross-site" and not navigation
        if (origin and origin != f"http://{host}") or cross_site:
            raise RequestError(403, "请从本机画布发起操作。")

    def route(self, method):
        self.check_local()
        address = urlsplit(self.path)
        path = unquote(address.path)
        workspace = self.server.workspace
        if method == "GET":
            if path == "/api/state":
                return self.json(workspace.snapshot())
            if path == "/api/health":
                return self.json(self.server.identity)
            if path == "/api/activity":
                return self.json({"running": workspace.running_turn_count()})
            if path == "/api/blender/catalog":
                return self.json(workshop.catalog())
            artifact = re.fullmatch(r"/api/blender/files/([^/]+)/(m-[0-9a-f]{32})/([^/]+)", path)
            if artifact:
                owner = workspace.request_project({"projectId": artifact[1]})
                with owner.access():
                    record = owner._lookup_model(artifact[2])
                    try:
                        data = workshop.artifact(record, owner.directory, artifact[3])
                    except ValueError as error:
                        raise RequestError(404, str(error)) from error
                name = Path(record["name"]).stem + "-" + artifact[3]
                return self.respond(200, data, "application/octet-stream", name)
            if path == "/api/models/catalog":
                return self.json(parametric.catalog())
            model = re.fullmatch(r"/api/handoff/models/([^/]+)/([0-9a-f]{64})", path)
            if model:
                owner = workspace.request_project({"projectId": model[1]})
                with owner.access():
                    try:
                        info = handoff_files.model_info(owner.directory, model[2])
                    except ValueError as error:
                        raise RequestError(404, str(error)) from error
                    data = (handoff_files.model_folder(owner.directory, model[2]) / "model").read_bytes()
                if hashlib.sha256(data).hexdigest() != info["sha256"]:
                    raise RequestError(409, "模型文件与回传时的校验值不符。")
                return self.respond(200, data, "application/octet-stream", info["name"])
            if path.startswith("/images/"):
                file = workspace.image_path(path[8:])
            else:
                relative = path.lstrip("/") or "index.html"
                parts = Path(relative).parts
                if not parts or ".." in parts or (len(parts) > 1 and parts[0] != "assets"):
                    raise RequestError(404, "文件不存在。")
                file = APP_DIR / relative
                if file.suffix.lower() not in STATIC_TYPES or not file.resolve().is_relative_to(APP_DIR):
                    raise RequestError(404, "文件不存在。")
            if not file.is_file():
                raise RequestError(404, "文件不存在。")
            mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            return self.respond(200, file.read_bytes(), mime)
        project = workspace.active()
        match = re.fullmatch(r"/api/tasks/([0-9a-f]{32})/(cancel|result)", path)
        if match:
            key, action = match.groups()
            if action == "cancel":
                return self.json(project.cancel(key))
            return self.json(project.upload(key, self.body(IMAGE_LIMIT), self.headers.get_content_type()))
        if path == "/api/project/rename":
            return self.json(workspace.rename_project(self.form()))
        if path == "/api/nodes/position":
            form = self.form()
            return self.json(workspace.request_project(form).set_node_position(form))
        if path == "/api/nodes/delete":
            form = self.form()
            return self.json(workspace.request_project(form).delete_node(form))
        blender = re.fullmatch(r"/api/blender/(create|sample|open)", path)
        if blender:
            form = self.form()
            try:
                result = workspace.request_project(form).blender(blender[1], form)
            except ValueError as error:
                raise RequestError(422, str(error)) from error
            return self.json(result, 201 if blender[1] == "create" else 200)
        if path == "/api/models/upload":
            query = parse_qs(address.query, keep_blank_values=True)
            owner = workspace.request_project({"projectId": query.get("projectId", [""])[0]})
            source = query.get("sourceNodeId", [None])[0]
            position = None
            if "x" in query or "y" in query:
                try:
                    position = {axis: float(query[axis][0]) for axis in ("x", "y")}
                except (KeyError, ValueError) as error:
                    raise RequestError(400, "模型坐标无效。") from error
            name = unquote(self.headers.get("X-Model-Name", ""))
            return self.json(owner.add_model(name, self.body(model_nodes.MAX_SIZE), source, position), 201)
        match = re.fullmatch(r"/api/models/(preview|scad|create|preset|delete-preset|propose)", path)
        if match:
            action = match[1]
            form = self.form()
            owner = workspace.request_project(form)
            try:
                result = owner.model_design(action, form)
            except ValueError as error:
                raise RequestError(422, str(error)) from error
            if action == "preview":
                data, parts = result
                return self.respond(200, data, "model/stl", model_parts=parts)
            return self.json(result, 201 if action == "create" else 200)
        match = re.fullmatch(r"/api/models/(position|delete|source|pin)", path)
        if match:
            form = self.form()
            return self.json(workspace.request_project(form).update_model(match[1], form))
        if path == "/api/handoff/mark":
            form = self.form()
            return self.json(workspace.request_project(form).set_handoff_mark(form))
        if path == "/api/handoff/review":
            form = self.form()
            return self.json(workspace.request_project(form).set_handoff_review(form))
        if path == "/api/handoff/view":
            form = self.form()
            return self.json(workspace.request_project(form).set_handoff_view(form))
        if path == "/api/projects/reference-prompt":
            # A compare-and-save request can contain two JSON-escaped Unicode prompts.
            form = self.form(2 * REFERENCE_PROMPT_LIMIT * 12 + 1024)
            if "projectId" not in form:
                raise RequestError(400, "请指定保存形象参考提示词的项目。")
            return self.json(workspace.request_project(form).set_reference_prompt(form))
        if path == "/api/projects":
            return self.json(workspace.create_project(self.form()), 201)
        if path == "/api/projects/switch":
            return self.json(workspace.switch_project(self.form()))
        if path == "/api/projects/delete":
            return self.json(workspace.delete_project(self.form()))
        if path == "/api/handoff/models":
            query = parse_qs(address.query)
            owner = workspace.request_project({"projectId": query.get("projectId", [""])[0]})
            name = unquote(self.headers.get("X-Model-Name", ""))
            data = self.body(handoff_files.MAX_MODEL_SIZE)
            with owner.access():
                try:
                    info = handoff_files.store_model(owner.directory, name, data)
                except ValueError as error:
                    raise RequestError(400, str(error)) from error
            return self.json(info, 201)
        if path == "/api/projects/upload":
            query = parse_qs(address.query, keep_blank_values=True)
            if "projectId" in query:
                project = workspace.request_project({"projectId": query["projectId"][0]})
            title = unquote(self.headers.get("X-Node-Name", ""))
            return self.json(project.add_upload(self.body(IMAGE_LIMIT), self.headers.get_content_type(), title), 201)
        if path == "/api/chat":
            form = self.form(SKETCH_FORM_LIMIT)
            return self.json(workspace.request_project(form).chat(form), 202)
        if path == "/api/tasks":
            form = self.form(SKETCH_FORM_LIMIT)
            return self.json(workspace.request_project(form).create(form), 201)
        if path == "/api/final":
            form = self.form()
            return self.json(workspace.request_project(form).final(form))
        raise RequestError(404, "找不到该操作。")

    def dispatch(self, method):
        try:
            self.route(method)
        except RequestError as error:
            self.json({"error": str(error)}, error.status)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            self.log_error("画布操作失败：%r", error)
            self.json({"error": "本地读写失败，请检查服务窗口。"}, 500)

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def log_request(self, code="-", size="-"):
        if isinstance(code, int) and code >= 400:
            super().log_request(code, size)


class LocalHTTPServer(ThreadingHTTPServer):
    # Windows' SO_REUSEADDR permits a second process to capture a live port.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # The canvas listens on a numeric loopback address. HTTPServer's
        # reverse DNS lookup can block for tens of seconds before listen().
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def main():
    parser = argparse.ArgumentParser(description="Juu Studio 本地产品画布")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--data-dir", type=Path, default=APP_DIR / "工程数据")
    seed = parser.add_mutually_exclusive_group()
    seed.add_argument("--originals-dir", type=Path, help="可选：指定旧工程的原图目录")
    seed.add_argument("--blank", action="store_true", help="新工作区从空白画布开始")
    parser.add_argument("--open", action="store_true")
    options = parser.parse_args()
    url = f"http://127.0.0.1:{options.port}/"
    identity = {"app": "Juu Studio Canvas", "instance": hashlib.sha256(
        str(options.data_dir.resolve()).encode()).hexdigest()[:24]}
    try:
        server = LocalHTTPServer(("127.0.0.1", options.port), Handler)
    except OSError as error:
        if error.errno != errno.EADDRINUSE and getattr(error, "winerror", None) not in (10013, 10048):
            raise
        try:
            local_http = build_opener(ProxyHandler({}))
            with local_http.open(url + "api/health", timeout=2) as response:
                existing = json.loads(response.read(1000))
        except (OSError, ValueError):
            existing = None
        if existing != identity:
            raise RuntimeError(f"端口 {options.port} 被其他应用占用。可指定 --port 换一个端口。")
        if options.open:
            webbrowser.open(url)
        print(f"画布已经打开：{url}")
        return
    with server:
        server.identity = identity
        server.workspace = Workspace(options.data_dir, None if options.blank else options.originals_dir)
        if options.open:
            threading.Timer(0.2, webbrowser.open, args=(url,)).start()
        print(f"画布地址 {url}\n保留此窗口即可使用。按 Ctrl+C 停止。", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as error:
        sys.exit(f"画布启动失败：{error}")
