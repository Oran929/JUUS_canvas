"""Keep print plans and physical results on the exact approved model submission."""
from .handoff_validation import ReviewError, attachment, text


ACTIONS = ("startSample", "editSample", "recordSample")


def checked_plan(raw, node, model_file):
    if not isinstance(raw, dict):
        raise ReviewError(400, "请填写打样范围和验样方法。")
    plan = {"scope": text(raw.get("scope"), "打样范围", 2000),
            "method": text(raw.get("method"), "验样方法", 2000)}
    for key, label in (("setup", "切片与现场配置"), ("estimate", "预计用料和耗时")):
        value = text(raw.get(key, ""), label, 2000, required=False)
        if value:
            plan[key] = value
    for field, suffix in (("mesh", ".stl"), ("project", ".3mf")):
        file_id = raw.get(field + "FileId")
        if file_id is not None:
            info = attachment(file_id, model_file)
            if not info["name"].lower().endswith(suffix):
                raise ReviewError(400, "请在对应的文件栏附上 " + suffix + " 文件。")
            plan[field + "FileId"] = file_id
            plan[field + "FileName"] = info["name"]
    if raw.get("previewNodeId") is not None:
        plan["previewNodeId"] = node(raw["previewNodeId"])["id"]
    return plan


def physical_result(raw, node):
    if not isinstance(raw, dict) or raw.get("verdict") not in ("pending", "passed", "reslice", "remodel"):
        raise ReviewError(400, "请选择实物判定。")
    result = {"verdict": raw["verdict"]}
    for key, label in (("measurements", "实测值"), ("note", "实物观察或原因"),
                       ("actualSetup", "实际设备和材料"), ("actualUsage", "实际用料和耗时"),
                       ("reviewer", "确认人")):
        value = text(raw.get(key, ""), label, 120 if key == "reviewer" else 2000, required=False)
        if value:
            result[key] = value
    photos = raw.get("photoNodeIds", [])
    if not isinstance(photos, list):
        raise ReviewError(400, "实物照片须为当前工程的图片列表。")
    if photos:
        result["photoNodeIds"] = list(dict.fromkeys(node(key)["id"] for key in photos))
    if not any(key in result for key in ("measurements", "note", "photoNodeIds")):
        raise ReviewError(400, "请补一项实测值、实物照片或判定说明。")
    return result


def update(review, form, *, node, model_file, at):
    decision = next((d for d in review["decisions"] if d["id"] == form.get("decisionId")), None)
    if decision is None:
        raise ReviewError(404, "找不到本次打样所依据的模型选择。")
    submissions = decision["submissions"]
    source = next((s for s in submissions if s["id"] == form.get("submissionId")), None)
    if source is None:
        raise ReviewError(404, "找不到本次打样所依据的回挂版本。")
    if source.get("result", {}).get("verdict") != "passed":
        raise ReviewError(409, "请先完成这个回挂版本的白模复核。")

    samples = source.setdefault("samples", [])
    action = form["action"]
    latest = samples[-1] if samples else None
    if action == "startSample":
        if decision is not review["decisions"][-1] or source is not submissions[-1]:
            raise ReviewError(409, "当前模型选择或回挂版本已变动，请核对新版后发起打样。")
        previous_id = form.get("previousId")
        if latest:
            if (previous_id != latest["id"] or not latest["results"]
                    or latest["results"][-1]["verdict"] != "reslice"):
                raise ReviewError(409, "仅可从上一盘的「再切一盘」结论继续建盘。")
        elif previous_id is not None:
            raise ReviewError(409, "这次回挂尚无前一盘。")
        sample = {"id": form["requestId"], "at": at, "label": f"P{len(samples) + 1:02d}",
                  "plan": checked_plan(form.get("plan"), node, model_file), "results": []}
        if latest:
            sample["previousId"] = latest["id"]
        samples.append(sample)
        return

    if latest is None or latest["id"] != form.get("sampleId"):
        raise ReviewError(409, "请对照此版本的最新盘次操作。")
    results = latest["results"]
    if action == "editSample":
        if results:
            raise ReviewError(409, "已有实物回填的盘次须保留当时的打样依据。")
        latest["plan"] = checked_plan(form.get("plan"), node, model_file)
    elif action == "recordSample":
        if results and results[-1]["verdict"] != "pending":
            raise ReviewError(409, "此盘已有最终实物判定。")
        result = physical_result(form.get("result"), node)
        results.append(dict(result, id=form["requestId"], at=at))
