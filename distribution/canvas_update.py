"""Select a verified local Canvas release before importing any of its modules."""
import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import tempfile
import zipfile
import zlib


CORE_FILES = (
    "server.py", "codex_provider.py", "agy_provider.py", "membership_cli.py",
    "variant_plan.py", "index.html", "studio.js", "board.js", "ambient.js",
    "board.css", "studio.css",
)
VERSION_PATTERN = r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}"
MAX_PACKAGE = 16 * 1024 * 1024
MAX_EXPANDED = 32 * 1024 * 1024
CHECK_TIMEOUT = 6
GITHUB_CHECK_TIMEOUT = 15
UPDATE_ERRORS = (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile,
                 subprocess.TimeoutExpired, zlib.error)


def version_key(value):
    if not isinstance(value, str) or not re.fullmatch(VERSION_PATTERN, value):
        raise ValueError("版本号须为三段整数，例如 1.1.1")
    return tuple(int(n) for n in value.split("."))


def valid_names(names):
    paths = list(names)
    if not set(CORE_FILES).issubset(paths) or len(paths) > 256:
        return False
    casefolded = {name.lower() for name in paths}
    if len(casefolded) != len(paths):
        return False
    for name in paths:
        if name in CORE_FILES:
            continue
        parts = name.split("/")
        if len(name) > 200 or parts[0] not in ("assets", "features") or len(parts) < 2:
            return False
        for part in parts[1:]:
            if (not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9._-]*", part)
                    or part.endswith(".") or re.fullmatch(
                        r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", part.split(".")[0], re.I)):
                return False
        if any("/".join(parts[:n]).lower() in casefolded for n in range(1, len(parts))):
            return False
    return True


def delivery_files(source):
    """Same explicit payload list for full installers and incremental releases."""
    source = Path(source).resolve()
    names = list(CORE_FILES)
    try:
        extra = read_limited(source / "update-files.txt", 65536).decode("utf-8-sig")
    except FileNotFoundError:
        return names
    names.extend(line.strip() for line in extra.splitlines() if line.strip() and not line.lstrip().startswith("#"))
    if not valid_names(names):
        raise ValueError("update-files.txt 中的附加文件须位于 assets/ 或 features/ 下且名称无冲突")
    for name in names:
        path = source / name
        if path.resolve() != path:
            raise ValueError(f"发布文件包含符号链接：{name}")
    return names


@contextmanager
def local_lock(path):
    """Use a persistent lock file. Closing the descriptor also unlocks after a crash."""
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except PermissionError as exc:
                raise BlockingIOError("另一个进程正在更新") from exc
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def read_limited(path, limit):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError(f"需要普通文件：{path.name}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"文件太大：{path.name}")
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


def feed_path(support):
    try:
        raw = read_limited(support / "update-source.txt", 8192).decode("utf-8-sig").strip()
    except FileNotFoundError:
        return support / "更新源"
    path = Path(raw)
    if not path.is_absolute() or "://" in raw or "\n" in raw or "\r" in raw:
        raise ValueError("更新源须为本机或已挂载共享文件夹的绝对路径")
    return path


def checked_bundle_version(bundled):
    version = read_limited(bundled / "VERSION", 64).decode("ascii").strip()
    return version_key(version)


def cached_payload(bundled, support):
    minimum = checked_bundle_version(bundled)
    cache = support / "更新缓存"
    try:
        releases = sorted((p for p in cache.iterdir()
                           if re.fullmatch(VERSION_PATTERN, p.name)
                           and version_key(p.name) > minimum),
                          key=lambda p: version_key(p.name), reverse=True)
    except OSError:
        return bundled
    for directory in releases:
        try:
            if directory.is_symlink():
                continue
            record = json.loads(read_limited(directory / ".integrity.json", 100000))
            if not isinstance(record, dict) or not valid_names(record):
                continue
            if all((directory / n).resolve() == directory / n
                   and digest(read_limited(directory / n, MAX_EXPANDED)) == record[n]
                   for n in record):
                return directory
        except UPDATE_ERRORS:
            continue
    return bundled


def install_release(cache, version, data):
    with tempfile.TemporaryDirectory(dir=cache, prefix=".stage-") as temp:
        staged = Path(temp) / "payload"
        staged.mkdir()
        hashes = {}
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if (not valid_names(i.filename for i in entries)
                    or sum(i.file_size for i in entries) > MAX_EXPANDED):
                raise ValueError("更新文件清单或大小有误")
            for info in entries:
                kind = stat.S_IFMT(info.external_attr >> 16)
                if kind not in (0, stat.S_IFREG) or info.flag_bits & 1:
                    raise ValueError("更新包内含非常规文件")
                content = archive.read(info)
                if not content:
                    raise ValueError(f"更新文件为空：{info.filename}")
                if info.filename.endswith(".py"):
                    try:
                        compile(content, info.filename, "exec")
                    except SyntaxError as exc:
                        raise ValueError(f"此运行时无法加载 {info.filename}") from exc
                target = staged / info.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                hashes[info.filename] = digest(content)
        # Import from the staged payload even in Windows' isolated embedded runtime.
        # A failed dependency check must not replace the previous usable version.
        probe = ("import sys; sys.path.insert(0,sys.argv[1]); import server; "
                 "assert callable(server.main)")
        result = subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(staged)],
                                cwd=temp, capture_output=True, timeout=3)
        if result.returncode:
            raise ValueError("更新与本机画布运行时不兼容")
        (staged / ".integrity.json").write_text(json.dumps(hashes), encoding="utf-8")
        destination = cache / version
        if destination.exists():
            # A corrupt cached copy may be repaired from a verified release.
            destination.rename(Path(temp) / "damaged")
        staged.rename(destination)


