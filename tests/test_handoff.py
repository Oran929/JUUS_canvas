"""Keep handoff coordinates, dimensions and view frames attached to their owning version."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import server


class HandoffTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.workspace = server.Workspace(self.root, None)
        self.canvas = self.workspace.active()
        self.addCleanup(self.workspace.lock_file.close)
        self.nodes = [{"id": "A", "label": "A"}, {"id": "B", "label": "B", "parentId": "A"}]
        self.canvas.save(dict(self.canvas.state, nodes=self.nodes))
        availability = patch.object(server, "provider_status", return_value={"available": True})
        availability.start()
        self.addCleanup(availability.stop)
        self.owner = {"projectId": "default", "nodeId": "B"}
        self.question = {"id": "q1", "view": "right", "kind": "question", "title": "是接缝吗？",
                         "status": "pending", "x": 0, "y": .5}
        self.dimension = {"id": "d1", "view": "front", "kind": "dimension", "title": "总宽",
                          "status": "confirmed", "x": .1, "y": .3, "end": {"x": 1, "y": .3},
                          "sourceNodeId": "A", "axis": "width", "value": 60}
        self.frame = {"x": .1, "y": .2, "w": .3, "h": .4, "sourceNodeId": "A", "evidence": "visible"}

    def post(self, path, form):
        handler = Mock()
        handler.server.workspace = self.workspace
        handler.path = "/api/handoff/" + path
        handler.form.return_value = form
        handler.json.side_effect = lambda value: value
        return server.Handler.route(handler, "POST")

    def test_two_windows_merge_and_retries_do_not_lose_saved_work(self):
        original_file = self.canvas.state_file.read_bytes()
        old_nodes = self.workspace.snapshot()["nodes"]
        self.assertEqual([(n["handoffMarks"], n["handoffViews"]) for n in old_nodes], [([], {}), ([], {})])
        self.assertEqual(original_file, self.canvas.state_file.read_bytes())
        with ThreadPoolExecutor(max_workers=2) as pool:
            writes = [pool.submit(self.post, "mark", dict(self.owner, mark=m, previousMark=None))
                      for m in (self.question, self.dimension)]
            for write in writes:
                write.result()
        resolved = dict(self.question, status="confirmed", title="细白线为表面着色", note="右面可见")
        revision = dict(self.owner, mark=resolved, previousMark=self.question)
        first = self.post("mark", revision)
        self.assertEqual(self.post("mark", revision), first)
        self.assertCountEqual(first["handoffMarks"], [resolved, self.dimension])
        stale_delete = dict(self.owner, id="q1", remove=True, previousMark=self.question)
        with self.assertRaises(server.RequestError) as conflict:
            self.post("mark", stale_delete)
        self.assertEqual(conflict.exception.status, 409)
        delete = dict(stale_delete, previousMark=resolved)
        self.assertEqual(self.post("mark", delete)["handoffMarks"], [self.dimension])
        self.assertEqual(self.post("mark", delete)["handoffMarks"], [self.dimension])
        reloaded = server.Canvas(self.root, use_lock=False).snapshot()["nodes"]
        self.assertEqual(reloaded[0]["handoffMarks"], [])
        self.assertEqual(reloaded[1]["handoffMarks"], [self.dimension])

    def test_dimensions_require_explicit_values_and_valid_geometry(self):
        for changes in ({"x": True}, {"y": 1.1}, {"end": {"x": 0, "y": -1}}, {"value": float("nan")},
                        {"value": True}, {"value": "60"}, {"value": None}, {"axis": "other"},
                        {"axis": None, "value": -.1}, {"value": 0}, {"value": 0, "status": "pending"},
                        {"unit": "inch"}, {"view": []}, {"status": "maybe"}, {"title": " "},
                        {"id": ""}, {"kind": "question"}, {"note": 1}):
            with self.subTest(changes=changes), self.assertRaises(server.RequestError) as error:
                self.post("mark", dict(self.owner, mark=dict(self.dimension, **changes)))
            self.assertEqual(error.exception.status, 400)
        pending = dict(self.dimension, status="pending")
        del pending["value"]
        result = self.post("mark", dict(self.owner, mark=pending))
        self.assertNotIn("value", result["handoffMarks"][0])
        with self.assertRaises(server.RequestError) as error:
            self.post("mark", dict(self.owner, mark=dict(self.question, end={"x": 0, "y": 0})))
        self.assertEqual(error.exception.status, 400)
        zero = dict(self.dimension, title="装配间隙", value=0)
        del zero["axis"]
        self.assertEqual(self.post("mark", dict(self.owner, mark=zero))["handoffMarks"], [zero])

    def test_views_on_a_shared_sheet_edit_one_direction_at_a_time(self):
        front = dict(self.owner, view="front", frame=self.frame, previousFrame=None)
        self.assertEqual(self.post("view", front)["handoffViews"], {"front": self.frame})
        top = dict(self.frame, x=.6, evidence="inferred")
        self.post("view", dict(self.owner, view="top", frame=top))
        verified = dict(top, evidence="verified")
        self.post("view", dict(self.owner, view="top", frame=verified, previousFrame=top))
        with self.assertRaises(server.RequestError) as conflict:
            self.post("view", dict(self.owner, view="top", frame=None, previousFrame=top))
        self.assertEqual(conflict.exception.status, 409)
        invalid = [dict(front, view="bottom"), dict(front, frame=[]),
                   dict(front, frame=dict(self.frame, evidence="unknown")),
                   dict(front, frame=dict(self.frame, x=.8, w=.3))]
        for form in invalid:
            with self.subTest(form=form), self.assertRaises(server.RequestError) as error:
                self.post("view", form)
            self.assertEqual(error.exception.status, 400)
        delete = dict(front, frame=None, previousFrame=self.frame)
        for _ in range(2):
            self.assertEqual(self.post("view", delete)["handoffViews"], {"top": verified})
        reopened = server.Canvas(self.root, use_lock=False).snapshot()["nodes"]
        self.assertEqual(reopened[1]["handoffViews"], {"top": verified})
        self.assertEqual(reopened[0]["handoffViews"], {})

    def test_explicit_project_wins_when_another_tab_switches_to_a_same_named_node(self):
        active = self.workspace.create_project({"name": "第二工程"})
        other = self.workspace.canvas(active["projectId"])
        other.save(dict(other.state, nodes=[*self.nodes, {"id": "outside", "label": "C"}]))
        result = self.post("mark", dict(self.owner, mark=self.question))
        self.assertEqual((result["projectId"], result["nodeId"]), ("default", "B"))
        self.post("view", dict(self.owner, view="right", frame=self.frame))
        self.assertEqual(self.workspace.snapshot()["nodes"][1]["handoffMarks"], [])
        self.assertEqual(self.workspace.snapshot()["nodes"][1]["handoffViews"], {})
        for path, form, status in [
            ("mark", {"nodeId": "B", "mark": self.question}, 400),
            ("view", {"nodeId": "B", "view": "right", "frame": self.frame}, 400),
            ("mark", dict(self.owner, nodeId="outside", mark=self.question), 404),
            ("mark", dict(self.owner, mark=dict(self.question, sourceNodeId="outside")), 404),
            ("view", dict(self.owner, view="right", frame=dict(self.frame, sourceNodeId="outside")), 404),
        ]:
            with self.subTest(path=path, form=form), self.assertRaises(server.RequestError) as error:
                self.post(path, form)
            self.assertEqual(error.exception.status, status)
