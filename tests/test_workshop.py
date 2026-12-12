"""Canvas link / artifact lifetime and trusted worker contract, no app needed."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import server
from features import handoff_files, parametric, workshop

if __package__:
    from .test_model_nodes import ASCII, png
else:
    from test_model_nodes import ASCII, png


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.canvas = server.Canvas(self.root, use_lock=False)
        self.stl = parametric.generate("stand", {})[0]
        self.form = dict(projectId="default", name="测试版", recipe={})
        self.worker = patch.object(workshop, "_run", side_effect=self.render)
        self.rendered = self.worker.start()
        self.addCleanup(self.worker.stop)

    def render(self, root):
        self.assertEqual(self.canvas.model_jobs, 1)
        job = json.loads((root / "job.json").read_text())
        self.assertEqual(set(job), {"body", "reference", "width", "eyeGap", "earHeight",
                                    "cutZ", "slab", "cassette"})
        for key in ("body", "reference"):
            if job[key]:
                self.assertEqual(Path(job[key]).parent, root)
                self.assertTrue(Path(job[key]).is_file())
        (root / "scene.blend").write_bytes(b"scene-data")
        stl = Path(job["body"]).read_bytes() if job["body"] else self.stl
        (root / "body.stl").write_bytes(stl)
        return {"parts": [dict(id="body")], "contacts": [], "warnings": []}

    def create(self, **fields):
        return self.canvas.blender("create", {**self.form, **fields})

    def test_no_paths_code_strings_or_invalid_dimensions(self):
        for recipe in (None, [], {"script": "echo"}, {"bodyFileId": "aa"},
                       {"reference": "/tmp/foo"}, {"params": {"width": True}},
                       {"params": {"eyeGap": 28, "width": 40}}, {"params": {"width": 79.01}},
                       {"offset": [1, 2]}, {"cutZ": float("nan")}, {"cassette": {}},
                       {"bodyModelId": "../none"}, {"cutZ": 0.14}):
            with self.subTest(recipe=recipe), self.assertRaises(ValueError):
                self.create(recipe=recipe)
        self.rendered.assert_not_called()
        self.assertEqual(self.canvas.model_jobs, 0)

    def test_immutable_branch_after_removing_input(self):
        source = self.canvas.add_upload(png(33), "image/png")
        model = self.canvas.add_model("source.stl", self.stl, source["id"])
        args = dict(bodyModelId=model["id"], offset=[2, 1.5, -3])
        first = self.create(sourceNodeId=source["id"], parentModelId=model["id"], recipe=args)
        self.canvas.update_model("delete", dict(projectId="default", modelId=model["id"]))
        second = self.create(parentModelId=first["id"], recipe=args)
        self.assertEqual(second["parentModelId"], first["id"])
        self.assertEqual(second["fileId"], first["fileId"])
        self.assertNotEqual(second["fileId"], model["fileId"])
        self.assertEqual(second["workshop"]["recipe"]["bodyFileId"], model["fileId"])
        self.assertEqual(first["sourceNodeId"], source["id"])
        with self.assertRaises(ValueError):
            self.create(recipe=dict(bodyModelId=first["id"]))
        with self.assertRaises(server.RequestError):
            self.create(parentModelId=model["id"])
        with self.assertRaises(server.RequestError):
            self.create(sourceNodeId="missing")

    def test_artifacts_and_checksums(self):
        m = self.create()
        w = m["workshop"]
        self.assertFalse(w["sliced"])
        self.assertTrue(w["parts"][0]["closed"])
        self.assertEqual(set(w["files"]), {"body.stl", "plates.3mf", "scene.blend"})
        for file, url in w["files"].items():
            self.assertIn(m["id"], url)
            data = workshop.artifact(m, self.root, file)
            self.assertEqual(hashlib.sha256(data).hexdigest(), w["fileIds"][file])
        with self.assertRaises(ValueError):
            workshop.artifact(m, self.root, "../scene.blend")
        folder = handoff_files.model_folder(self.root, w["fileIds"]["scene.blend"])
        (folder / "model").write_bytes(b"bad-bytes!")
        with self.assertRaisesRegex(ValueError, "不一致"):
            workshop.artifact(m, self.root, "scene.blend")

    def test_reject_invalid_input_and_assembly(self):
        model = self.canvas.add_model("foil.stl", ASCII)
        with self.assertRaisesRegex(ValueError, "二进制"):
            self.create(recipe=dict(bodyModelId=model["id"]))
        with self.assertRaises(server.RequestError):
            self.create(projectId="wrong")
        with self.assertRaises(server.RequestError):
            self.create(name="../unsafe")
        self.rendered.assert_not_called()

    def test_sample_preserves_only_checked_fields_and_survives_reload(self):
        first = self.create()
        sample = dict(projectId="default", modelId=first["id"], result="待测",
                      material="PLA", orientation="背板平放", note="  测插销  ", fileUrl="elsewhere")
        with self.assertRaises(ValueError):
            self.canvas.blender("sample", dict(sample, result="未知"))
        with self.assertRaises(ValueError):
            self.canvas.blender("sample", dict(sample, note=" "))
        with self.assertRaises(server.RequestError):
            self.canvas.blender("sample", dict(sample, fileId=first["fileId"]))
        f = first["workshop"]["fileIds"]["plates.3mf"]
        updated = self.canvas.blender("sample", dict(sample, fileId=f))
        record, = updated["workshop"]["samples"]
        self.assertEqual(record["fileUrl"], "/api/handoff/models/default/" + f)
        self.assertEqual(record["note"], "测插销")
        second = self.create(parentModelId=first["id"])
        self.assertEqual(second["workshop"]["samples"], [])
        reopened = server.Canvas(self.root, use_lock=False)
        self.assertEqual(reopened.state["models"], [updated, second])

    def test_failed_worker_and_lost_parent_leave_no_partial_card(self):
        self.rendered.side_effect = ValueError("未能生成")
        with self.assertRaisesRegex(ValueError, "未能生成"):
            self.create()
        self.assertEqual(self.canvas.model_jobs, 0)
        parent = self.canvas.add_model("切割件.stl", self.stl)
        def removed(root):
            self.canvas.update_model("delete", dict(projectId="default", modelId=parent["id"]))
            return self.render(root)
        self.rendered.side_effect = removed
        with self.assertRaises(server.RequestError):
            self.create(parentModelId=parent["id"])
        self.assertEqual(self.canvas.state["models"], [])
        self.assertEqual(self.canvas.model_jobs, 0)

    def test_only_generated_scene_or_plates_can_open_as_a_fresh_copy(self):
        model = self.create()
        with patch.object(workshop.sys, "platform", "darwin"), patch.object(
                workshop, "_PROGRAMS", {"scene.blend": str(self.root)}), patch.object(
                subprocess, "run") as opener:
            for invalid in ("body.stl", "../scene.blend", None):
                with self.assertRaises(ValueError):
                    workshop.open_copy(model, self.root, invalid)
            opener.assert_not_called()
            original = Path(workshop.open_copy(model, self.root, "scene.blend")["path"])
            original.write_bytes(b"my edits")
            again = Path(workshop.open_copy(model, self.root, "scene.blend")["path"])
            self.assertEqual(again.read_bytes(), b"scene-data")
            self.assertEqual(original.read_bytes(), b"my edits")
            self.assertEqual(opener.call_args.args[0], ["/usr/bin/open", "-a", str(self.root), str(again)])
