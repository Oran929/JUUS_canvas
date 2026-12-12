"""Build a macOS Electron app ZIP for Apple Silicon, Intel or both.

Run on macOS with Xcode Command Line Tools. Electron is read from the npm
Electron cache or downloaded from GitHub. Missing Python runtimes use uv.
"""
import argparse
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

from canvas_update import delivery_files
from github_feed import validate_repo


SOURCE = Path(__file__).resolve().parents[1]
MACOS = SOURCE / "distribution/macos"
APP_NAME = "Juu Studio Canvas"
APP_ID = "studio.juu.canvas"
VERSION = (SOURCE / "VERSION").read_text(encoding="ascii").strip()
PYTHON_VERSION = "3.12.14"
RUNTIME_PACKAGE_SHA256 = "91f93b2d6bb3d2f04a3d0bd1081afce7dea576d85bd02a9ee3d7d405bcd3c2fc"
# Pinned from the matching electron npm package's checksums.json. Always
# verify local files too, before asking ditto to restore framework symlinks.
ELECTRON_VERSION = "45.3.1"
ELECTRON_SHA256 = {
    "arm64": "ed40f8473a3c62a7c0463bd42f6724ccb8d5919cfdc64e0d9f65f61bdb3fe4d2",
    "x86_64": "68f7ff8aa374630f27403ce792d1956ae401690a95beff655a4e399ccc5d859b",
}


def run(*args):
    subprocess.run([str(arg) for arg in args], check=True)


def extract_electron(arch, supplied, staging):
    cpu = "x64" if arch == "x86_64" else arch
    name = f"electron-v{ELECTRON_VERSION}-darwin-{cpu}.zip"
    cache = Path.home() / "Library/Caches/electron"
    source = supplied or next(cache.glob(f"*/{name}"), None)
    archive = staging / name
    if source:
        shutil.copyfile(source, archive)
    else:
        url = f"https://github.com/electron/electron/releases/download/v{ELECTRON_VERSION}/{name}"
        with urlopen(url, timeout=120) as response, archive.open("wb") as target:
            shutil.copyfileobj(response, target)
    digest = hashlib.sha256()
    with archive.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != ELECTRON_SHA256[arch]:
        raise ValueError(f"Unexpected SHA-256 for {name}")
    extracted = staging / arch
    run("ditto", "-x", "-k", archive, extracted)
    app = extracted / "Electron.app"
    run("lipo", app / "Contents/MacOS/Electron", "-verify_arch", arch)
    for license_name in ("LICENSE", "LICENSES.chromium.html"):
        shutil.copyfile(extracted / license_name, app / "Contents/Resources" / license_name)
    return app


def merge_electron(arm, intel):
    # These pinned upstream zips contain matching thin Mach-O files and
    # separate architecture-specific V8 snapshots. Never follow symlinks
    # into a framework twice. No Python or project files are present yet.
    for binary in arm.rglob("*"):
        if binary.is_symlink() or not binary.is_file() or not (binary.stat().st_mode & 0o111):
            continue
        other = intel / binary.relative_to(arm)
        merged = binary.with_name(binary.name + ".universal")
        run("lipo", "-create", binary, other, "-output", merged)
        if set(subprocess.check_output(["lipo", "-archs", merged], text=True).split()) != {"arm64", "x86_64"}:
            raise ValueError(f"Expected a universal Electron binary at {binary}")
        merged.replace(binary)
    for snapshot in intel.rglob("v8_context_snapshot.*.bin"):
        shutil.copyfile(snapshot, arm / snapshot.relative_to(intel))


def rename_bundle(bundle, helper=False):
    name = bundle.stem.replace("Electron", APP_NAME, 1)
    contents = bundle / "Contents"
    executable = contents / "MacOS" / bundle.stem
    executable.rename(executable.with_name(name))
    plist = contents / "Info.plist"
    info = plistlib.loads(plist.read_bytes())
    info.update(CFBundleName=name, CFBundleDisplayName=name, CFBundleExecutable=name,
                CFBundleIdentifier=APP_ID + (".helper" if helper else ""),
                CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION)
    if not helper:
        # Retain Electron's principal class, minimum OS version and GPU settings.
        info.pop("ElectronAsarIntegrity", None)
        for key in list(info):
            if key.endswith("UsageDescription"):
                del info[key]
        info.update(CFBundleIconFile="Canvas.icns", LSApplicationCategoryType="public.app-category.graphics-design",
                    NSAppTransportSecurity={"NSAllowsLocalNetworking": True},
                    CFBundleURLTypes=[{"CFBundleURLName": APP_ID + ".open", "CFBundleTypeRole": "Viewer",
                                       "CFBundleURLSchemes": ["juustudio-canvas"]}])
    plist.write_bytes(plistlib.dumps(info))
    return bundle.rename(bundle.with_name(name + ".app"))


