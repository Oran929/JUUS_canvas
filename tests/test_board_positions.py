"""A manual layout belongs to individual image nodes in one project."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import server


class BoardPositionTests(unittest.TestCase):
    def test_move_after_project_switch_targets_only_the_named_version_and_survives_restart(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        with patch.object(server, "provider_status", return_value={}):
            root = Path(temporary.name)
            workspace = server.Workspace(root, None)
            self.addCleanup(workspace.lock_file.close)
            project = workspace.active()
            nodes = [{"id": "A", "label": "A"},
                     {"id": "B", "label": "B", "parentId": "A", "generationPrompt": "蓝色"}]
            project.save(dict(project.state, nodes=nodes))
            workspace.create_project({"name": "第二工程"})
            other = workspace.active()
            other.save(dict(other.state, nodes=nodes))

            handler = Mock()
            handler.server.workspace = workspace
            handler.path = "/api/nodes/position"
            handler.json.side_effect = lambda response: response
            position = {"x": -122.5, "y": 48}
            form = {"projectId": project.project_id, "nodeId": "B", "position": position}
            handler.form.return_value = form
            self.assertEqual(server.Handler.route(handler, "POST"), form)
            self.assertEqual(other.state["nodes"], nodes)
            reopened = server.Canvas(root, use_lock=False).snapshot()
            self.assertNotIn("boardPosition", reopened["nodes"][0])
            self.assertEqual(reopened["nodes"][1]["boardPosition"], position)
            self.assertEqual(reopened["nodes"][1]["generationPrompt"], "蓝色")
            self.assertEqual(reopened["nodes"][1]["parentId"], "A")

            for invalid in [dict(form, nodeId="missing"), {"nodeId": "A", "position": position},
                            dict(form, position={"x": float("nan"), "y": 0}), dict(form, position={"x": True})]:
                handler.form.return_value = invalid
                with self.subTest(invalid=invalid), self.assertRaises(server.RequestError):
                    server.Handler.route(handler, "POST")
            self.assertEqual(project.node("B")["boardPosition"], position)
