"""Build the macOS app ZIP with native Apple Silicon and Intel runtimes.

Run on macOS with Xcode Command Line Tools and uv. If present, pass unpacked
python-build-standalone 3.12.14 install-only trees via --arm64 and --x86-64.
"""
import argparse
import hashlib
import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

from canvas_update import delivery_files
from github_feed import validate_repo


SOURCE = Path(__file__).resolve().parents[1]
APP_NAME = "Juu Studio Canvas"
VERSION = (SOURCE / "VERSION").read_text(encoding="ascii").strip()
PYTHON_VERSION = "3.12.14"
RUNTIME_PACKAGE_SHA256 = "91f93b2d6bb3d2f04a3d0bd1081afce7dea576d85bd02a9ee3d7d405bcd3c2fc"


def run(*args):
    subprocess.run([str(arg) for arg in args], check=True)


def copy_packaged_runtimes(package, resources, staging):
    # Only reuse runtime directories from the verified 1.0 release.
    archive = staging / "runtime-package.zip"
    shutil.copyfile(package, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != RUNTIME_PACKAGE_SHA256:
        raise ValueError("Unexpected macOS runtime package SHA-256")
    extracted = staging / "previous"
    run("ditto", "-x", "-k", archive, extracted)
    previous = extracted / f"{APP_NAME}.app/Contents/Resources"
    for arch in ("arm64", "x86_64"):
        runtime = f"runtime-{arch}"
        run("lipo", previous / runtime / "bin/python3", "-verify_arch", arch)
        shutil.move(previous / runtime, resources / runtime)


def install_runtime(resources, arch, source, staging):
    uv_arch = "aarch64" if arch == "arm64" else arch
    target = f"cpython-{PYTHON_VERSION}-macos-{uv_arch}-none"
    if source is None:
        managed = Path.home() / ".local/share/uv/python" / target
        if managed.is_dir():
            source = managed
        else:
            downloads = staging / "download"
            run("uv", "python", "install", target, "--no-config", "--no-bin", "--no-cache",
                "--install-dir", downloads)
            source = downloads / target
    interpreter = source / "bin/python3.12"
    run("lipo", interpreter, "-verify_arch", arch)
    destination = resources / f"runtime-{arch}"
    (destination / "bin").mkdir(parents=True)
    shutil.copyfile(interpreter, destination / "bin/python3")
    (destination / "bin/python3").chmod(0o755)
    # The standalone interpreter statically links the standard extension modules
    # used by the app. GUI, build-time and third-party modules are unnecessary.
    ignored = shutil.ignore_patterns("__pycache__", "*.pyc", "site-packages", "lib-dynload",
                                     "test", "tests", "config-*", "ensurepip", "tkinter", "idlelib",
                                     "turtledemo")
    shutil.copytree(source / "lib/python3.12", destination / "lib/python3.12", ignore=ignored)
    # A lib-dynload directory lets CPython locate its execution prefix on relocation.
    (destination / "lib/python3.12/lib-dynload").mkdir()


def build(args, staging):
    app = staging / f"{APP_NAME}.app"
    contents = app / "Contents"
    binaries = contents / "MacOS"
    resources = contents / "Resources"
    canvas = resources / "canvas"
    binaries.mkdir(parents=True)
    canvas.mkdir(parents=True)
    for filename in (*delivery_files(SOURCE), "VERSION"):
        destination = canvas / filename
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE / filename, destination)
    for module in ("canvas_update.py", "github_feed.py"):
        shutil.copyfile(SOURCE / "distribution" / module, canvas / module)
    if args.github_repo:
        (canvas / "github-repo.txt").write_text(args.github_repo + "\n", encoding="ascii")
    if args.runtime_package:
        copy_packaged_runtimes(args.runtime_package, resources, staging)
    else:
        for arch, runtime in [("arm64", args.arm64), ("x86_64", args.x86_64)]:
            install_runtime(resources, arch, runtime, staging)
    run("xcrun", "clang", "-arch", "arm64", "-arch", "x86_64", "-mmacosx-version-min=11.0",
        "-fobjc-arc", "-Os", "-Wall", "-Wextra", "-Wno-unused-parameter",
        "-framework", "AppKit", SOURCE / "distribution/macos/Launcher.m", "-o", binaries / "Canvas")
    info = {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleExecutable": "Canvas",
        "CFBundleIdentifier": "studio.juu.canvas",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleURLTypes": [{"CFBundleURLName": "studio.juu.canvas.open",
                              "CFBundleTypeRole": "Viewer", "CFBundleURLSchemes": ["juustudio-canvas"]}],
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
    }
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(info, handle)
    run("codesign", "--force", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)
    output = SOURCE / "dist/downloads/Juu-Studio-Canvas-macOS.zip"
    output.parent.mkdir(parents=True, exist_ok=True)
    # Building next to the destination keeps publication atomic across volumes.
    with tempfile.TemporaryDirectory(dir=output.parent) as release:
        draft = Path(release) / output.name
        run("ditto", "-c", "-k", "--keepParent", "--norsrc", "--noextattr", app, draft)
        with ZipFile(draft) as package:
            if package.testzip():
                raise ValueError("macOS installation archive failed CRC verification")
        os.replace(draft, output)
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm64", type=Path)
    parser.add_argument("--x86-64", type=Path)
    parser.add_argument("--github-repo", type=validate_repo, metavar="OWNER/REPO",
                        help="Check this GitHub repository for canvas updates")
    parser.add_argument("--runtime-package", type=Path, help="Reuse the runtimes from the verified 1.0 macOS ZIP")
    args = parser.parse_args()
    if args.runtime_package and (args.arm64 or args.x86_64):
        parser.error("--runtime-package cannot be combined with --arm64 or --x86-64")
    with tempfile.TemporaryDirectory() as directory:
        build(args, Path(directory))
