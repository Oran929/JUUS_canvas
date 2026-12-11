"""Project-scoped, immutable model attachments for white-model reviews."""
import hashlib
import json
import re
import tempfile
from pathlib import Path

MAX_MODEL_SIZE = 128 * 1024 * 1024
MODEL_TYPES = {".blend", ".step", ".stp", ".stl", ".3mf", ".obj", ".igs", ".iges", ".fcstd", ".f3d", ".glb", ".scad"}


def valid_name(name):
    return (isinstance(name, str) and 0 < len(name) <= 200
            and not any(c in '/\\:<>"|?*' or ord(c) < 32 or ord(c) == 127 for c in name)
            and Path(name).suffix.lower() in MODEL_TYPES)


def model_folder(directory, file_id):
    if not isinstance(file_id, str) or not re.fullmatch("[0-9a-f]{64}", file_id):
        raise ValueError("模型文件编号有误。")
    folder = directory / "handoff-models" / file_id
    if folder.resolve() != folder:
        raise ValueError("模型文件路径有误。")
    return folder


def model_info(directory, file_id):
    folder = model_folder(directory, file_id)
    metadata, content = folder / "info.json", folder / "model"
    if not metadata.is_file() or metadata.is_symlink() or not content.is_file() or content.is_symlink():
        raise ValueError("这个工程里找不到所选模型文件。")
    info = json.loads(metadata.read_text(encoding="utf-8"))
    if (not isinstance(info, dict) or info.get("sha256") != file_id or info.get("id") != file_id
            or not valid_name(info.get("name")) or type(info.get("size")) is not int
            or not 0 < info["size"] <= MAX_MODEL_SIZE or info["size"] != content.stat().st_size):
        raise ValueError("模型附件信息不一致。")
    return info


def store_model(directory, name, data):
    if not valid_name(name):
        raise ValueError("请选择受支持的三维模型文件，并使用普通文件名。")
    if not 0 < len(data) <= MAX_MODEL_SIZE:
        raise ValueError("模型文件须非空且不超过 128 MB。")
    file_id = hashlib.sha256(data).hexdigest()
    folder = model_folder(directory, file_id)
    if folder.exists():
        return model_info(directory, file_id)
    info = dict(id=file_id, name=name, sha256=file_id, size=len(data))
    folder.parent.mkdir(exist_ok=True)
    # Callers hold the project lock. Publish metadata and content together.
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        staged = Path(tmp) / "file"
        staged.mkdir()
        (staged / "model").write_bytes(data)
        (staged / "info.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        staged.rename(folder)
    return info
