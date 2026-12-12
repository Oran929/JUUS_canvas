"""Exercise the installed launcher and local update feed in disposable directories."""
import base64
import hashlib
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener
from zipfile import ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
DISTRIBUTION = ROOT / "distribution"
sys.path.insert(0, str(DISTRIBUTION))
import canvas_update


PAYLOAD_FILES = {
    "server.py", "codex_provider.py", "agy_provider.py", "membership_cli.py",
    "variant_plan.py", "index.html", "studio.js", "board.js", "ambient.js",
    "board.css", "studio.css",
}
CANVAS_FEATURES = {
    "features/studio_skills.py",
    "features/sketch.py", "features/sketch_macos.js", "features/reference_sheet_macos.js",
    "assets/handoff.js", "assets/handoff.css", "assets/handoff-review.js",
    "assets/handoff-review.css", "assets/handoff-export.js",
    "assets/handoff-revision.js", "assets/handoff-revision.css",
    "features/handoff_files.py", "features/handoff_revision.py",
    "features/handoff_samples.py", "features/handoff_validation.py",
    "assets/handoff-samples.js", "assets/handoff-samples.css",
    "features/model_nodes.py", "assets/model-viewer.js", "assets/model-viewer.css",
    "assets/model-cards.js", "assets/model-cards.css", "assets/three-canvas.min.js",
    "features/workshop.py", "features/blender_scene.py", "features/print_handoff.py",
    "assets/blender-workshop.js", "assets/blender-workshop.css",
    "features/parametric.py", "features/model_designs.py", "assets/model-editor.js", "assets/model-editor.css",
}
BASE_VERSION = "1.1.0"
PROCESS_ENTRY = """
import sys
from pathlib import Path
distribution, bundled, support, *args = sys.argv[1:]
sys.path.insert(0, distribution)
import canvas_update
# Windows' embedded Python includes the original app directory in its ._pth.
sys.path.insert(0, bundled)
canvas_update.launch(Path(bundled), Path(support), args)
"""


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bundled = self.root / "bundled"
        self.support = self.root / "user support"
        self.feed = self.support / "更新源"
        self.bundled.mkdir()
        self.support.mkdir()
        for name in [*canvas_update.delivery_files(ROOT), "update-files.txt"]:
            target = self.bundled / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        (self.bundled / "VERSION").write_text(BASE_VERSION, encoding="utf-8")
        (self.bundled / "index.html").write_text(BASE_VERSION, encoding="utf-8")

    def publish(self, version, feed=None, files=None):
        source = self.root / ("source-" + version)
        shutil.copytree(self.bundled, source)
        (source / "index.html").write_text(version, encoding="utf-8")
        (source / "VERSION").write_text(version, encoding="utf-8")
        (source / "project.json").write_text("private project fixture", encoding="utf-8")
        for name, content in (files or {}).items():
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        subprocess.run(
            [sys.executable, "-B", str(DISTRIBUTION / "publish_update.py"),
             "--source", str(source), "--version", version, "--output", str(feed or self.feed)],
            cwd=self.root, timeout=15, check=True, capture_output=True, text=True,
        )

    def selected_version(self):
        payload = canvas_update.select_payload(self.bundled, self.support)
        return (payload / "index.html").read_text(encoding="utf-8")

    def test_loopback_server_listens_without_reverse_dns(self):
        with patch.object(sys, "path", [str(ROOT), *sys.path]):
            import server
        with patch.object(socket, "getfqdn", side_effect=AssertionError("unexpected reverse DNS")):
            listener = server.LocalHTTPServer(("127.0.0.1", 0), server.Handler)
        with listener:
            listener.timeout = 2
            listener.workspace = server.Workspace(self.support / "project", None)
            listener.identity = {"app": "Juu Studio Canvas", "instance": "loopback-test"}
            self.addCleanup(listener.workspace.lock_file.close)
            host, port = listener.server_address
            self.assertEqual((listener.server_name, listener.server_port), (host, port))
            client = HTTPConnection(host, port, timeout=2)
            self.addCleanup(client.close)
            client.request("GET", "/api/health")
            listener.handle_request()
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read()), listener.identity)

    def test_release_contains_only_core_and_listed_files_and_matches_manifest(self):
        self.assertEqual(set(canvas_update.CORE_FILES), PAYLOAD_FILES)
        self.publish("1.1.1")
        archive = self.feed / "canvas-1.1.1.zip"
        manifest = json.loads((self.feed / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["format"], 1)
        self.assertEqual(manifest["version"], "1.1.1")
        self.assertEqual(manifest["sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
        with ZipFile(archive) as release:
            self.assertCountEqual(release.namelist(), PAYLOAD_FILES | CANVAS_FEATURES)
            self.assertEqual(release.read("index.html"), b"1.1.1")

    def test_configured_feed_survives_disconnection_and_downgrade(self):
        mounted = self.root / "团队共享"
        (self.support / "update-source.txt").write_text(str(mounted) + "\n", encoding="utf-8")
        self.publish("1.10.0", mounted)
        self.assertEqual(self.selected_version(), "1.10.0")
        mounted.rename(self.root / "offline")
        self.assertEqual(self.selected_version(), "1.10.0")
        self.publish("1.9.0", mounted)
        self.assertEqual(self.selected_version(), "1.10.0")

    def test_listed_feature_and_public_asset_load_after_update(self):
        listed = CANVAS_FEATURES | {"features/card.py", "assets/themes/card.css"}
        css = ".card { padding: 1em; }"
        server = (self.bundled / "server.py").read_text(encoding="utf-8")
        # The newer server depends on a new module, including during the import check.
        self.publish("1.1.1", files={
            "update-files.txt": "\n".join(sorted(listed)),
            "features/card.py": "TITLE = 'Card'\n",
            "assets/themes/card.css": css,
            "assets/private.css": "/* unlisted */",
            "features/working_notes.py": "# unlisted",
            "server.py": "from features.card import TITLE\n" + server,
        })
        with ZipFile(self.feed / "canvas-1.1.1.zip") as release:
            self.assertCountEqual(release.namelist(), PAYLOAD_FILES | listed)
        with self.running_canvas(self.support / "工程数据") as get:
            self.assertEqual(get("/"), b"1.1.1")
            self.assertEqual(get("/assets/themes/card.css"), css.encode())
            with self.assertRaises(HTTPError) as missing:
                get("/assets/private.css")
            self.assertEqual(missing.exception.code, 404)

    def test_matching_digest_cannot_authorize_paths_outside_the_payload(self):
        self.publish("1.1.1")
        outside = self.root / "outside.txt"
        # Supply an out-of-bounds name at the archive metadata boundary, without
        # creating a writable entry. The release itself has a valid manifest digest.
        with ZipFile(self.feed / "canvas-1.1.1.zip") as release:
            entries = release.infolist()
        manifest = json.loads((self.feed / "latest.json").read_text(encoding="utf-8"))
        archive = self.feed / "canvas-1.1.1.zip"
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), manifest["sha256"])
        for invalid in (str(outside.resolve()), "assets/../../outside.txt"):
            with self.subTest(name=invalid):
                with patch.object(ZipFile, "infolist", return_value=entries + [ZipInfo(invalid)]):
                    with patch.object(ZipFile, "read", side_effect=AssertionError("unvalidated read")):
                        self.assertEqual(self.selected_version(), BASE_VERSION)
                self.assertFalse(outside.exists())

    def test_damaged_cached_version_is_repaired_from_its_original_feed(self):
        self.publish("1.1.1")
        cached = canvas_update.select_payload(self.bundled, self.support)
        self.assertNotEqual(cached, self.bundled)
        (cached / "index.html").write_bytes(b"partial local data")
        self.assertEqual(self.selected_version(), "1.1.1")
        self.feed.rename(self.root / "offline")
        self.assertEqual(self.selected_version(), "1.1.1")

    def test_isolated_launcher_imports_siblings_from_updated_directory(self):
        (self.bundled / "variant_plan.py").write_text(
            "from pathlib import Path\n"
            "VERSION = Path(__file__).with_name('index.html').read_text(encoding='utf-8')\n",
            encoding="utf-8",
        )
        (self.bundled / "server.py").write_text(
            "import sys\nfrom pathlib import Path\nimport variant_plan\n"
            "def main():\n    Path(sys.argv[1]).write_text(variant_plan.VERSION, encoding='utf-8')\n"
            "if __name__ == '__main__':\n    main()\n", encoding="utf-8",
        )
        self.publish("1.1.1")
        result = self.root / "imported-version"
        subprocess.run([sys.executable, "-I", "-B", "-c", PROCESS_ENTRY, str(DISTRIBUTION),
                        str(self.bundled), str(self.support), str(result)],
                       cwd=self.root, capture_output=True, timeout=15, check=True)
        self.assertEqual(result.read_text(encoding="utf-8"), "1.1.1")

    def test_corrupted_feed_keeps_bundled_then_last_good_version(self):
        self.publish("1.1.1")
        archive = self.feed / "canvas-1.1.1.zip"
        original_bytes = archive.read_bytes()
        archive.write_bytes(b"interrupted copy")
        self.assertEqual(self.selected_version(), BASE_VERSION)
        archive.write_bytes(original_bytes)
        self.assertEqual(self.selected_version(), "1.1.1")

        self.publish("1.1.2")
        manifest_path = self.feed / "latest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        invalid_archive = b"not a zip"
        (self.feed / "canvas-1.1.2.zip").write_bytes(invalid_archive)
        manifest["sha256"] = hashlib.sha256(invalid_archive).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(self.selected_version(), "1.1.1")
        for invalid in ("untagged", ["1", "1", "3"], None):
            with self.subTest(version=invalid):
                manifest_path.write_text(json.dumps(dict(manifest, version=invalid)), encoding="utf-8")
                self.assertEqual(self.selected_version(), "1.1.1")
        manifest_path.write_bytes(b"{")
        self.assertEqual(self.selected_version(), "1.1.1")

    @contextmanager
    def running_canvas(self, data):
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        command = [sys.executable, "-I", "-B", "-c", PROCESS_ENTRY, str(DISTRIBUTION),
                   str(self.bundled), str(self.support), "--blank", "--port", str(port),
                   "--data-dir", str(data)]
        process = subprocess.Popen(command, cwd=self.root, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
        opener = build_opener(ProxyHandler({}))

        def get(path):
            with opener.open(f"http://127.0.0.1:{port}{path}", timeout=2) as response:
                return response.read()

        try:
            deadline = time.monotonic() + 10
            while True:
                if process.poll() is not None:
                    self.fail("Canvas exited during startup: " + process.communicate()[0])
                try:
                    get("/api/health")
                    break
                except HTTPError:
                    raise
                except URLError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            yield get
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()

    def test_real_launch_switches_version_and_preserves_project(self):
        data = self.support / "工程数据"
        images = data / "images"
        images.mkdir(parents=True)
        image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADEl"
                                 "EQVR4nGP43+AAAARBAcAM0e2RAAAAAElFTkSuQmCC")
        (images / "sample.png").write_bytes(image)
        project = json.dumps({"project": "测试草图", "nodes": [
            {"id": "sample", "label": "A", "source": "上传原稿", "extension": ".png"}],
            "finalId": "sample", "tasks": [], "turns": []}, ensure_ascii=False).encode("utf-8")
        (data / "project.json").write_bytes(project)
        identity = {"app": "Juu Studio Canvas", "instance":
                    hashlib.sha256(str(data.resolve()).encode()).hexdigest()[:24]}

        def check_running(expected):
            with self.running_canvas(data) as get:
                self.assertEqual(json.loads(get("/api/health")), identity)
                self.assertEqual(get("/"), expected.encode())
                self.assertEqual(get("/images/default/sample"), image)
            self.assertEqual((data / "project.json").read_bytes(), project)
            self.assertEqual((images / "sample.png").read_bytes(), image)

        check_running(BASE_VERSION)
        workspace = (data / "workspace.json").read_bytes()
        self.publish("1.1.1")
        check_running("1.1.1")
        self.feed.rename(self.root / "offline")
        check_running("1.1.1")
        self.assertEqual((data / "workspace.json").read_bytes(), workspace)


if __name__ == "__main__":
    unittest.main()
