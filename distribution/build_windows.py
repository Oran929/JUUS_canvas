"""Build the offline Windows x64 installer ZIP on any platform."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import tempfile
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from canvas_update import delivery_files
from github_feed import validate_repo


HERE = Path(__file__).resolve().parent
APP = HERE.parent
RUNTIME_PACKAGE_SHA256 = "823f34cf41814b67594a52c9897703ac7ce4f5e4adc277ce3e0acd4208d7adac"
PYTHON_URL = "https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip"
PYTHON_SHA = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
PILLOW_URL = ("https://files.pythonhosted.org/packages/50/e2/"
              "7ad17747517e4c813dca78257d6bb593466f8231baf1384bc98d92745edb/"
              "pillow-13.0.0-cp314-cp314-win_amd64.whl")
PILLOW_SHA = "f7cbb7a64e7ec664775195e4f81923bc8a93d9451b963f844e59118f63147a7a"


def dependency(url, expected, supplied):
    if supplied:
        data = supplied.read_bytes()
    else:
        with urlopen(url, timeout=90) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Checksum mismatch for {url}")
    return ZipFile(io.BytesIO(data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-zip", type=Path)
    parser.add_argument("--pillow-wheel", type=Path)
    parser.add_argument("--github-repo", type=validate_repo, metavar="OWNER/REPO",
                        help="Check this GitHub repository for canvas updates")
    parser.add_argument("--runtime-package", type=Path, help="Reuse the runtime from the verified 1.0 Windows ZIP")
    parser.add_argument("--output", type=Path, default=APP / "dist/downloads/Juu-Studio-Canvas-Windows.zip")
    options = parser.parse_args()
    if options.runtime_package and (options.python_zip or options.pillow_wheel):
        parser.error("--runtime-package cannot be combined with --python-zip or --pillow-wheel")
    files = {"app/" + name: (APP / name).read_bytes() for name in (*delivery_files(APP), "VERSION")}
    for module in ("canvas_update.py", "github_feed.py"):
        files["app/" + module] = (HERE / module).read_bytes()
    if options.github_repo:
        files["app/github-repo.txt"] = (options.github_repo + "\n").encode("ascii")
    files["Install.cmd"] = (HERE / "windows/Install.cmd").read_text(encoding="ascii").replace("\n", "\r\n").encode("ascii")
    files["install.py"] = (HERE / "windows/install.py").read_bytes()
    files["app/launch.py"] = (HERE / "windows/launch.py").read_bytes()
    if options.runtime_package:
        with dependency("the 1.0 Windows ZIP", RUNTIME_PACKAGE_SHA256, options.runtime_package) as previous:
            files.update({entry.filename: previous.read(entry) for entry in previous.infolist()
                          if entry.filename.startswith("runtime/") and not entry.is_dir()})
    else:
        with dependency(PYTHON_URL, PYTHON_SHA, options.python_zip) as runtime:
            for entry in runtime.infolist():
                if not entry.is_dir():
                    files["runtime/" + entry.filename] = runtime.read(entry)
        files["runtime/python314._pth"] = b"python314.zip\r\n.\r\n../app\r\n"
        with dependency(PILLOW_URL, PILLOW_SHA, options.pillow_wheel) as wheel:
            for entry in wheel.infolist():
                if not entry.is_dir():
                    files["runtime/" + entry.filename] = wheel.read(entry)
    identity = hashlib.sha256()
    for name, data in sorted(files.items()):
        identity.update(name.encode("utf-8") + b"\0" + hashlib.sha256(data).digest())
    files["build-id.txt"] = identity.hexdigest()[:16].encode("ascii")
    options.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=options.output.parent) as work:
        staged = Path(work) / options.output.name
        with ZipFile(staged, "w") as package:
            for name, data in sorted(files.items()):
                info = ZipInfo(name)
                info.compress_type = ZIP_DEFLATED
                package.writestr(info, data)
        with ZipFile(staged) as package:
            if package.testzip():
                raise RuntimeError("Installation archive failed CRC verification")
        os.replace(staged, options.output)
    print(options.output)


if __name__ == "__main__":
    main()
