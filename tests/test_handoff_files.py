"""Exercise model attachments through the local canvas HTTP service."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import quote

import server
from features import handoff_files


class HandoffFilesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = server.Workspace(Path(temporary.name), None)
        self.addCleanup(self.workspace.lock_file.close)
        listener = server.LocalHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(listener.server_close)
        listener.workspace = self.workspace
        self.address = listener.server_address
        thread = Thread(target=listener.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(listener.shutdown)

    def request(self, method, path, body=None, headers=None):
        client = HTTPConnection(*self.address, timeout=5)
        try:
            client.request(method, path, body=body, headers=headers or {})
            response = client.getresponse()
            return response.status, response.headers, response.read()
        finally:
            client.close()

    def upload(self, name, data, project="default"):
        url = "/api/handoff/models"
        if project is not None:
            url += "?projectId=" + quote(project, safe="")
        status, _, content = self.request("POST", url, data, {
            "Content-Type": "application/octet-stream", "X-Model-Name": quote(name, safe=""),
        })
        return status, json.loads(content)

    def download(self, file_id, project="default"):
        return self.request("GET", f"/api/handoff/models/{project}/{file_id}")

    def test_upload_download_and_concurrent_retries_preserve_bytes_and_name(self):
        name, data = "赛富豪 B2-v003.STL", b"first model\x00\xfe\xff\r\n"
        digest = hashlib.sha256(data).hexdigest()
        expected = dict(id=digest, sha256=digest, name=name, size=len(data))
        with ThreadPoolExecutor(max_workers=3) as pool:
            uploads = [pool.submit(self.upload, name, data) for _ in range(3)]
            for upload in uploads:
                self.assertEqual(upload.result(), (201, expected))
        self.assertEqual(self.upload("renamed.stl", data), (201, expected))
        status, headers, downloaded = self.download(digest)
        self.assertEqual((status, downloaded), (200, data))
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertEqual(headers["Content-Disposition"], "attachment; filename*=UTF-8''" + quote(name))
        self.assertEqual(int(headers["Content-Length"]), len(data))
        store = self.workspace.active().directory / "handoff-models"
        self.assertEqual([entry.name for entry in store.iterdir()], [digest])
        self.assertEqual(json.loads((store / digest / "info.json").read_text()), expected)
        self.assertEqual((store / digest / "model").read_bytes(), data)

    def test_reject_bad_filename_extension_and_size_without_creating_files(self):
        for name in ("", "B2.txt", "../B2.stl", "sub\\B2.stl", "sub/B2.stl", "B2\r\n.stp",
                     "a" * 197 + ".stl"):
            with self.subTest(name=name):
                self.assertEqual(self.upload(name, b"data")[0], 400)
        self.assertEqual(self.upload("B2.stl", b"")[0], 400)
        with patch.object(handoff_files, "MAX_MODEL_SIZE", 4):
            self.assertEqual(self.upload("B2.stl", b"12345")[0], 413)
        self.assertFalse((self.workspace.active().directory / "handoff-models").exists())

    def test_downloads_and_deduplication_are_project_scoped(self):
        other = self.workspace.create_project({"name": "工程乙"})["projectId"]
        payload = b"same model data"
        status, first = self.upload("original.blend", payload)
        self.assertEqual(status, 201)
        self.assertEqual(self.download(first["id"], other)[0], 404)
        self.assertEqual(self.download(first["id"])[0], 200)
        self.assertEqual(self.upload("no-owner.step", payload, project=None)[0], 400)
        self.assertEqual(self.upload("no-project.step", payload, project="missing")[0], 404)
        status, second = self.upload("another.blend", payload, project=other)
        self.assertEqual(status, 201)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["name"], "another.blend")
        for project, info in (("default", first), (other, second)):
            status, headers, data = self.download(info["id"], project)
            self.assertEqual((status, data), (200, payload))
            self.assertEqual(headers["Content-Disposition"], "attachment; filename*=UTF-8''" + info["name"])

    def test_missing_or_corrupt_attachments_never_download_as_models(self):
        self.assertEqual(self.download("0" * 64)[0], 404)
        self.assertEqual(self.download("invalid-id")[0], 404)
        data = b"original model"
        status, info = self.upload("B2-v002.glb", data)
        self.assertEqual(status, 201)
        folder = self.workspace.active().directory / "handoff-models" / info["id"]
        metadata, content = folder / "info.json", folder / "model"
        content.write_bytes(b"X" * len(data))
        self.assertEqual(self.download(info["id"])[0], 409)
        content.write_bytes(data)
        for invalid in ([], {}, {**info, "name": "B2.txt"}, {**info, "size": len(data) + 1}):
            with self.subTest(metadata=invalid):
                metadata.write_text(json.dumps(invalid))
                self.assertEqual(self.download(info["id"])[0], 404)
        metadata.unlink()
        self.assertEqual(self.download(info["id"])[0], 404)
        metadata.write_text(json.dumps(info))
        content.unlink()
        self.assertEqual(self.download(info["id"])[0], 404)
