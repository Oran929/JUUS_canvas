"""GitHub release fixtures use synthetic HTTP responses and disposable installations."""
import hashlib
import io
import json
import socket
import sys
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler
from urllib.response import addinfourl
from zipfile import ZipFile


DISTRIBUTION = Path(__file__).resolve().parents[1] / "distribution"
sys.path.insert(0, str(DISTRIBUTION))
import canvas_update
import github_feed


REPO = "Oran929/JUUS_canvas"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
BASE_VERSION = "1.2.0"


def asset_url(version):
    return f"https://github.com/{REPO}/releases/download/v{version}/canvas-{version}.zip"


def core_files(version):
    files = {name: b"# test fixture\n" for name in canvas_update.CORE_FILES}
    files.update({"server.py": b"def main():\n    pass\n", "index.html": version.encode()})
    return files


def archive_for(version):
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        for name, content in core_files(version).items():
            archive.writestr(name, content)
    return data.getvalue()


def release_for(version, data):
    return {
        "tag_name": "v" + version, "draft": False, "prerelease": False,
        "html_url": f"https://github.com/{REPO}/releases/tag/v{version}",
        "assets": [{"name": f"canvas-{version}.zip", "state": "uploaded", "size": len(data),
                    "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                    "browser_download_url": asset_url(version)}],
    }


class GitHubUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bundled = self.root / "app"
        self.support = self.root / "support"
        self.bundled.mkdir()
        self.support.mkdir()
        for name, content in core_files(BASE_VERSION).items():
            (self.bundled / name).write_bytes(content)
        (self.bundled / "VERSION").write_text(BASE_VERSION, encoding="ascii")
        self.config = self.bundled / "github-repo.txt"
        self.config.write_text(REPO + "\n", encoding="ascii")
        for target, method in ((socket.socket, "connect"), (socket, "getaddrinfo")):
            guard = patch.object(target, method, side_effect=AssertionError("real network use"))
            guard.start()
            self.addCleanup(guard.stop)

    def selected(self):
        payload = canvas_update.select_payload(self.bundled, self.support)
        return (payload / "index.html").read_text(encoding="ascii")

    def downloads(self, responses):
        def respond(url, limit, accept):
            self.assertIn(url, responses)
            response = responses[url]
            if isinstance(response, Exception):
                raise response
            self.assertLessEqual(len(response), limit)
            return response
        return patch.object(github_feed, "download", side_effect=respond)

    def test_valid_release_uses_repository_tag_asset_and_digest(self):
        version = "1.2.1"
        data = archive_for(version)
        release = release_for(version, data)
        self.assertEqual(github_feed.validate_repo(REPO).lower(), REPO.lower())
        with self.downloads({API: json.dumps(release).encode(), asset_url(version): data}) as requests:
            self.assertEqual(github_feed.latest(REPO), {
                "format": 1, "version": version, "sha256": hashlib.sha256(data).hexdigest(),
            })
            self.assertEqual(self.selected(), version)
        self.assertEqual([call.args[0] for call in requests.call_args_list], [API, API, asset_url(version)])

    def test_invalid_release_metadata_keeps_installed_version(self):
        version = "1.2.1"
        data = archive_for(version)
        invalid_assets = {
            "wrong repository": {"browser_download_url": asset_url(version).replace(REPO, "other/project")},
            "different download tag": {"browser_download_url": asset_url(version).replace("/v1.2.1/", "/v1.2.2/")},
            "unexpected asset name": {"name": "canvas-1.2.2.zip"},
            "missing checksum": {"digest": None},
            "incomplete upload": {"state": "open"},
            "empty asset": {"size": 0},
            "oversized asset": {"size": canvas_update.MAX_PACKAGE + 1},
        }
        for reason, change in invalid_assets.items():
            with self.subTest(reason=reason):
                metadata = release_for(version, data)
                metadata["assets"][0].update(change)
                with self.downloads({API: json.dumps(metadata).encode()}):
                    self.assertEqual(self.selected(), BASE_VERSION)

        for change in ({"draft": True}, {"prerelease": True}, {"tag_name": "preview"}, {"assets": []}):
            with self.subTest(release=change):
                metadata = dict(release_for(version, data), **change)
                with self.downloads({API: json.dumps(metadata).encode()}):
                    self.assertEqual(self.selected(), BASE_VERSION)

    def test_invalid_repository_configuration_preserves_bundled_version(self):
        for repo in ("", "https://github.com/" + REPO, REPO + "/more"):
            with self.subTest(setting=repo), self.downloads({}) as requests:
                self.config.write_text(repo, encoding="ascii")
                self.assertEqual(self.selected(), BASE_VERSION)
                requests.assert_not_called()

    def test_unpublished_offline_and_corrupted_download_keep_last_good(self):
        data = archive_for("1.2.1")
        with self.downloads({API: json.dumps(release_for("1.2.1", data)).encode(),
                             asset_url("1.2.1"): data}):
            self.assertEqual(self.selected(), "1.2.1")
        unpublished = HTTPError(API, 404, "Not Found", {}, None)
        for failure in (unpublished, URLError("offline")):
            with self.subTest(error=str(failure)), self.downloads({API: failure}):
                self.assertEqual(self.selected(), "1.2.1")
        expected = archive_for("1.2.2")
        with self.downloads({API: json.dumps(release_for("1.2.2", expected)).encode(),
                             asset_url("1.2.2"): b"incomplete"}):
            self.assertEqual(self.selected(), "1.2.1")

    def local_feed(self, directory, version):
        directory.mkdir()
        data = archive_for(version)
        (directory / f"canvas-{version}.zip").write_bytes(data)
        (directory / "latest.json").write_text(json.dumps({
            "format": 1, "version": version, "sha256": hashlib.sha256(data).hexdigest(),
        }), encoding="ascii")

    def test_user_folder_overrides_github_and_local_default_still_works(self):
        chosen = self.root / "shared"
        self.local_feed(chosen, "1.2.1")
        self.local_feed(self.support / "更新源", "1.2.2")
        override = self.support / "update-source.txt"
        override.write_text(str(chosen) + "\n", encoding="utf-8")
        with self.downloads({}) as requests:
            self.assertEqual(self.selected(), "1.2.1")
            self.config.unlink()
            override.unlink()
            self.assertEqual(self.selected(), "1.2.2")
            requests.assert_not_called()

    def https_transport(self, routes, visited):
        def open_https(handler, request):
            url = request.full_url
            visited.append(url)
            self.assertIn(url, routes)
            code, headers, data = routes[url]
            message = Message()
            for key, value in headers.items():
                message[key] = value
            response = addinfourl(io.BytesIO(data), message, url, code)
            response.msg = "Found" if code == 302 else "OK"
            return response
        return patch.object(HTTPSHandler, "https_open", open_https)

    def test_github_release_redirects_only_reach_trusted_https_hosts(self):
        version = "1.2.1"
        url = asset_url(version)
        trusted = "https://release-assets.githubusercontent.com/example/asset"
        visited = []
        routes = {url: (302, {"Location": trusted}, b""), trusted: (200, {}, b"package")}
        with self.https_transport(routes, visited):
            self.assertEqual(github_feed.package(REPO, version, 10), b"package")
        self.assertEqual(visited, [url, trusted])

        data = archive_for(version)
        release = json.dumps(release_for(version, data)).encode()
        routes = {API: (200, {}, release), url: (302, {"Location": "https://example.invalid/asset"}, b"")}
        visited = []
        with self.https_transport(routes, visited):
            self.assertEqual(self.selected(), BASE_VERSION)
        self.assertEqual(visited, [API, url])

    def test_download_honors_limit_with_or_without_length_header(self):
        version = "1.2.1"
        url = asset_url(version)
        for headers in ({"Content-Length": "11"}, {}):
            with self.subTest(headers=headers):
                visited = []
                with self.https_transport({url: (200, headers, b"x" * 11)}, visited):
                    with self.assertRaises((OSError, ValueError, RuntimeError)):
                        github_feed.package(REPO, version, 10)
                self.assertEqual(visited, [url])


if __name__ == "__main__":
    unittest.main()
