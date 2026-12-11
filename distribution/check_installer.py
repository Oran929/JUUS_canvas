"""Start the extracted installer on its native OS, without registering a protocol."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener
import zipfile


def check(package, repo, root):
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
        app = root / "Juu Studio Canvas.app"
        subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        resources = app / "Contents/Resources"
        canvas = resources / "canvas"
        python = resources / f"runtime-{platform.machine()}/bin/python3"
        for arch in ("arm64", "x86_64"):
            subprocess.run(["lipo", resources / f"runtime-{arch}/bin/python3", "-verify_arch", arch],
                           check=True)
    else:
        raise ValueError("Use a native macOS or Windows runner to verify the installer")

    if (canvas / "github-repo.txt").read_text(encoding="ascii").strip() != repo:
        raise ValueError("Installer points to the wrong GitHub repository")
    version = (Path(__file__).resolve().parents[1] / "VERSION").read_text(encoding="ascii").strip()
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
            if health != {"app": "Juu Studio Canvas", "instance": expected}:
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
    parser.add_argument("repository")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        check(options.package.resolve(), options.repository, Path(temp).resolve())
