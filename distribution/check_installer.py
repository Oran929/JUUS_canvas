"""Verify the desktop package and start its private server without opening a window."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener
import zipfile


SOURCE = Path(__file__).resolve().parents[1]
APP_NAME = "Juu Studio Canvas"


def check_mac_shell(app, version, arch):
    contents = app / "Contents"
    resources = contents / "Resources"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    expected = {"CFBundleIdentifier": "studio.juu.canvas", "CFBundleExecutable": APP_NAME,
                "CFBundleShortVersionString": version, "CFBundleIconFile": "Canvas.icns"}
    for key, value in expected.items():
        if info.get(key) != value:
            raise ValueError(f"Unexpected {key} in Mac installer")

    source = SOURCE / "distribution/macos"
    shell = resources / "app"
    manifest = json.loads((shell / "package.json").read_text(encoding="utf-8"))
    if manifest.get("main") != "main.js" or manifest.get("version") != version:
        raise ValueError("Incorrect Electron entry point or version")
    if (resources / "app.asar").exists() or not (shell / "main.js").is_file():
        raise ValueError("Missing or shadowed Electron entry point")
    for item in (source / "electron").iterdir():
        if item.suffix in {".js", ".html", ".css"} and item.read_bytes() != (shell / item.name).read_bytes():
            raise ValueError(f"Installer contains a stale {item.name}")
    if (source / "Canvas.icns").read_bytes() != (resources / "Canvas.icns").read_bytes():
        raise ValueError("Installer contains the wrong Mac icon")

    architectures = ("arm64", "x86_64") if arch == "universal" else (arch,)
    frameworks = contents / "Frameworks"
    renderer = f"{APP_NAME} Helper (Renderer)"
    for cpu in architectures:
        for binary in (contents / "MacOS" / APP_NAME,
                       frameworks / "Electron Framework.framework/Electron Framework",
                       frameworks / f"{renderer}.app/Contents/MacOS/{renderer}",
                       resources / f"runtime-{cpu}/bin/python3"):
            subprocess.run(["lipo", binary, "-verify_arch", cpu], check=True)
    cpu = platform.machine() if arch == "universal" else arch
    return resources / "canvas", resources / f"runtime-{cpu}/bin/python3"


def check(package, repo, root, arch="universal"):
    version = (SOURCE / "VERSION").read_text(encoding="ascii").strip()
    if os.name == "nt":
        with zipfile.ZipFile(package) as archive:
            archive.extractall(root)
        canvas = root / "app"
        python = root / "runtime/python.exe"
        imports = ("import github_feed, server, ssl; from PIL import Image, _imaging, _webp; "
                   "assert ssl.create_default_context().get_ca_certs()")
        subprocess.run([python, "-B", "-c", imports],
                       cwd=root, check=True)
    elif sys.platform == "darwin":
        subprocess.run(["ditto", "-x", "-k", package, root], check=True)
        app = root / f"{APP_NAME}.app"
        subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        canvas, python = check_mac_shell(app, version, arch)
    else:
        raise ValueError("Use a native macOS or Windows runner to verify the installer")

    config = canvas / "github-repo.txt"
    actual = config.read_text(encoding="ascii").strip() if config.exists() else None
    if actual != repo:
        raise ValueError("Installer points to the wrong GitHub repository")
    if (canvas / "VERSION").read_text(encoding="ascii").strip() != version:
        raise ValueError("Installer contains the wrong version")
    # The release under test is still private. Select an empty local update feed.
    support = root / "test support"
    feed = support / "empty-feed"
    feed.mkdir(parents=True)
    (support / "update-source.txt").write_text(str(feed), encoding="utf-8")
    data = support / "project"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    args = [python, "-B", canvas / "canvas_update.py", "--blank", "--port", str(port),
            "--data-dir", data]
    opener = build_opener(ProxyHandler({}))
    base = f"http://127.0.0.1:{port}/"
    with subprocess.Popen(args, cwd=root) as process:
        try:
            end = time.monotonic() + 25
            while process.poll() is None and time.monotonic() < end:
                try:
                    with opener.open(base + "api/health", timeout=2) as response:
                        health = json.load(response)
                    break
                except URLError:
                    time.sleep(0.1)
            else:
                raise RuntimeError(f"Packaged server did not start (exit {process.poll()})")
            expected = hashlib.sha256(str(data.resolve()).encode()).hexdigest()[:24]
            if health != {"app": APP_NAME, "instance": expected}:
                raise ValueError("Unexpected canvas server identity")
            with opener.open(base, timeout=3) as response:
                if response.read() != (canvas / "index.html").read_bytes():
                    raise ValueError("Packaged home page did not match the response")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("repository", nargs="?", help="Expected OWNER/REPO. Omit for a build without GitHub updates.")
    parser.add_argument("--arch", choices=("universal", "arm64", "x86_64"), default="universal",
                        help="Expected Mac package architecture (default: universal)")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        check(options.package.resolve(), options.repository, Path(temp).resolve(), options.arch)
