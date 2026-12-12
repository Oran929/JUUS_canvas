"""Validation shared by modeling reviews and their sample runs."""
import re


class ReviewError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def text(value, label, limit, required=True):
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ReviewError(400, f"请填写有效的{label}（最多 {limit} 字）。")
    return value.strip()


def attachment(file_id, model_file):
    if not isinstance(file_id, str) or not re.fullmatch(r"[0-9a-f]{64}", file_id):
        raise ReviewError(400, "模型附件编号无效。")
    try:
        return model_file(file_id)
    except ValueError as exc:
        raise ReviewError(400, str(exc)) from exc
