"""Project-local Blender workshop. Only the bundled worker runs in Blender."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from . import handoff_files, model_designs, model_nodes, parametric, print_handoff

_JOB = threading.BoundedSemaphore(1)
_BLENDER = "/Applications/Blender.app"
_BAMBU = "/Applications/BambuStudio.app"
_PROGRAMS = {"scene.blend": _BLENDER, "plates.3mf": _BAMBU}
_FIELDS = (
    ("width", "主体宽度", 80, 40, 120),
    ("earHeight", "耳朵高度", 14, 6, 24),
    ("eyeGap", "双眼间距", 24, 12, 32),
)


def _blender():
    path = _BLENDER + "/Contents/MacOS/Blender"
    return path if os.access(path, os.X_OK) else shutil.which("blender")


def catalog():
    return dict(blender=bool(_blender()), bambu=Path(_BAMBU).is_dir(),
                openscad=parametric.catalog()["openscad"], fields=[
                    dict(key=k, label=label, default=default, min=lo, max=hi, step=1, unit="mm")
                    for k, label, default, lo, hi in _FIELDS])


def _dimension(value, low, high, label, scale=1):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError(f"{label}须在 {low} 至 {high} mm 之间。")
    if abs(value * scale - round(value * scale)) > 1e-6:
        raise ValueError(f"{label}请按 {1/scale:g} mm 调整。")
    return round(value * scale) / scale


def _source(state, key, directory):
    if not isinstance(key, str) or not key:
        raise ValueError("请选择项目内的主体。")
    for item in state.get("models", []):
        if item["id"] == key and "workshop" in item:
            raise ValueError("请从原主体或工坊版本继续编辑。")
    # A saved branch can still resolve its original after the card is deleted.
    prior = next((m["workshop"]["recipe"] for m in state.get("models", [])
                  if m.get("workshop", {}).get("recipe", {}).get("bodyModelId") == key), None)
    if prior:
        return prior["bodyFileId"], prior["bodyName"]
    d = model_designs.checked_design(dict(kind="assembly", params={}, bodyModelId=key), state, directory)
    return d["bodyFileId"], d["bodyName"]


def recipe(raw, state, directory):
    allowed = {"params", "bodyModelId", "cutZ", "cassette", "offset"}
    if not isinstance(raw, dict) or not set(raw) <= allowed:
        raise ValueError("工坊仅接受造型尺寸、主体、分割面与卡托参数。")
    values = raw.get("params", {})
    if not isinstance(values, dict) or not set(values) <= {item[0] for item in _FIELDS}:
        raise ValueError("请使用工坊内置造型参数。")
    params = {k: _dimension(values.get(k, default), lo, hi, label)
              for k, label, default, lo, hi in _FIELDS}
    body, cut = raw.get("bodyModelId"), raw.get("cutZ")
    if cut is not None:
        cut = _dimension(cut, -1000, 1000, "分割面高度", 10)
    offset = raw.get("offset", [0, 0, 0])
    if not isinstance(offset, list) or len(offset) != 3:
        raise ValueError("主体偏移须为三轴毫米数值。")
    offset = [_dimension(d, -200, 200, "主体偏移", 10) for d in offset]
    cassette = raw.get("cassette")
    result = dict(params=params, bodyModelId=body, cutZ=cut, offset=offset, cassette=None)
    if body is None:
        if cassette is not None or any(offset):
            raise ValueError("请先选择与卡托配合的主体 STL。")
        if params["eyeGap"] * 2 > params["width"]:
            raise ValueError("双眼间距不能超过主体宽度的一半。")
    else:
        result["bodyFileId"], result["bodyName"] = _source(state, body, directory)
        if cassette is not None:
            result["cassette"] = parametric.normalize("cassette", cassette)
    return result


def _read(directory, file_id):
    info = handoff_files.model_info(directory, file_id)
    data = (handoff_files.model_folder(directory, file_id) / "model").read_bytes()
    if hashlib.sha256(data).hexdigest() != info["sha256"]:
        raise ValueError("文件与保存时不一致，请重新生成或导入。")
    return data


def _prepare(root, design, directory, image):
    job = dict(design["params"], cutZ=design["cutZ"], body=None,
               cassette=None, slab=None, reference=None)
    if image is not None:
        ref = root / ("reference" + image.suffix.lower())
        shutil.copyfile(image, ref)
        job["reference"] = str(ref)
    if design["bodyModelId"] is not None:
        data = _read(directory, design["bodyFileId"])
        if any(design["offset"]):
            data = parametric.translate_body(data, design["offset"])
        path = root / "original.stl"
        path.write_bytes(data)
        job["body"] = str(path)
    if design["cassette"] is not None:
        p = design["cassette"]
        (root / "cassette.scad").write_text(parametric.scad("cassette", p), encoding="utf-8")
        for key, data in (("cassette", parametric.generate("cassette", p)[0]),
                          ("slab", parametric.slab_preview(p))):
            path = root / (key + ".stl")
            path.write_bytes(data)
            job[key] = str(path)
    (root / "job.json").write_text(json.dumps(job), encoding="utf-8")


def _run(root):
    exe = _blender()
    if not exe:
        raise ValueError("请先将 Blender.app 安装到「应用程序」，然后重试。")
    script = Path(__file__).resolve().with_name("blender_scene.py")
    cmd = [exe, "--background", "--factory-startup", "--disable-autoexec", "--threads", "4",
           "--python-exit-code", "1", "--python", str(script), "--", str(root / "job.json")]
    # Isolate preferences and the user's startup file. No Python text, paths or
    # native .blend files from a request can be executed by this subprocess.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "BLENDER_"))}
    env.update(BLENDER_USER_RESOURCES=str(root / "prefs"), TMPDIR=str(root))
    try:
        proc = subprocess.run(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Blender 超过 3 分钟未完成，请精简主体后重试。") from exc
    if proc.returncode:
        output = proc.stdout.decode("utf-8", "replace")
        errors = re.findall(r"^(?:ValueError|RuntimeError): ([^\n]{1,240})", output, re.M)
        if errors and re.search("[一-龥]", errors[-1]):
            raise ValueError(errors[-1])
        raise ValueError("Blender 未完成建模。请核对分割面、网格与本机 Blender 版本。")
    return json.loads((root / "metadata.json").read_text(encoding="utf-8"))


def _pack(root, design, meta):
    keys = ["body"] if design["cutZ"] is None else ["lower", "upper"]
    if design["cassette"] is not None:
        keys.append("cassette")
    files = {key: root / (key + ".stl") for key in keys}
    sizes = [p.stat().st_size for p in files.values()]
    if sum(sizes) - 84 * (len(keys) - 1) > model_nodes.MAX_SIZE:
        raise ValueError("分件合计超过 64 MiB，请精简主体后重试。")
    pieces = []
    ranges = []
    for key, path in files.items():
        data = path.read_bytes()
        ranges.append(dict(id=key, count=parametric.binary_count(data)))
        pieces.append(memoryview(data)[84:])
    total = sum(p["count"] for p in ranges)
    if total > model_nodes.MAX_TRIANGLES:
        raise ValueError("装配总面数超过 130 万，请精简主体后重试。")
    mesh = b"".join([parametric.binary_header(total), *pieces])
    model_nodes.validate_stl(mesh)
    report = print_handoff.build(files, root / "plates.3mf", analysis=meta)
    if any(p["key"] in ("lower", "upper") and not p["closed"] for p in report["parts"]):
        raise ValueError("分割后导出的 STL 仍有网格异常，请略微调整分割面后重试。")
    report.update(recipe=design, samples=[])
    filenames = ["scene.blend", *[f.name for f in files.values()], "plates.3mf"]
    if "cassette" in files:
        filenames.append("cassette.scad")
    return mesh, ranges, report, filenames


def build(design, directory, image, publish):
    if not _JOB.acquire(blocking=False):
        raise ValueError("本机正在处理另一个 Blender 工程，请稍后重试。")
    try:
        with tempfile.TemporaryDirectory(prefix="juu-workshop-") as tmp:
            root = Path(tmp)
            _prepare(root, design, directory, image)
            meta = _run(root)
            mesh, ranges, report, filenames = _pack(root, design, meta)
            return publish(mesh, ranges, report, [root / f for f in filenames])
    finally:
        _JOB.release()


def store_files(paths, directory, project_id, model_id):
    ids, urls = {}, {}
    for path in paths:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > handoff_files.MAX_MODEL_SIZE:
            raise ValueError("单个工程文件超过 128 MiB 或没有正确导出，请精简模型。")
        info = handoff_files.store_model(directory, path.name, path.read_bytes())
        ids[path.name] = info["id"]
        urls[path.name] = f"/api/blender/files/{project_id}/{model_id}/{path.name}"
    return dict(files=urls, fileIds=ids)


def artifact(model, directory, name):
    ids = model.get("workshop", {}).get("fileIds", {})
    if not isinstance(name, str) or name not in ids or not handoff_files.valid_name(name):
        raise ValueError("该工坊版本没有这个文件。")
    return _read(directory, ids[name])


def open_copy(model, directory, filename):
    if not isinstance(filename, str) or filename not in _PROGRAMS or sys.platform != "darwin":
        raise ValueError("仅支持在 Mac 打开本版本的 Blender 或 Bambu Studio 工作副本。")
    app = _PROGRAMS[filename]
    if not Path(app).is_dir():
        raise ValueError("请先在「应用程序」中安装 " + Path(app).stem + "。")
    data = artifact(model, directory, filename)
    # Each launch gets a fresh file. Editing in a desktop app cannot mutate a
    # frozen project attachment, nor clobber a previously opened working copy.
    copies = directory / "工作副本"
    if copies.resolve() != copies:
        raise ValueError("工程副本目录无效。")
    copies.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=model["id"] + "-", dir=copies))
    path = folder / filename
    path.write_bytes(data)
    try:
        subprocess.run(["/usr/bin/open", "-a", app, str(path)], check=True,
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("系统未能打开工作副本，请先下载文件。") from exc
    return dict(path=str(path))


def checked_sample(form, timestamp):
    """Record only a human assessment for this version, never inferred passes."""
    entry = dict(createdAt=timestamp)
    for key, limit in (("material", 80), ("orientation", 80), ("result", 3), ("note", 1000)):
        value = form.get(key, "")
        if (not isinstance(value, str) or len(value.strip()) > limit
                or re.search(r"[\ud800-\udfff\x00]", value)):
            raise ValueError("请核对材料、摆放方向、试装结果和记录长度。")
        entry[key] = value.strip()
    if not entry["note"] or entry["result"] not in ("待测", "需调整", "通过"):
        raise ValueError("请选择实物试装结果并填写记录。")
    return entry
