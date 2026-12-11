"""Track per-image prompt text through a batch, a new branch, and a reload."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid
import zlib

import server
from features.sketch import render_reference_sheets


def png(red, width=1, height=1):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = (b"\0" + bytes((red, 0, 0)) * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def read_rgb(path):
    if sys.platform != "darwin":
        from PIL import Image
        with Image.open(path) as image:
            pixels = image.convert("RGB")
        return lambda x, y: pixels.getpixel((x, y))
    bmp = path.with_suffix(".bmp")
    subprocess.run(["/usr/bin/sips", "-s", "format", "bmp", str(path), "--out", str(bmp)],
                   capture_output=True, timeout=30, check=True)
    data = bmp.read_bytes()
    offset, = struct.unpack_from("<I", data, 10)
    width, height = struct.unpack_from("<ii", data, 18)
    bpp, = struct.unpack_from("<H", data, 28)
    stride = ((width * bpp + 31) // 32) * 4
    def rgb(x, y):
        start = offset + (abs(height)-1-y if height > 0 else y) * stride + x * (bpp//8)
        return tuple(data[start:start+3][::-1])
    return rgb


class PromptNodeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.canvas = server.Canvas(self.root, use_lock=False)

    def test_batch_prompts_and_pasted_fragment_follow_the_selected_base(self):
        source = "整体向前倾。\n四个圆角。"
        self.canvas.set_reference_prompt({"referencePrompt": source})
        a_text = " A：淡青。\n保留圆角。 "
        b_text = "B：赭红，哑光。"
        b1_text = "保留圆角。\n沿用 B 的赭红。"
        responses = iter([(a_text, png(1)), (b_text, png(2)), (b1_text, png(3))])
        generation_inputs = []

        def run(*, workspace, prompt, images, text_only=False, **kwargs):
            if text_only:
                self.assertIn(json.dumps(source, ensure_ascii=False), prompt)
                return json.dumps({"action": "batch", "variants": [
                    {"title": "淡青", "instruction": "青色方向"},
                    {"title": "赭红", "instruction": "赭色方向"},
                ]})
            generation_inputs.append((prompt, [p.read_bytes() for p in images]))
            actual_prompt, data = next(responses)
            (workspace / "result.prompt.txt").write_bytes(actual_prompt.encode("utf-8"))
            (workspace / "result.prompt.source").write_text("tool-call", encoding="utf-8")
            (workspace / "result.png").write_bytes(data)
            return "已交付"

        provider = Mock()
        provider.status.return_value = {"available": True, "reason": ""}
        provider.run.side_effect = run
        with patch.dict(server.PROVIDERS, {"Codex": provider}), patch.object(server.threading.Thread, "start"):
            first_request = {"id": str(uuid.uuid4()), "agent": "Codex", "mode": "image",
                             "text": "两个方案各出一张：淡青、赭红。"}
            first = self.canvas.chat(first_request)
            self.canvas.set_reference_prompt({"referencePrompt": "下一轮的参考。"})
            self.assertEqual(self.canvas.chat(first_request)["id"], first["id"])
            self.canvas.run_turn(first)
            saved = self.canvas.state["turns"][0]
            self.assertEqual(saved["status"], "done", saved.get("error"))
            a, b = self.canvas.state["nodes"]
            self.assertEqual([(n["label"], n["parentId"], n["generationPrompt"]) for n in (a, b)],
                             [("A", None, a_text), ("B", None, b_text)])
            self.assertTrue(all(source in prompt for prompt, _ in generation_inputs))
            copied = a["generationPrompt"].splitlines()[1].strip()
            follow = self.canvas.chat({"id": str(uuid.uuid4()), "agent": "Codex", "mode": "image",
                                       "baseId": b["id"], "text": copied})
            self.canvas.run_turn(follow)
            self.assertIn(copied, generation_inputs[-1][0])
            self.assertIn("下一轮的参考。", generation_inputs[-1][0])
            self.assertEqual(generation_inputs[-1][1], [png(2)])

        nodes = server.Canvas(self.root, use_lock=False).state["nodes"]
        self.assertEqual([n["generationPrompt"] for n in nodes], [a_text, b_text, b1_text])
        self.assertTrue(all(n["generationPromptSource"] == "tool-call" for n in nodes))
        self.assertEqual((nodes[2]["label"], nodes[2]["parentId"]), ("B1", b["id"]))

    def test_manual_delivery_can_add_its_exact_prompt_after_image_arrives(self):
        base = self.canvas.add_upload(png(1), "image/png")
        task = self.canvas.create({"agent": "Codex", "baseId": base["id"], "instruction": "请改颜色"})
        Path(task["outputPath"]).write_bytes(png(2))
        node = self.canvas.refresh()["nodes"][-1]
        self.assertNotIn("generationPrompt", node)
        self.assertEqual(node["generationPromptSource"], "unavailable")
        actual = "  light blue\r\n角部倒圆  "
        Path(task["promptPath"]).write_bytes(actual.encode("utf-8"))
        self.assertEqual(self.canvas.refresh()["nodes"][-1]["generationPrompt"], actual)
        Path(task["promptPath"]).write_text("编辑后的文字", encoding="utf-8")
        reloaded = server.Canvas(self.root, use_lock=False).refresh()["nodes"]
        self.assertEqual(len(reloaded), 2)
        self.assertEqual(reloaded[-1]["generationPrompt"], actual)
        self.assertEqual(reloaded[-1]["generationPromptSource"], "task-delivery")
        self.assertNotIn("generationPrompt", reloaded[0])

    def test_reference_conflict_preserves_the_saved_text(self):
        self.canvas.set_reference_prompt({"previousReferencePrompt": "", "referencePrompt": "第一版"})
        with self.assertRaises(server.RequestError) as conflict:
            self.canvas.set_reference_prompt({"previousReferencePrompt": "", "referencePrompt": "过期编辑"})
        self.assertEqual(conflict.exception.status, 409)
        self.assertEqual(self.canvas.state["referencePrompt"], "第一版")

    def test_each_reference_has_its_own_crop_and_placement_on_the_selected_branch(self):
        a, b, c = [self.canvas.add_upload(png(i), "image/png") for i in (1, 2, 3)]
        left = {"x": 0, "y": 0, "w": .5, "h": 1}
        right = dict(left, x=.5)
        refs = [dict(left, nodeId=a["id"], placement=right),
                dict(right, nodeId=c["id"]), dict(right, nodeId=a["id"], placement=left)]
        agent = Mock()
        agent.status.return_value = {"available": True, "reason": ""}

        def crop_file(source, region, destination):
            destination.write_bytes(source.read_bytes() + bytes([int(region["x"] * 2)]))

        def run(*, workspace, prompt, images, **kwargs):
            self.assertEqual([p.read_bytes() for p in images],
                             [png(2), png(1), png(1) + b"\x00", png(3), png(3) + b"\x01", png(1) + b"\x01"])
            self.assertIn("参考 3 来自画布节点 A。原图 reference-1.png，圈选的精确局部 reference-3-detail.png", prompt)
            self.assertIn("参考 1 在底稿上的试摆位置（归一化左上角和宽高）" + json.dumps(right), prompt)
            self.assertNotIn("参考 2 在底稿上的试摆位置", prompt)
            (workspace / "result.png").write_bytes(png(4))
            return "已交付"

        agent.run.side_effect = run
        request = {"id": str(uuid.uuid4()), "agent": "Antigravity", "baseId": b["id"],
                   "references": refs, "text": "借这三个局部修改 B", "mode": "image"}
        with patch.object(server, "crop_reference", side_effect=crop_file), \
                patch.dict(server.PROVIDERS, {"Antigravity": agent}), patch.object(server.threading.Thread, "start"):
            turn = self.canvas.chat(request)
            self.canvas.run_turn(turn)
            done = self.canvas.chat(request)
            self.assertEqual(done["status"], "done", done.get("error"))
            node = self.canvas.node(done["resultId"])
            self.assertEqual((node["parentId"], node["references"]), (b["id"], refs))
            self.assertEqual(self.canvas.state["tasks"][-1]["references"], refs)
            with self.assertRaises(server.RequestError) as conflict:
                self.canvas.chat(dict(request, references=refs[::-1]))
            self.assertEqual(conflict.exception.status, 409)
            manual = self.canvas.create(dict(request, instruction=request["text"]))
            folder = Path(manual["briefPath"]).parent
            self.assertEqual((folder / "reference-3-detail.png").read_bytes(), png(1) + b"\x01")
            self.assertIn("参考 2 来自画布节点 C", Path(manual["briefPath"]).read_text(encoding="utf-8"))

    def test_legacy_turn_replays_with_the_same_single_reference(self):
        a, b = [self.canvas.add_upload(png(i), "image/png") for i in (1, 2)]
        box = {"x": 0, "y": .25, "w": .5, "h": .5}
        ref = dict(box, nodeId=a["id"])
        request = {"agent": "Codex", "id": str(uuid.uuid4()), "baseId": b["id"],
                   "reference": ref, "placement": box, "text": "试摆", "mode": "auto"}
        self.canvas.save(dict(self.canvas.state, turns=[dict(request, status="done", reply="")]))
        self.assertEqual(self.canvas.chat(request)["id"], request["id"])
        modern = dict(request, references=[dict(ref, placement=box)])
        self.assertEqual(self.canvas.chat(modern)["id"], request["id"])
        with self.assertRaises(server.RequestError) as bad:
            self.canvas.chat(dict(modern, references=[ref, dict(ref, h=-1)]))
        self.assertEqual(bad.exception.status, 400)
        self.assertEqual(len(self.canvas.state["turns"]), 1)

    def test_sketch_is_tied_to_its_submitted_base_and_request(self):
        a, b = [self.canvas.add_upload(png(i), "image/png") for i in (1, 2)]
        sketch = {"nodeId": b["id"], "strokes": [{"points": [[0, .5], [1, .5]]}]}
        request = {"id": str(uuid.uuid4()), "agent": "Codex", "baseId": b["id"],
                   "text": "沿线修改", "mode": "image", "sketch": sketch}
        with patch.object(server.threading.Thread, "start"), patch.object(server, "provider_status", return_value={"available": True}):
            turn = self.canvas.chat(request)
            self.assertEqual(self.canvas.chat(request), turn)
            for bad in [dict(request, baseId=a["id"]), dict(request, baseId=None),
                        dict(request, sketch=dict(sketch, strokes=[{"points": [[1.01, 0]]}])),
                        dict(request, sketch=dict(sketch, strokes=[{"points": [[0, .4]] * 16001}]))]:
                with self.assertRaises(server.RequestError) as invalid:
                    self.canvas.chat(bad)
                self.assertEqual(invalid.exception.status, 400)
            with self.assertRaises(server.RequestError) as conflict:
                self.canvas.chat(dict(request, sketch=None))
            self.assertEqual(conflict.exception.status, 409)
            self.canvas.finish_turn(turn, "done", (png(3), ".png", {}))
        saved = server.Canvas(self.root, use_lock=False).state
        self.assertEqual([saved[k][-1]["sketch"] for k in ("nodes", "tasks", "turns")], [sketch] * 3)
        self.assertEqual(saved["nodes"][-1]["parentId"], b["id"])

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Native Canvas rendering platforms")
    def test_sketch_export_has_the_drawn_pixels_and_keeps_original_and_crops(self):
        original = png(10, width=512, height=256)
        base = self.canvas.add_upload(original, "image/png")
        ref = self.canvas.add_upload(png(80), "image/png")
        sketch = {"nodeId": base["id"], "strokes": [
            {"points": [[.15, .25], [.7, .25], [.7, .65]]}, {"points": [[.25, .75]]}]}
        form = {"id": str(uuid.uuid4()), "agent": "Antigravity", "baseId": base["id"],
                "instruction": "改轮廓", "sketch": sketch, "text": "改轮廓", "mode": "image",
                "references": [{"nodeId": ref["id"], "x": .1, "y": .1, "w": .5, "h": .5}]}
        folder = self.root / "run"
        folder.mkdir()
        prompt, images = self.canvas.prepare_turn(form, folder)
        self.assertEqual([img.name for img in images], ["base.png", "base-sketch.png", "reference.png", "reference-detail.png"])
        self.assertEqual(images[0].read_bytes(), original)
        self.assertIn("base-sketch.png", prompt)
        self.assertIn("2 笔", prompt)
        rgb = read_rgb(images[1])
        for x, y in ((230, 64), (358, 120), (128, 191)):
            red, green, blue = rgb(x, y)
            self.assertGreater(red, 140)
            self.assertGreater(red, green + 50)
        self.assertLess(max(rgb(230, 190)), 50)
        task = self.canvas.create(form)
        self.assertEqual(task["sketch"], sketch)
        self.assertTrue(Path(task["briefPath"]).with_name("base-sketch.png").is_file())
        self.assertIn("2 笔", Path(task["briefPath"]).read_text())

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Native Canvas rendering platforms")
    def test_numbered_reference_sheets_keep_each_crop_and_limit(self):
        paths = []
        for i in range(17):
            path = self.root / f"ref-{i}.png"
            path.write_bytes(png(15 * i, width=48, height=24))
            paths.append(path)
        [(image, numbers)] = render_reference_sheets(paths[:3], self.root)
        self.assertEqual(numbers, [1, 2, 3])
        rgb = read_rgb(image)
        centers = [rgb(x, y)[0] for x, y in ((512, 560), (1536, 560), (512, 1584))]
        self.assertLess(centers[0], centers[1])
        self.assertLess(centers[1], centers[2])
        for x, y in ((0, 0), (1024, 0), (0, 1024)):
            # Labels remain readable even when the entire sheet is scaled down.
            light_rows = {py for py in range(85) for px in range(160) if min(rgb(x + px, y + py)) > 180}
            self.assertGreater(len(light_rows), 35)
            self.assertGreater(min(rgb(x + 512, y + 120)), 180)  # letterbox
        sheets = render_reference_sheets(paths, self.root)
        self.assertEqual(len(sheets), 2)
        self.assertEqual([n for _, group in sheets for n in group], list(range(1, 18)))
        with self.assertRaisesRegex(ValueError, "分轮"):
            render_reference_sheets(paths, self.root, max_sheets=1)
        with self.assertRaisesRegex(ValueError, "分轮"):
            render_reference_sheets(paths * 2, self.root)