def select_payload(bundled_dir, support_dir):
    bundled = Path(bundled_dir).resolve()
    support = Path(support_dir).resolve()
    selected = cached_payload(bundled, support)
    try:
        github_config = bundled / "github-repo.txt"
        online = github_config.is_file() and not (support / "update-source.txt").exists()
        if online:
            import github_feed
            repo = github_feed.validate_repo(read_limited(github_config, 256).decode("ascii").strip())
            manifest = github_feed.latest(repo)
        else:
            feed = feed_path(support)
            manifest = json.loads(read_limited(feed / "latest.json", 8192))
        if (not isinstance(manifest, dict) or type(manifest.get("format")) is not int
                or manifest["format"] != 1):
            raise ValueError("不支持的更新清单格式")
        version = manifest.get("version")
        key = version_key(version)
        current = checked_bundle_version(bundled) if selected == bundled else version_key(selected.name)
        if key <= current:
            return selected
        expected = manifest.get("sha256")
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("更新清单缺少有效的 SHA-256")
        cache = support / "更新缓存"
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        with local_lock(cache / ".lock"):
            active = cached_payload(bundled, support)
            if active == bundled or version_key(active.name) < key:
                if online:
                    data = github_feed.package(repo, version, MAX_PACKAGE)
                else:
                    data = read_limited(feed / f"canvas-{version}.zip", MAX_PACKAGE)
                if digest(data) != expected:
                    raise ValueError("更新包校验失败")
                install_release(cache, version, data)
        return cached_payload(bundled, support)
    except FileNotFoundError:
        return selected
    except UPDATE_ERRORS as error:
        print(f"保留原画布版本：{error}", file=sys.stderr)
        return selected


def launch(bundled_dir, support_dir, server_args):
    if os.name == "nt":
        # Isolated Windows Python can default to a legacy code page when a
        # launcher, CI runner or user redirects output to a pipe or log.
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    bundled = Path(bundled_dir).resolve()
    support = Path(support_dir).resolve()
    # A disconnected network volume must not hold up a local, offline launch.
    local_override = (support / "update-source.txt").is_file()
    online = (bundled / "github-repo.txt").is_file() and not local_override
    if online or local_override or (support / "更新源").is_dir():
        checker = [sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                   "--check-local", str(bundled), str(support)]
        try:
            subprocess.run(checker, timeout=GITHUB_CHECK_TIMEOUT if online else CHECK_TIMEOUT, check=True)
        except (OSError, subprocess.SubprocessError) as error:
            print(f"更新检查未完成，使用本机版本：{error}", file=sys.stderr)
    payload = cached_payload(bundled, support)
    version = ".".join(map(str, checked_bundle_version(bundled))) if payload == bundled else payload.name
    print(f"正在启动 Juu Studio Canvas {version}", flush=True)
    # Windows' python._pth points at the installer copy. The selected version
    # must take precedence for server.py and all sibling modules it imports.
    sys.path.insert(0, str(payload))
    sys.argv = [str(payload / "server.py"), *server_args]
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    # The isolated checker (-I) omits its script directory on macOS.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if len(sys.argv) == 4 and sys.argv[1] == "--check-local":
        select_payload(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument("--data-dir", type=Path, required=True)
        options, _ = parser.parse_known_args()
        launch(Path(__file__).resolve().parent, options.data_dir.resolve().parent, sys.argv[1:])
