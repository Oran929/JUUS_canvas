#!/usr/bin/env python3
"""Local project canvas and task-specific image inboxes (Python standard library)."""
import argparse
import copy
import errno
import hashlib
import json
import math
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
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.request import ProxyHandler, build_opener

import agy_provider
import codex_provider
import variant_plan

if os.name == "nt":
    import msvcrt
else:
    import fcntl

APP_DIR = Path(__file__).resolve().parent
ORIGINALS = {"A": "fox_test_001.png", "B": "fox_test_002.png"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
STATIC_TYPES = {".html", ".css", ".js", ".mjs", ".svg", ".ico", ".woff", ".woff2", ".png", ".webp", ".jpg", ".jpeg"}
IMAGE_LIMIT = 48 * 1024 * 1024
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
                return data, ext
        raise ValueError("返回的文件不是有效的新图片，请重新出图。")
    return None


def failure_message(exc):
    return str(exc)[:600] if isinstance(exc, (ValueError, RuntimeError)) else "处理失败，请检查本地服务或重试。"


class Canvas:
    def __init__(self, data_dir, originals_dir=None, project_id="default", initial_name="小狐狸摆件", use_lock=True):
        self.project_id = project_id
        self.directory = data_dir.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock_file = None
        if use_lock:
            self.lock_file = (self.directory / ".lock").open("a")
            try:
                if os.name == "nt":
                    self.lock_file.seek(0)
                    msvcrt.locking(self.lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                self.lock_file.close()
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                raise RuntimeError("该画布已在另一个服务中打开。") from None
        self.originals = {}
        if originals_dir is not None:
            self.originals = {key: originals_dir / filename for key, filename in ORIGINALS.items()}
            for path in self.originals.values():
                if not path.is_file():
                    raise RuntimeError(f"找不到原图：{path}")
        self.lock = threading.RLock()
        self.live_replies = {}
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
                turn.update(status="error", error="画布服务已重启，本轮对话中断。可重新发送。")
                for variant in turn.get("variants", []):
                    if variant["status"] in ("queued", "running"):
                        variant.update(status="error", error="画布服务已重启，此方向未完成。")
            self.save(self.state)

    def rename(self, name):
        clean = clean_text(name, 60, "项目名称")
        with self.lock:
            self.save(dict(self.state, project=clean))
            return clean

    def next_root_label(self, nodes):
        used = {n["label"] for n in nodes}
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
        with self.lock:
            next_state = copy.deepcopy(self.state)
            node_id = "n-" + uuid.uuid4().hex
            label = self.next_root_label(next_state["nodes"])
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

    def task(self, key):
        for task in self.state["tasks"]:
            if task["id"] == key:
                return task
        raise RequestError(404, "找不到这项改图任务。")

    def image_path(self, key):
        with self.lock:
            node = self.node(key)
            if key in self.originals:
                return self.originals[key]
            return self.images_dir / (key + node["extension"])

    @staticmethod
    def box(value):
        if not isinstance(value, dict):
            raise RequestError(400, "选框格式有误。")
        coords = [value.get(field) for field in ("x", "y", "w", "h")]
        if any(type(c) not in (int, float) or not math.isfinite(c) or c < 0 or c > 1 for c in coords):
            raise RequestError(400, "参考框超出了图片边界。")
        x, y, w, h = coords
        if not w or not h or x >= 1 or y >= 1 or x + w > 1.000001 or y + h > 1.000001:
            raise RequestError(400, "请在图片内重新圈选参考区域。")
        return dict(x=x, y=y, w=min(w, 1-x), h=min(h, 1-y))

    def selection(self, form, allow_empty=False):
        base_id = form.get("baseId")
        base = None if (allow_empty and not base_id) else self.node(base_id)
        ref = form.get("reference")
        placement = form.get("placement")
        if ref is not None:
            box = self.box(ref)
            self.node(ref.get("nodeId"))
            ref = dict(nodeId=ref["nodeId"], **box)
        if placement is not None:
            if not ref or not base:
                raise RequestError(400, "请先选择底稿和要拼贴的参考区域。")
            placement = self.box(placement)
        return base, ref, placement

    def create(self, form):
        with self.lock:
            base, ref, placement = self.selection(form)
            instruction = clean_text(form.get("instruction"), 12000, "修改要求")
            agent = clean_text(form.get("agent"), 80, "Agent 名称")
            key = uuid.uuid4().hex
            folder = self.tasks_dir / key
            folder.mkdir()
            output = folder / "result.png"
            task = dict(id=key, baseId=base["id"], reference=ref, placement=placement, instruction=instruction,
                        agent=agent, status="pending", resultId=None, createdAt=now(),
                        outputPath=str(output), briefPath=str(folder / "任务说明.md"))
            try:
                lines = [f"# {self.state['project']}改图任务", "", f"任务 {key} · {agent}", "",
                         f"底稿 {base['label']}：{self.image_path(base['id'])}"]
                if ref:
                    lines.extend([f"参考图 {self.node(ref['nodeId'])['label']}：{self.image_path(ref['nodeId'])}",
                                  "参考圈选位于以下外接框内（以原图左上角为原点，宽高归一化到 0–1）。",
                                  json.dumps(ref, ensure_ascii=False)])
                if placement:
                    lines.extend(["将所选参考局部放在底稿的以下位置（同样使用归一化的左上角和宽高）。",
                                  json.dumps(placement, ensure_ascii=False)])
                lines.extend(["", "## 修改要求", "", instruction, "", "## 结果交付", "",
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
        updated = self.store_result(next_state, task, data, ext)
        next_state["tasks"][self.state["tasks"].index(task)] = updated
        self.save(next_state)
        return updated

    def store_result(self, next_state, task, data, ext):
        key = task["id"]
        node_id = "n-" + key
        base = self.node(task["baseId"]) if task.get("baseId") else None
        if base:
            prefix = base["label"][0]
            index = 1 + sum(n["label"].startswith(prefix) and bool(n["parentId"]) for n in next_state["nodes"])
            label = f"{prefix}{index}"
            parent_id = base["id"]
        else:
            label = self.next_root_label(next_state["nodes"])
            parent_id = None
        node = dict(id=node_id, label=label, source=task["agent"], url=f"/images/{self.project_id}/{node_id}",
                    parentId=parent_id, reference=task["reference"], placement=task.get("placement"),
                    instruction=task["instruction"],
                    taskId=key, extension=ext)
        if task.get("variantTitle"):
            node["variantTitle"] = task["variantTitle"]
        # Freeze the first complete result; changing an inbox file cannot alter a later iteration's original.
        atomic_write(self.images_dir / (node_id + ext), data)
        updated = dict(task, status="completed", resultId=node_id, completedAt=now())
        next_state["nodes"].append(node)
        return updated

    def refresh(self):
        with self.lock:
            for task in self.state["tasks"]:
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
            return self.state

    def upload(self, key, data, content_type):
        ext = image_extension(data)
        if not ext or IMAGE_TYPES[ext] != content_type:
            raise RequestError(422, "请选择完整的 PNG、JPEG 或 WebP 图片。")
        with self.lock:
            self.refresh()
            return self.attach(key, data, ext)

    def cancel(self, key):
        with self.lock:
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
        with self.lock:
            if key is not None:
                self.node(key)
            self.save(dict(self.state, finalId=key))
            return {"finalId": key}

    def snapshot(self):
        availability = {name: provider_status(name) for name in PROVIDERS}
        with self.lock:
            state = self.refresh().copy()
            state["nodes"] = [dict(n, url=f"/images/{self.project_id}/{n['id']}") for n in state.get("nodes", [])]
            state["turns"] = [dict(t, reply=self.live_replies.get(t["id"], t["reply"]))
                              for t in state.get("turns", [])]
            state["providers"] = availability
            return state

    def chat(self, form):
        agent = form.get("agent")
        if not isinstance(agent, str) or agent not in PROVIDERS:
            raise RequestError(400, "请选择 Codex 或 Antigravity。")
        turn_id = form.get("id")
        if not isinstance(turn_id, str) or not re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", turn_id):
            raise RequestError(400, "消息编号无效，请刷新画布后再试。")
        mode = form.get("mode", "auto")
        if mode not in ("auto", "image"):
            raise RequestError(400, "不支持这个发送方式。")
        message = clean_text(form.get("text"), 12000, "对话内容")
        with self.lock:
            base, ref, placement = self.selection(form, allow_empty=True)
            fields = dict(id=turn_id, agent=agent, baseId=base["id"] if base else None, reference=ref,
                          placement=placement, text=message, mode=mode)
            turns = self.state.get("turns", [])
            existing = next((turn for turn in turns if turn["id"] == turn_id), None)
            if existing:
                if all(existing[k] == value for k, value in fields.items()):
                    return existing
                raise RequestError(409, "该消息编号已用于另一条消息。")
            if any(t["agent"] == agent and t["status"] == "running" for t in turns):
                raise RequestError(409, agent + " 正在处理上一条消息。")
            availability = provider_status(agent)
            if not availability["available"]:
                raise RequestError(503, availability["reason"])
            turn = dict(fields, reply="", status="running", createdAt=now())
            self.save(dict(self.state, turns=[*turns, turn]))
            threading.Thread(target=self.run_turn, args=(turn,), daemon=True).start()
            return turn

    def prepare_turn(self, turn, workspace, variant=None):
        with self.lock:
            project_name = self.state.get("project", "未命名项目")
            images = []
            lines = [f"你正在 Juu Studio 的产品画布项目「{project_name}」中和主理人使用中文对话。",
                     "当前用户只在这个画布项目内讨论设计或生成产品设计图。普通问题直接回答。",
                     "用户明确要求出图时，调用本端内置生图工具生成或编辑图片，只提交一张真实生成的图片。"]
            base = self.node(turn["baseId"]) if turn.get("baseId") else None
            if base:
                source = self.image_path(base["id"])
                base_file = workspace / ("base" + source.suffix.lower())
                shutil.copyfile(source, base_file)
                images.append(base_file)
                lines.append("底稿 " + base["label"] + " 是第一张附件 " + base_file.name + "。")
            else:
                lines.append("当前画布还没有底稿，请根据主理人描述直接从零创作一张完整设计图。")
            ref = turn["reference"]
            if ref:
                ref_node = self.node(ref["nodeId"])
                source = self.image_path(ref_node["id"])
                ref_file = workspace / ("reference" + source.suffix.lower())
                shutil.copyfile(source, ref_file)
                crop = workspace / "reference-detail.png"
                crop_reference(ref_file, ref, crop)
                images.extend([ref_file, crop])
                lines.append("附件 " + ref_file.name + " 是参考图 " + ref_node["label"] +
                             "。附件 reference-detail.png 是主理人圈选的精确局部，只借指明的细节。")
            if turn["placement"]:
                lines.append("参考局部在底稿上的试摆位置（归一化左上角和宽高）" +
                             json.dumps(turn["placement"], ensure_ascii=False))
            if variant:
                lines.extend(["本轮主理人已确认出图。直接完成下面这一款。",
                              "交付单个产品的完整独立图片，构图中只展示这一个设计，不加标题、文字、编号或拼版。",
                              variant["title"], variant["instruction"]])
                return "\n".join(lines), images
            # Keep the visible transcript intact on disk; send recent complete exchanges within a context budget.
            history = []
            remaining = 32000
            for prior in reversed(self.state.get("turns", [])):
                if prior["id"] == turn["id"] or prior["agent"] != turn["agent"] or prior["status"] != "done":
                    continue
                prior_base = self.node(prior["baseId"])["label"] if prior.get("baseId") else "无底稿"
                entry = {"底稿": prior_base,
                         "用户": prior["text"], "助手": prior["reply"]}
                if prior.get("variants"):
                    entry["产生版本"] = [{"版本": self.node(v["resultId"])["label"], "方向": v["title"]}
                                      for v in prior["variants"] if v.get("resultId")]
                elif prior.get("resultId"):
                    entry["产生版本"] = self.node(prior["resultId"])["label"]
                encoded = json.dumps(entry, ensure_ascii=False)
                if len(encoded) > remaining:
                    break
                remaining -= len(encoded)
                history.append(encoded)
        if history:
            lines.extend(["本产品中你与主理人的近期对话（过去的请求已处理）", *reversed(history)])
        if turn["mode"] == "image":
            lines.append("用户本轮已点击「直接出图」，请实际生成并交付图像。")
        lines.extend(["本轮主理人的消息", turn["text"]])
        return "\n".join(lines), images

    def generate(self, turn, workspace, on_text, variant=None, seen=None):
        prompt, images = self.prepare_turn(turn, workspace, variant)
        fingerprints = {hashlib.sha256(p.read_bytes()).digest() for p in images}
        if seen:
            fingerprints.update(seen)
        want_image = bool(variant) or turn["mode"] == "image"
        reply = PROVIDERS[turn["agent"]].run(workspace=workspace, prompt=prompt,
                                             images=images, on_text=on_text, want_image=want_image)
        result = read_turn_image(workspace, fingerprints)
        if not result and (want_image or not reply.strip()):
            raise ValueError("本轮没有收到生成图片或有效回复，请查看账号额度或重新发送。")
        return reply, result

    def run_turn(self, turn):
        def progress(reply):
            with self.lock:
                self.live_replies[turn["id"]] = reply[:16000]

        try:
            with tempfile.TemporaryDirectory(prefix="juu-canvas-turn-") as folder:
                workspace = Path(folder).resolve()
                if variant_plan.MULTIPLE.search(turn["text"]):
                    planner = workspace / "plan"
                    planner.mkdir()
                    with self.lock:
                        discussions = variant_plan.discussions_for(turn, self.state["turns"])
                    prompt = variant_plan.planning_prompt(turn, discussions)
                    raw = PROVIDERS[turn["agent"]].run(workspace=planner, prompt=prompt, images=[],
                                                       on_text=lambda _: None, want_image=False, text_only=True)
                    plan = variant_plan.parse_plan(raw, turn["text"], discussions)
                    if plan["action"] == "clarify":
                        self.finish_turn(turn, plan["reply"], None)
                        return
                    if plan["action"] == "batch":
                        self.run_variants(turn, plan["variants"], workspace)
                        return
                reply, result = self.generate(turn, workspace, progress)
                self.finish_turn(turn, reply, result)
        except Exception as exc:
            self.finish_turn(turn, "", None, error=failure_message(exc))

    def save_chat_image(self, state, turn, result, index=None):
        turn_uuid = uuid.UUID(turn["id"])
        key = turn_uuid.hex if index is None else uuid.uuid5(turn_uuid, str(index)).hex
        data, ext = result
        path = self.images_dir / ("n-" + key + ext)
        task = dict(id=key, agent=turn["agent"], baseId=turn["baseId"],
                    reference=turn["reference"], placement=turn["placement"],
                    instruction=turn["text"], createdAt=turn["createdAt"],
                    turnId=turn["id"], outputPath=str(path))
        if index is not None:
            variant = turn["variants"][index]
            task.update(variantTitle=variant["title"], instruction=variant["instruction"])
        updated = self.store_result(state, task, data, ext)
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

    def finish_turn(self, turn, reply, result, error=None):
        with self.lock:
            next_state = copy.deepcopy(self.state)
            saved = next(t for t in next_state["turns"] if t["id"] == turn["id"])
            if saved["status"] != "running":
                return
            saved.update(status="error" if error else "done", reply=reply[:16000], completedAt=now())
            if error:
                saved["error"] = error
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
        # Root project holds the single-instance flock for the whole workspace.
        self.canvases["default"] = Canvas(self.directory, self.originals_dir, project_id="default",
                                          initial_name="小狐狸摆件" if self.originals_dir else "我的画布")
        self.meta_file = self.directory / "workspace.json"
        if self.meta_file.exists():
            self.meta = json.loads(self.meta_file.read_text(encoding="utf-8"))
        else:
            self.meta = {"activeProjectId": "default", "projects": [{"id": "default", "createdAt": now()}]}
            self._save_meta()
        # Ensure any existing subfolders in projects/ are registered and valid
        known = {item["id"] for item in self.meta.get("projects", [])}
        if "default" not in known:
            self.meta.setdefault("projects", []).insert(0, {"id": "default", "createdAt": now()})
            known.add("default")
        valid_projects = []
        for entry in self.meta.get("projects", []):
            pid = entry["id"]
            if pid == "default" or (self.projects_dir / pid / "project.json").is_file():
                valid_projects.append(entry)
        self.meta["projects"] = valid_projects
        if not any(p["id"] == self.meta.get("activeProjectId") for p in valid_projects):
            self.meta["activeProjectId"] = "default"
        self._save_meta()

    def _save_meta(self):
        atomic_write(self.meta_file, json.dumps(self.meta, ensure_ascii=False, indent=2).encode("utf-8"))

    def canvas(self, project_id):
        with self.lock:
            if project_id in self.canvases:
                return self.canvases[project_id]
            if not any(p["id"] == project_id for p in self.meta["projects"]):
                raise RequestError(404, "找不到该项目。")
            folder = self.projects_dir / project_id
            inst = Canvas(folder, originals_dir=None, project_id=project_id, initial_name="未命名项目", use_lock=False)
            self.canvases[project_id] = inst
            return inst

    def active(self):
        with self.lock:
            return self.canvas(self.meta["activeProjectId"])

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
                        "active": pid == active_id,
                    })
            return items

    def snapshot(self):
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

    def create_project(self, form):
        name = clean_text(form.get("name", "未命名项目"), 60, "项目名称")
        with self.lock:
            pid = "p-" + uuid.uuid4().hex[:10]
            folder = self.projects_dir / pid
            c = Canvas(folder, originals_dir=None, project_id=pid, initial_name=name, use_lock=False)
            self.canvases[pid] = c
            self.meta["projects"].append({"id": pid, "createdAt": now()})
            self.meta["activeProjectId"] = pid
            self._save_meta()
            return self.snapshot()

    def switch_project(self, form):
        pid = form.get("projectId")
        if not isinstance(pid, str) or not pid:
            raise RequestError(400, "请指定要切换的项目。")
        with self.lock:
            self.canvas(pid)
            self.meta["activeProjectId"] = pid
            self._save_meta()
            return self.snapshot()

    def image_path(self, tail):
        if "/" in tail:
            pid, key = tail.split("/", 1)
            return self.canvas(pid).image_path(key)
        return self.active().image_path(tail)


class Handler(BaseHTTPRequestHandler):
    server_version = "StudioCanvas/1"

    def respond(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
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

    def form(self):
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "请使用 JSON 提交任务。")
        try:
            data = json.loads(self.body(100000))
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
        project = workspace.active()
        if method == "GET":
            if path == "/api/state":
                return self.json(workspace.snapshot())
            if path == "/api/health":
                return self.json(self.server.identity)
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
        match = re.fullmatch(r"/api/tasks/([0-9a-f]{32})/(cancel|result)", path)
        if match:
            key, action = match.groups()
            if action == "cancel":
                return self.json(project.cancel(key))
            return self.json(project.upload(key, self.body(IMAGE_LIMIT), self.headers.get_content_type()))
        if path == "/api/project/rename":
            return self.json(workspace.rename_project(self.form()))
        if path == "/api/projects":
            return self.json(workspace.create_project(self.form()), 201)
        if path == "/api/projects/switch":
            return self.json(workspace.switch_project(self.form()))
        if path == "/api/projects/upload":
            query = parse_qs(address.query, keep_blank_values=True)
            if "projectId" in query:
                project = workspace.request_project({"projectId": query["projectId"][0]})
            title = unquote(self.headers.get("X-Node-Name", ""))
            return self.json(project.add_upload(self.body(IMAGE_LIMIT), self.headers.get_content_type(), title), 201)
        if path == "/api/chat":
            form = self.form()
            return self.json(workspace.request_project(form).chat(form), 202)
        if path == "/api/tasks":
            return self.json(project.create(self.form()), 201)
        if path == "/api/final":
            return self.json(project.final(self.form()))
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
