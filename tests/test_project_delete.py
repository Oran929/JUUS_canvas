"""Project removal must survive restart without reviving the legacy root project."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server


class ProjectDeleteTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.reopen()
        status = patch.object(server, "provider_status", return_value={"available": False})
        status.start()
        self.addCleanup(status.stop)

    def reopen(self):
        workspace = server.Workspace(self.root, None)
        self.addCleanup(workspace.lock_file.close)
        return workspace

    def delete(self, **form):
        handler = Mock()
        handler.path = "/api/projects/delete"
        handler.server.workspace = self.workspace
        handler.form.return_value = form
        handler.json.side_effect = lambda state: state
        return server.Handler.route(handler, "POST")

    def test_delete_active_and_inactive_then_last_project(self):
        original = self.workspace.active()
        original.save(dict(original.state, nodes=[{"id": "A", "label": "A"}]))
        archived = original.state_file.read_bytes()
        second = self.workspace.create_project({"name": "二"})["projectId"]
        third = self.workspace.create_project({"name": "三"})["projectId"]
        snapshot = self.delete(projectId="default")
        self.assertEqual(snapshot["projectId"], third)
        self.assertEqual([p["id"] for p in snapshot["projects"]], [second, third])
        with self.assertRaisesRegex(server.RequestError, "已从画布删除"):
            original.set_reference_prompt({"referencePrompt": "在途修改"})
        self.assertEqual(original.state_file.read_bytes(), archived)
        self.assertEqual(self.delete(projectId=third)["projectId"], second)
        snapshot = self.delete(projectId=second)
        new_id = snapshot["projectId"]
        self.assertNotIn(new_id, {"default", second, third})
        self.assertEqual([p["id"] for p in snapshot["projects"]], [new_id])
        self.assertEqual(snapshot["nodes"], [])
        # Removing the original default cannot release the process-wide file lock.
        with self.assertRaisesRegex(RuntimeError, "另一个服务"):
            server.Workspace(self.root, None)
        self.workspace.lock_file.close()
        self.workspace = self.reopen()
        self.assertEqual(self.workspace.snapshot(), snapshot)
        for pid in ("default", second, third):
            with self.assertRaises(server.RequestError) as error:
                self.workspace.switch_project({"projectId": pid})
            self.assertEqual(error.exception.status, 404)
        with self.assertRaises(server.RequestError) as error:
            self.workspace.image_path("default/A")
        self.assertEqual(error.exception.status, 404)
        self.assertEqual(original.state_file.read_bytes(), archived)

    def test_busy_missing_and_failed_removal_leave_original_available(self):
        original = self.workspace.active()
        original.save(dict(original.state, turns=[{"id": "t", "status": "running"}]))
        for fields, status in [({}, 400), ({"projectId": []}, 400), ({"projectId": "unknown"}, 404),
                               ({"projectId": "default"}, 409)]:
            with self.subTest(fields=fields), self.assertRaises(server.RequestError) as error:
                self.delete(**fields)
            self.assertEqual(error.exception.status, status)
        original.save(dict(original.state, turns=[]))
        manifest = self.workspace.meta_file.read_bytes()
        with patch.object(self.workspace, "_save_meta", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.delete(projectId="default")
        self.assertIs(self.workspace.active(), original)
        self.assertFalse(original.removed)
        self.assertEqual(self.workspace.meta_file.read_bytes(), manifest)
        self.assertEqual(list(self.workspace.projects_dir.iterdir()), [])
