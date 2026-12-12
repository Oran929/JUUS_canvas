"""Project-local, immutable model recipes and text-only parameter proposals."""
import hashlib
import json
import re
import struct

from . import handoff_files, model_nodes, parametric


def _assembly_source(state, key):
    """Resolve the card in this project. Never accept a path or caller's file hash."""
    if not isinstance(key, str) or not key:
        raise ValueError("请先选择装配主体。")
    for model in state.get("models", ()):
        if model["id"] == key:
            if model["format"] != "stl" or model.get("workshop") or model.get("design", {}).get("kind") == "assembly":
                raise ValueError("装配主体需要单独的二进制 STL 模型。")
            return model["fileId"], model["name"]
    # An assembly or preset retains its own reference when the original card
    # is removed. Only an existing saved recipe can supply the frozen hash.
    for section in ("models", "modelPresets"):
        for item in state.get(section, ()):
            source = item.get("design", {})
            if source.get("kind") == "assembly" and source.get("bodyModelId") == key:
                return source["bodyFileId"], source["bodyName"]
    raise ValueError("当前项目没有这个装配主体，请重新选择。")


def checked_design(raw, state, directory):
    if not isinstance(raw, dict) or not isinstance(raw.get("params"), dict):
        raise ValueError("请提供模型类型和可编辑参数。")
    version = raw.get("schemaVersion", 1)
    if type(version) is not int or version != 1:
        raise ValueError("此版画布无法编辑这个版本的参数定义。")
    kind = raw.get("kind")
    if kind not in ("stand", "cassette", "assembly"):
        raise ValueError("请使用已支持的模型类型。")
    design = dict(schemaVersion=1, kind=kind, params=parametric.normalize(kind, raw["params"]),
                  bodyModelId=None)
    if kind == "assembly":
        key = raw.get("bodyModelId")
        file_id, name = _assembly_source(state, key)
        info = handoff_files.model_info(directory, file_id)
        path = handoff_files.model_folder(directory, file_id) / "model"
        with path.open("rb") as stream:
            header = stream.read(84)
        if (len(header) != 84 or info["size"] > model_nodes.MAX_SIZE or
                84 + 50 * struct.unpack_from("<I", header, 80)[0] != info["size"]):
            raise ValueError("请使用 64 MiB 以内的二进制 STL 作为装配主体。")
        design.update(bodyModelId=key, bodyFileId=file_id, bodyName=name)
    return design


def generate(design, directory):
    body = None
    if design["kind"] == "assembly":
        file_id = design["bodyFileId"]
        info = handoff_files.model_info(directory, file_id)
        path = handoff_files.model_folder(directory, file_id) / "model"
        with path.open("rb") as stream:
            body = stream.read(model_nodes.MAX_SIZE + 1)
        if len(body) != info["size"] or hashlib.sha256(body).hexdigest() != file_id:
            raise ValueError("装配主体与导入时的原件不一致，请重新导入。")
    return parametric.generate(design["kind"], design["params"], body)


def proposal_prompt(design, instruction):
    template = next(t for t in parametric.catalog()["templates"] if t["kind"] == design["kind"])
    # Exclude project metadata, previous conversations, file names, model IDs
    # and mesh data. The caller may explicitly attach one reference image.
    return "\n".join([
        "为 Juu Studio 的" + template["name"] + "提出一份参数调整建议。只返回一个 JSON 对象。",
        '{"patch":{},"summary":"简短中文说明，列出调整和仍需实测的尺寸"}',
        "patch 只列需改变的已知参数及调整后的绝对数值，遵守字段的范围、单位和步长。"
        "保持未提及的参数不变。summary 不超过 300 字。",
        "如有设计图，仅参考轮廓比例，不从图中推断绝对尺寸。缺少必要实测值、"
        "超出模板能力或修改要求有冲突时，返回空 patch，并在 summary 说明。",
        "只调整数据，不生成或执行程序，不调用图片生成工具，不声称完成装配或打样验证。",
        "可编辑字段 " + json.dumps(template["fields"], ensure_ascii=False),
        "当前值 " + json.dumps(design["params"], ensure_ascii=False),
        "调整需求 " + json.dumps(instruction, ensure_ascii=False),
    ])


def _unique_keys(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("重复字段")
    return result


def parse_proposal(design, raw):
    """Convert an untrusted reply to a validated, non-persisted preview."""
    invalid = "未收到有效的参数建议，请核对需求后重试。"
    if not isinstance(raw, str) or len(raw) > 16384:
        raise ValueError(invalid)
    cleaned = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", raw.strip(), flags=re.I)
    try:
        result = json.loads(cleaned, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):
        raise ValueError(invalid) from None
    if not isinstance(result, dict) or set(result) != {"patch", "summary"}:
        raise ValueError(invalid)
    changes, summary = result["patch"], result["summary"]
    if (not isinstance(summary, str) or not 0 < len(summary.strip()) <= 300 or
            re.search(r"[\ud800-\udfff\x00]", summary)):
        raise ValueError(invalid)
    if not isinstance(changes, dict) or not changes.keys() <= design["params"].keys():
        raise ValueError("AI 建议包含当前模型无法编辑的字段。")
    params = parametric.normalize(design["kind"], {**design["params"], **changes})
    return {"params": params, "summary": summary.strip()}
