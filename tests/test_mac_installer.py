"""Check Mac package validation without starting Electron or requiring macOS."""
import json
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "distribution"))
import check_installer


class MacInstallerTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.app = root / "Juu Studio Canvas.app"
        self.resources = self.app / "Contents/Resources"
        self.shell = self.resources / "app"
        self.shell.mkdir(parents=True)
        self.source = root / "distribution/macos"
        (self.source / "electron").mkdir(parents=True)
        for folder in (self.source, self.resources):
            (folder / "Canvas.icns").write_bytes(b"icon")
        for folder in (self.source / "electron", self.shell):
            for name in ("main.js", "preload.js", "loading.html"):
                (folder / name).write_text(name, encoding="utf-8")
        (self.shell / "package.json").write_text(json.dumps({
            "version": "1.2.3", "main": "main.js",
        }), encoding="utf-8")
        (self.app / "Contents/Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "studio.juu.canvas", "CFBundleExecutable": "Juu Studio Canvas",
            "CFBundleShortVersionString": "1.2.3", "CFBundleIconFile": "Canvas.icns",
        }))
        source = patch.object(check_installer, "SOURCE", root)
        source.start()
        self.addCleanup(source.stop)

    @patch.object(check_installer.platform, "machine", return_value="arm64")
    @patch.object(check_installer.subprocess, "run")
    def test_universal_and_single_arch_runtimes(self, run, machine):
        for target in ("arm64", "x86_64", "universal"):
            with self.subTest(target=target):
                run.reset_mock()
                canvas, python = check_installer.check_mac_shell(self.app, "1.2.3", target)
                self.assertEqual(canvas, self.resources / "canvas")
                cpu = "arm64" if target == "universal" else target
                self.assertEqual(python, self.resources / f"runtime-{cpu}/bin/python3")
                archs = ["arm64", "x86_64"] if target == "universal" else [target]
                commands = [call.args[0] for call in run.call_args_list]
                for binary in ("Juu Studio Canvas", "Electron Framework", "Juu Studio Canvas Helper (Renderer)"):
                    checks = [args[2:] for args in commands if args[1].name == binary]
                    self.assertEqual(checks, [["-verify_arch", arch] for arch in archs])
                runtimes = {cmd[1] for cmd in commands if cmd[1].name == "python3"}
                self.assertEqual(runtimes, {self.resources / f"runtime-{arch}/bin/python3" for arch in archs})

    def test_rejects_wrong_desktop_entry(self):
        (self.shell / "package.json").write_text('{"main":"browser.js","version":"1.2.3"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "entry point"):
            check_installer.check_mac_shell(self.app, "1.2.3", "universal")

    def test_rejects_stale_preload(self):
        (self.shell / "preload.js").write_text("old", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "preload.js"):
            check_installer.check_mac_shell(self.app, "1.2.3", "arm64")


if __name__ == "__main__":
    unittest.main()
