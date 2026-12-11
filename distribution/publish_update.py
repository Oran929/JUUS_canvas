"""Publish one immutable canvas update into a local feed directory."""
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

from canvas_update import MAX_EXPANDED, MAX_PACKAGE, delivery_files, local_lock, read_limited, version_key


def local_directory(value):
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", value) and not Path(value).drive:
        raise argparse.ArgumentTypeError("请指定本地或已挂载的文件夹路径。")
    return Path(value).expanduser()


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(256 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def build_archive(source, target):
    # Fixed metadata and uncompressed entries make identical source bytes
    # produce the same digest across platforms and zlib versions.
    with target.open("xb") as stream:
        with zipfile.ZipFile(stream, "w") as archive:
            remaining = min(MAX_EXPANDED, MAX_PACKAGE)
            for name in sorted(delivery_files(source)):
                path = source / name
                if path.is_symlink() or any((source / p).is_symlink() for p in Path(name).parents):
                    raise ValueError(f"更新文件路径不能包含符号链接：{path}")
                if not path.is_file():
                    raise ValueError(f"更新文件缺失或不是普通文件：{path}")
                data = read_limited(path, remaining)
                if not data:
                    raise ValueError(f"更新文件为空：{path}")
                remaining -= len(data)
                info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data)
        if stream.tell() > MAX_PACKAGE:
            raise ValueError("更新包超出客户端允许的大小。")
        stream.flush()
        os.fsync(stream.fileno())


def read_latest(path):
    if path.is_symlink():
        raise ValueError(f"更新清单不能是符号链接：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if (not isinstance(data, dict) or type(data.get("format")) is not int
            or data["format"] != 1 or not isinstance(data.get("sha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", data["sha256"])
            or not isinstance(data.get("version"), str)):
        raise ValueError(f"现有更新清单无效：{path}")
    version_key(data["version"])
    return data


def sync_directory(path):
    if os.name == "nt":
        return  # Windows cannot open a directory with os.open for fsync.
    fd = os.open(path, os.O_RDONLY)
    try:
        try:
            os.fsync(fd)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
    finally:
        os.close(fd)


def publish(version, source, output):
    new_key = version_key(version)
    output.mkdir(parents=True, exist_ok=True)
    name = f"canvas-{version}.zip"
    with tempfile.TemporaryDirectory(prefix=".canvas-publish-", dir=output) as staging:
        archive = Path(staging) / name
        build_archive(source, archive)
        sha256 = digest(archive)
        manifest = {"format": 1, "version": version, "sha256": sha256}
        staged_latest = Path(staging) / "latest.json"
        with staged_latest.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(manifest, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

        with local_lock(output / ".canvas-publish.lock"):
            latest = output / "latest.json"
            previous = read_latest(latest)
            if previous:
                if version_key(previous["version"]) > new_key:
                    raise ValueError(f"当前已发布 {previous['version']}，不能回退到 {version}。")
                if previous["version"] == version and previous["sha256"] != sha256:
                    raise ValueError(f"版本 {version} 已用于其他内容，请提高版本号。")
            destination = output / name
            if destination.is_symlink():
                raise ValueError(f"目标更新包不能是符号链接：{destination}")
            if destination.exists():
                if not destination.is_file() or digest(destination) != sha256:
                    raise ValueError(f"同名更新包内容不同：{destination}")
            else:
                # The feed lock serializes the existence check and rename.
                # Staging on the same volume also works on disks without hard links.
                os.replace(archive, destination)
                sync_directory(output)
            if previous != manifest:
                os.replace(staged_latest, latest)
                sync_directory(output)
    return output / name


def main():
    parser = argparse.ArgumentParser(description="发布画布核心更新到本地文件夹。")
    parser.add_argument("--version", required=True, help="三段版本号，例如 1.1.1")
    parser.add_argument("--output", required=True, type=local_directory, help="更新源目录")
    parser.add_argument("--source", type=local_directory, default=Path(__file__).resolve().parents[1],
                        help="画布核心源码目录，默认使用当前仓库")
    args = parser.parse_args()
    try:
        archive = publish(args.version, args.source, args.output)
    except BlockingIOError:
        parser.exit(1, "其他发布正在进行，请稍后重试。\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"发布失败：{exc}\n")
    print(f"已发布 {args.version}：{archive}")


if __name__ == "__main__":
    main()
