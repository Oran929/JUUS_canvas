"""Apply one version-checked edit to a modeling question's alternatives and returns."""
import copy
import hashlib
import json
import re


class ReviewError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", value):
        raise ReviewError(400, "改法或操作编号无效。")
    return value


def text(value, label, limit, required=True):
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ReviewError(400, f"请填写有效的{label}（最多 {limit} 字）。")
    return value.strip()


def new_review():
    return {"version": 0, "options": [], "decisions": [], "requests": {}}


def status(review):
    if review["decisions"]:
        current = review["decisions"][-1]
        if current["optionId"] == "current":
            return "confirmed"
        submissions = current["submissions"]
        if submissions and submissions[-1].get("result", {}).get("verdict") == "passed":
            return "confirmed"
    return "pending"


def image_fields(raw, node, box):
    if not isinstance(raw, dict):
        raise ReviewError(400, "缺少改法或新版图片。")
    data = {"nodeId": node(raw.get("nodeId"))["id"]}
    note = text(raw.get("note", ""), "说明", 2000, required=False)
    if note:
        data["note"] = note
    if raw.get("rect") is not None:
        data["rect"] = box(raw["rect"])
    return data


def active_decision(review, decision_id):
    if not review["decisions"] or review["decisions"][-1]["id"] != decision_id:
        raise ReviewError(409, "当前选择已改变，请打开最新选择后再操作。")
    return review["decisions"][-1]


def apply(current, form, *, baseline, node, box, model_file, at):
    """Return the new review, or the current object for an already applied request."""
    request_id = identifier(form.get("requestId"))
    expected = form.get("expectedVersion")
    if type(expected) is not int or expected < 0:
        raise ReviewError(400, "请提供本次操作依据的改法记录版本。")
    review = current or new_review()
    digest = hashlib.sha256(json.dumps(form, ensure_ascii=True, sort_keys=True,
                                       separators=(",", ":")).encode()).hexdigest()
    previous = review["requests"].get(request_id)
    if previous is not None:
        if previous != digest:
            raise ReviewError(409, "这个操作编号已用于其他内容，请重新操作。")
        return review
    if expected != review["version"]:
        raise ReviewError(409, "此问题的改法已在其他窗口更新，请重新打开后操作。")
    # Make the entire transition, including its retry receipt, atomic with the project save.
    review = copy.deepcopy(review)
    action = form.get("action")
    options = review["options"]
    if action == "putOption":
        raw = form.get("option")
        option = image_fields(raw, node, box)
        key = identifier(raw.get("id"))
        if key == "current":
            raise ReviewError(400, "current 是保留现状的编号，请使用其他改法编号。")
        option.update(id=key, title=text(raw.get("title"), "改法名称", 240))
        old = next((i for i, item in enumerate(options) if item["id"] == key), None)
        if old is None:
            options.append(option)
        else:
            options[old] = option
    elif action == "removeOption":
        key = identifier(form.get("optionId"))
        option = next((item for item in options if item["id"] == key), None)
        if option is None:
            raise ReviewError(404, "找不到这份改法。")
        options.remove(option)
    elif action == "select":
        key = identifier(form.get("optionId"))
        decision = {"id": request_id, "optionId": key, "baseline": baseline, "at": at, "submissions": []}
        if key != "current":
            option = next((item for item in options if item["id"] == key), None)
            if option is None:
                raise ReviewError(404, "找不到选中的改法。")
            decision["option"] = option.copy()
        review["decisions"].append(decision)
    elif action == "submit":
        decision = active_decision(review, form.get("decisionId"))
        if decision["optionId"] == "current":
            raise ReviewError(409, "已选择保留当前模型，需要修改时请先选定改法。")
        submissions = decision["submissions"]
        raw = form.get("submission")
        item = image_fields(raw, node, box)
        item.update(id=request_id, versionLabel=text(raw.get("versionLabel"), "新版模型版本名", 120), at=at)
        if raw.get("sectionNodeId") is not None:
            item["sectionNodeId"] = node(raw["sectionNodeId"])["id"]
        if raw.get("modelFileId") is not None:
            file_id = raw["modelFileId"]
            if not isinstance(file_id, str) or not re.fullmatch(r"[0-9a-f]{64}", file_id):
                raise ReviewError(400, "模型附件编号无效。")
            try:
                info = model_file(file_id)
            except ValueError as exc:
                raise ReviewError(400, str(exc)) from exc
            item.update(modelFileId=file_id, modelFileName=info["name"])
        submissions.append(item)
    elif action == "verify":
        decision = active_decision(review, form.get("decisionId"))
        submissions = decision["submissions"]
        if not submissions or submissions[-1]["id"] != form.get("submissionId"):
            raise ReviewError(409, "请对照当前选择下的最新回传版本复核。")
        item = submissions[-1]
        if "result" in item:
            raise ReviewError(409, "这个回传已有复核结果。")
        verdict = form.get("verdict")
        if verdict not in ("passed", "changes"):
            raise ReviewError(400, "请选择通过或退回修改。")
        note = text(form.get("note", ""), "复核意见", 2000, required=verdict == "changes")
        item["result"] = {"verdict": verdict, "at": at}
        if note:
            item["result"]["note"] = note
    else:
        raise ReviewError(400, "无法识别这项改法操作。")
    review["version"] += 1
    review["requests"][request_id] = digest
    return review
