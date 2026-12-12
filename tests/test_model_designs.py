"""HTTP contract for model versions, project presets, and opt-in AI proposals."""
import json
from http.client import HTTPConnection
from pathlib import Path
import struct
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

import server
from features import model_designs, parametric

if __package__:
    from .test_model_nodes import ASCII, BINARY, png
else:
    from test_model_nodes import ASCII, BINARY, png


class ModelDesignTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        providers = patch.object(server, "provider_status", return_value={"available": True})
        self.status = providers.start()
        self.addCleanup(providers.stop)
        self.workspace = server.Workspace(Path(temp.name), None)
        self.addCleanup(self.workspace.lock_file.close)
        self.canvas = self.workspace.active()
        listener = server.LocalHTTPServer(("127.0.0.1", 0), server.Handler)
        listener.workspace = self.workspace
        self.addCleanup(listener.server_close)
        self.address = listener.server_address
        thread = Thread(target=listener.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(listener.shutdown)
        self.base = {"projectId": "default", "design": {"kind": "stand", "params": {"width": 103}}}

    def request(self, action, form=None, status=200):
        path = action if action.startswith("/") else "/api/models/" + action
        conn = HTTPConnection(*self.address, timeout=10)
        try:
            if form is None:
                conn.request("GET", path)
            else:
                conn.request("POST", path, json.dumps(form).encode(), {"Content-Type": "application/json"})
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, data[:250])
            if response.headers.get_content_type() == "model/stl":
                return data, json.loads(response.headers["X-Model-Parts"])
            if response.headers.get_content_type() == "application/json":
                result = json.loads(data)
                if status >= 400:
                    self.assertTrue(result["error"])
                return result
            return data
        finally:
            conn.close()

    def test_catalog_and_preview_do_not_persist(self):
        before = self.canvas.state_file.read_bytes()
        catalog = self.request("catalog")
        self.assertEqual({t["kind"] for t in catalog["templates"]}, {"stand", "cassette", "assembly"})
        stl, parts = self.request("preview", self.base)
        count, = struct.unpack_from("<I", stl, 80)
        self.assertEqual(len(stl), 84 + 50 * count)
        self.assertEqual(parts, [{"id": "stand", "count": count}])
        self.assertIn("103", self.request("scad", self.base)["scad"])
        self.assertEqual(before, self.canvas.state_file.read_bytes())
        self.assertFalse((self.canvas.directory / "handoff-models").exists())
        self.assertEqual(self.request("/api/activity"), {"running": 0})

    def test_saved_branches_preserve_the_parent_and_image_link(self):
        source = self.canvas.add_upload(png(10), "image/png")["id"]
        parent = self.request("create", dict(self.base, name="原版", sourceNodeId=source), 201)
        self.assertEqual(parent["name"], "原版.stl")
        self.assertEqual(parent["design"]["schemaVersion"], 1)
        self.assertEqual(parent["design"]["params"]["gap"], 1.4)
        branches = []
        for width in [106, 108]:
            form = dict(self.base, name="分支.stl", parentModelId=parent["id"],
                        design={"kind": "stand", "params": {"width": width}})
            branch = self.request("create", form, 201)
            branches.append(branch)
            self.assertEqual(branch["parentModelId"], parent["id"])
            self.assertEqual(branch["sourceNodeId"], source)
            expected = self.request("preview", form)
            self.assertEqual((self.request(branch["url"]), branch["parts"]), expected)
        self.assertEqual(len({m["fileId"] for m in [parent, *branches]}), 3)
        snapshot = server.Canvas(self.canvas.directory, use_lock=False).snapshot()
        self.assertEqual(snapshot["models"], [parent, *branches])
        self.request("create", dict(self.base, name="错误", parentModelId="gone"), 404)
        self.request("create", dict(self.base, name="错误", sourceNodeId="gone"), 404)
        self.request("create", dict(self.base, name="../模型"), 400)
        self.assertEqual(self.request("/api/state")["models"], snapshot["models"])

    def test_presets_are_local_reusable_and_independent_of_nodes(self):
        preset = self.request("preset", dict(self.base, name="  103 毫米  "))
        self.assertEqual(preset["name"], "103 毫米")
        self.request("preset", dict(self.base, name=preset["name"]), 409)
        self.assertEqual(server.Canvas(self.canvas.directory, use_lock=False).snapshot()["modelPresets"], [preset])
        other = self.workspace.create_project({"name": "二"})["projectId"]
        self.assertEqual(self.request("/api/state")["modelPresets"], [])
        self.request("delete-preset", {"projectId": other, "presetId": preset["id"]}, 404)
        saved = self.request("create", dict(self.base, name="分支", design=preset["design"]), 201)
        self.assertEqual(saved["design"], preset["design"])
        self.assertEqual(self.request("/api/state")["models"], [])
        self.request("delete-preset", {"projectId": "default", "presetId": preset["id"]})
        self.assertEqual(self.canvas.snapshot()["modelPresets"], [])
        self.assertEqual(self.canvas.snapshot()["models"], [saved])

    def test_assemblies_keep_local_immutable_source_when_body_card_is_removed(self):
        body = self.canvas.add_model("主体.stl", BINARY)
        design = dict(kind="assembly", params={}, bodyModelId=body["id"], bodyFileId="0" * 64)
        form = dict(self.base, name="组合", design=design)
        # Use a stub for OpenSCAD. These API tests must run on a clean desktop.
        with patch.object(parametric, "generate", return_value=(BINARY, [{"id": "body", "count": 1}])) as render:
            model = self.request("create", form, 201)
            self.assertEqual(model["design"]["bodyFileId"], body["fileId"])
            self.request("delete", dict(projectId="default", modelId=body["id"]))
            saved = self.request("preset", form)
            self.assertEqual(saved["design"]["bodyName"], body["name"])
            self.request("delete", dict(projectId="default", modelId=model["id"]))
            self.request("preview", form)
            self.assertEqual(render.call_args.args[-1], BINARY)
            other = self.workspace.create_project({"name": "二"})["projectId"]
            self.request("preview", dict(form, projectId=other, design=saved["design"]), 422)
            self.request("preview", dict(form, design=dict(design, bodyModelId="other")), 422)
            original = self.canvas.directory / "handoff-models" / body["fileId"] / "model"
            original.write_bytes(BINARY[:-1] + b"\x01")
            self.request("preview", form, 422)
            ascii_body = self.canvas.add_model("文本.stl", ASCII)
            self.request("preview", dict(form, design=dict(design, bodyModelId=ascii_body["id"])), 422)
            self.assertEqual(render.call_count, 2)

    def test_validation_rejects_invalid_or_untrusted_inputs_before_render(self):
        with patch.object(model_designs, "generate") as render:
            self.request("preview", {"design": self.base["design"]}, 400)
            for design in (None, {}, {"kind": [], "params": {}},
                           dict(self.base["design"], schemaVersion=2),
                           {"kind": "assembly", "params": {}, "bodyModelId": None},
                           {"kind": "stand", "params": {"width": True}},
                           {"kind": "stand", "params": {"width": 100, "code": "unknown"}},
                           {"kind": "stand", "params": {"width": float("nan")}},
                           {"kind": "stand", "params": {"slot_depth": 20}}):
                self.request("create", dict(self.base, name="校验", design=design), 422)
            render.assert_not_called()
        self.assertEqual(self.canvas.snapshot()["models"], [])

    def test_text_only_proposal_is_explicit_private_and_never_saved(self):
        source = self.canvas.add_upload(png(40), "image/png")["id"]
        self.canvas.save(dict(self.canvas.state, referencePrompt="私有的形象提示词",
                              turns=[dict(id="x", status="done", reply="私有的聊天", agent="Codex")]))
        before = self.canvas.state_file.read_bytes()
        form = dict(self.base, instruction="加宽三毫米", agent="Codex")
        paths = []

        def respond(**opts):
            paths.append(opts["workspace"])
            self.assertTrue(opts["text_only"])
            self.assertFalse(opts["want_image"])
            self.assertIn("加宽三毫米", opts["prompt"])
            self.assertNotIn("私有的", opts["prompt"])
            self.assertNotIn(source, opts["prompt"])
            self.assertEqual(list(paths[-1].iterdir()), opts["images"])
            self.assertEqual(self.request("/api/activity"), {"running": 1})
            self.request("propose", form, 409)
            self.request("/api/projects/delete", {"projectId": "default"}, 409)
            if form["agent"] == "Antigravity":
                self.assertFalse(opts["planning"])
                self.assertEqual([f.read_bytes() for f in opts["images"]], [png(40)])
            else:
                self.assertEqual(opts["images"], [])
            return json.dumps({"patch": {"width": 106}, "summary": "宽度加三毫米。"})

        for agent in ("Codex", "Antigravity"):
            form.update(agent=agent, sourceNodeId=source if agent == "Antigravity" else None)
            with patch.object(server.PROVIDERS[agent], "run", side_effect=respond) as run:
                result = self.request("propose", form)
                run.assert_called_once()
            self.assertEqual(result["params"], parametric.normalize("stand", {"width": 106}))
            self.assertEqual(result["summary"], "宽度加三毫米。")
            self.assertEqual(self.request("/api/activity"), {"running": 0})
        self.assertEqual(self.canvas.state_file.read_bytes(), before)
        self.assertFalse(any(p.exists() for p in paths))

    def test_ai_errors_do_not_trigger_retries_or_leave_pending_jobs(self):
        form = dict(self.base, instruction="调整", agent="Codex")
        with patch.object(server.PROVIDERS["Codex"], "run") as run:
            self.request("propose", dict(form, sourceNodeId="gone"), 404)
            self.status.return_value = {"available": False, "reason": "未登录"}
            self.request("propose", form, 503)
            run.assert_not_called()
            self.status.return_value = {"available": True}
            replies = ['{"patch":{"width":900},"summary":"超限"}',
                       '{"patch":{"width":101,"width":102},"summary":"重复"}',
                       '{"patch":{"bodyModelId":"xyz"},"summary":"换主体"}',
                       '{"patch":{},"summary":"额外内容","command":"script"}',
                       'bad json']
            for raw in replies:
                run.return_value = raw
                self.request("propose", form, 422)
            run.side_effect = RuntimeError("超时")
            self.request("propose", form, 502)
            self.assertEqual(run.call_count, len(replies) + 1)
        self.assertEqual(self.request("/api/activity"), {"running": 0})
        self.assertEqual(self.request("/api/state")["models"], [])