def prepare_electron(args, arches, staging):
    archives = {"arm64": args.electron_arm64, "x86_64": args.electron_x64}
    app = extract_electron(arches[0], archives[arches[0]], staging)
    if len(arches) == 2:
        merge_electron(app, extract_electron("x86_64", args.electron_x64, staging))
    for helper in list((app / "Contents/Frameworks").glob("Electron Helper*.app")):
        rename_bundle(helper, helper=True)
    app = rename_bundle(app)
    resources = app / "Contents/Resources"
    (resources / "default_app.asar").unlink()
    (resources / "electron.icns").unlink()
    shutil.copyfile(MACOS / "Canvas.icns", resources / "Canvas.icns")
    desktop = resources / "app"
    shutil.copytree(MACOS / "electron", desktop,
                    ignore=shutil.ignore_patterns("node_modules", ".*", "package-lock.json"))
    manifest = desktop / "package.json"
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    metadata["version"] = VERSION
    manifest.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return app


def sign_app(app):
    # Sign embedded code inside out before sealing the app. This is a local
    # ad hoc signature, not a Developer ID signature or Apple notarization.
    contents = app / "Contents"
    frameworks = contents / "Frameworks"
    targets = [
        *contents.glob("Resources/runtime-*/bin/python3"),
        *frameworks.glob("*.framework/Versions/A/Libraries/*.dylib"),
        *frameworks.glob("*.framework/Versions/A/Helpers/*"),
        *frameworks.glob("*.framework/Versions/A/Resources/ShipIt"),
        *frameworks.glob("*.framework"),
        *frameworks.glob("*.app"),
        app,
    ]
    for target in targets:
        run("codesign", "--force", "--sign", "-", target)
    run("codesign", "--verify", "--deep", "--strict", app)


def copy_packaged_runtimes(package, resources, staging, arches):
    # Only reuse runtime directories from the verified 1.0 release.
    archive = staging / "runtime-package.zip"
    shutil.copyfile(package, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != RUNTIME_PACKAGE_SHA256:
        raise ValueError("Unexpected macOS runtime package SHA-256")
    extracted = staging / "previous"
    run("ditto", "-x", "-k", archive, extracted)
    previous = extracted / f"{APP_NAME}.app/Contents/Resources"
    for arch in arches:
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
    arches = ("arm64", "x86_64") if args.arch == "universal" else (args.arch,)
    app = prepare_electron(args, arches, staging)
    resources = app / "Contents/Resources"
    canvas = resources / "canvas"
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
        copy_packaged_runtimes(args.runtime_package, resources, staging, arches)
    else:
        for arch in arches:
            install_runtime(resources, arch, getattr(args, arch), staging)
    sign_app(app)
    suffix = "" if args.arch == "universal" else "-" + args.arch
    output = args.output or SOURCE / f"dist/downloads/Juu-Studio-Canvas-macOS{suffix}.zip"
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
    parser.add_argument("--arch", choices=("universal", "arm64", "x86_64"), default="universal")
    parser.add_argument("--electron-arm64", type=Path, help="Use an offline Electron darwin-arm64 ZIP")
    parser.add_argument("--electron-x64", type=Path, help="Use an offline Electron darwin-x64 ZIP")
    parser.add_argument("--arm64", type=Path, help="Apple Silicon Python runtime directory")
    parser.add_argument("--x86-64", type=Path, help="Intel Python runtime directory")
    parser.add_argument("--output", type=Path, help="Write the installer ZIP to a custom path")
    parser.add_argument("--github-repo", type=validate_repo, metavar="OWNER/REPO",
                        help="Check this GitHub repository for canvas updates")
    parser.add_argument("--runtime-package", type=Path, help="Reuse the runtimes from the verified 1.0 macOS ZIP")
    args = parser.parse_args()
    if args.runtime_package and (args.arm64 or args.x86_64):
        parser.error("--runtime-package cannot be combined with --arm64 or --x86-64")
    with tempfile.TemporaryDirectory() as directory:
        build(args, Path(directory))
