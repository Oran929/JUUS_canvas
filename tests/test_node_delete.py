"""Deleting a version splices only that card out of the visible design tree."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

import server

if __package__:
    from .test_prompt_nodes import png
else:
    from test_prompt_nodes import png


class NodeDeleteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = server.Workspace(self.root, None)
        self.addCleanup(self.workspace.lock_file.close)
        self.canvas = self.workspace.active()
        for mocked in (patch.object(server, "provider_status", return_value={"available": True}),
                       patch.object(server.threading.Thread, "start")):
            mocked.start()
            self.addCleanup(mocked.stop)

    def delete(self, node_id):
        handler = Mock()
        handler.path = "/api/nodes/delete"
        handler.server.workspace = self.workspace
        handler.form.return_value = {"projectId": self.canvas.project_id, "nodeId": node_id}
        handler.json.side_effect = lambda response: response
        return server.Handler.route(handler, "POST")

    def start_turn(self, base_id):
        return self.canvas.chat({"id": str(uuid.uuid4()), "agent": "Codex", "mode": "image",
                                 "text": "出一个新方向", "baseId": base_id})

    def result(self, base_id, red):
        turn = self.start_turn(base_id)
        self.canvas.finish_turn(turn, "已出图", (png(red), ".png", {"generationPrompt": f"提示词 {red}"}))
        return self.canvas.state["turns"][-1]["resultId"]

    def test_splice_three_children_preserves_their_work_and_project_on_reload(self):
        base = self.canvas.add_upload(png(1), "image/png")["id"]
        collage = self.result(base, 2)
        children = [self.result(collage, red) for red in (3, 4, 5)]
        detail = self.result(children[0], 6)
        position = {"x": -40, "y": 128}
        self.canvas.set_node_position({"projectId": self.canvas.project_id, "nodeId": children[0],
                                       "position": position})
        self.canvas.final({"nodeId": collage})
        original = self.canvas.snapshot()
        other = self.workspace.create_project({"name": "另一个项目"})["projectId"]

        self.assertEqual(self.delete(collage), {"projectId": self.canvas.project_id,
                                               "nodeId": collage, "parentId": base})
        self.assertEqual(self.workspace.snapshot()["projectId"], other)
        self.assertEqual(self.workspace.snapshot()["nodes"], [])
        expected = [dict(n, parentId=base) if n["id"] in children else n
                    for n in original["nodes"] if n["id"] != collage]
        reopened = server.Canvas(self.root, use_lock=False)
        state = reopened.snapshot()
        self.assertEqual(state["nodes"], expected)
        self.assertIsNone(state["finalId"])
        self.assertEqual(state["turns"], original["turns"])
        self.assertEqual(state["tasks"], original["tasks"])
        self.assertEqual(reopened.image_path(collage).read_bytes(), png(2))
        self.assertEqual(self.delete(collage)["parentId"], base)

        self.canvas.final({"nodeId": detail})
        self.delete(base)
        self.assertIsNone(self.canvas.snapshot()["deletedNodes"][collage]["parentId"])
        self.assertTrue(all(self.canvas.node(n)["parentId"] is None for n in children))
        self.assertEqual(self.canvas.node(detail)["parentId"], children[0])
        self.delete(children[2])
        self.assertEqual(self.canvas.snapshot()["finalId"], detail)

    def test_in_flight_results_keep_the_input_but_join_the_surviving_parent(self):
        base = self.canvas.add_upload(png(1), "image/png")["id"]
        collage = self.result(base, 2)
        earlier = self.result(collage, 3)
        turn = self.start_turn(collage)
        task = self.canvas.create({"baseId": collage, "instruction": "再出一款", "agent": "Antigravity"})
        self.delete(collage)
        self.assertEqual(self.canvas.chat(turn)["id"], turn["id"])
        with self.assertRaises(server.RequestError):
            self.start_turn(collage)

        folder = self.root / "in-flight-turn"
        folder.mkdir()
        _, attachments = self.canvas.prepare_turn(turn, folder)
        self.assertEqual([p.read_bytes() for p in attachments], [png(2)])
        self.canvas.finish_turn(turn, "已出图", (png(4), ".png", {}))
        Path(task["outputPath"]).write_bytes(png(5))
        state = self.canvas.snapshot()
        self.assertEqual([n["label"] for n in state["nodes"]], ["A", "A2", "A3", "A4"])
        self.assertEqual([n["parentId"] for n in state["nodes"]], [None, base, base, base])
        self.assertEqual(state["nodes"][1]["id"], earlier)
        self.assertEqual(state["turns"][-1]["baseId"], collage)
        self.assertEqual(self.canvas.task(task["id"])["baseId"], collage)
        next_version = self.canvas.node(self.result(earlier, 6))
        self.assertEqual((next_version["parentId"], next_version["label"]), (earlier, "A5"))
