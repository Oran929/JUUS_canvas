"""The desktop quit check is read-only and covers background projects."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import server


class ActivityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = server.Workspace(Path(folder.name), None)
        self.addCleanup(self.workspace.lock_file.close)
        self.handler = server.Handler.__new__(server.Handler)
        self.handler.server = SimpleNamespace(workspace=self.workspace, server_port=18766)
        self.handler.headers = {"Host": "127.0.0.1:18766"}
        self.handler.command = "GET"
        self.handler.path = "/api/activity"
        self.handler.json = lambda payload: payload

    def activity(self):
        return self.handler.route(self.handler.command)

    def test_counts_running_turns_even_after_switching_projects(self):
        self.assertEqual(self.activity(), {"running": 0})
        background = self.workspace.active()
        with patch.object(server, "provider_status", return_value={"available": False}):
            self.workspace.create_project({"name": "二"})
        current = self.workspace.active()
        background.save(dict(background.state, turns=[
            {"id": "a", "status": "running", "variants": [{"status": "running"}]},
            {"id": "b", "status": "running"},
            {"id": "c", "status": "error"},
        ]))
        current.save(dict(current.state, turns=[{"id": "d", "status": "running"}]))
        self.assertEqual(self.activity(), {"running": 3})
        current.finish_turn({"id": "d"}, "ok", None)
        self.assertEqual(self.activity(), {"running": 2})

    def test_does_not_open_projects_or_probe_ai_clients(self):
        with patch.object(self.workspace, "canvas", side_effect=AssertionError("opened a project")), \
                patch.object(server, "provider_status", side_effect=AssertionError("probed an AI client")):
            self.assertEqual(self.activity(), {"running": 0})

    def test_only_local_get_is_allowed(self):
        self.handler.command = "POST"
        with self.assertRaises(server.RequestError) as error:
            self.activity()
        self.assertEqual(error.exception.status, 404)
        self.handler.command = "GET"
        self.handler.headers["Origin"] = "https://example.com"
        with self.assertRaises(server.RequestError) as error:
            self.activity()
        self.assertEqual(error.exception.status, 403)
