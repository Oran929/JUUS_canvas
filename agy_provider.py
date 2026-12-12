"""Use Antigravity's signed-in personal CLI for one isolated canvas turn."""
import json
from contextlib import nullcontext
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
from urllib.parse import urlsplit
from urllib.request import url2pathname
from uuid import UUID
from features.sketch import render_reference_sheets
from membership_cli import find_client, process_options, publish_image, stop_process_tree, WINDOWS_ENV


BINARY = Path(__file__).resolve().parent / ".local" / "bin" / "agy"
BRAIN = Path.home() / ".gemini" / "antigravity-cli" / "brain"
MAX_IMAGE_BYTES = 48 * 1024 * 1024
SETTINGS = {
    "modelProvider": "",
    "useG1Credits": False,
    "agentMode": "",
    "toolPermission": "request-review",
    "allowNonWorkspaceAccess": False,
    "enableTerminalSandbox": True,
    "permissions": {"deny": [
        "command(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "mcp(*)",
    ]},
}
# Antigravity loads project-scoped main agents from .agents/agents/.
PERSONA = """---
name: studio-canvas
description: Discuss the designer's product and perform genuine image edits.
mainAgent: true
subagent: false
tools:
  - read_file
  - generate_image
---
You are the designer's Chinese-speaking visual partner. Use the supplied base,
reference and conversation. For discussion, answer normally in Chinese. Only
when the designer asks to generate, draw, or edit, call generate_image once.
For an edit use the exact ImagePaths list the canvas provides. A hand-drawn
base already includes the original. A numbered reference sheet represents
individual design details to incorporate in the requested product. The host
collects the actual tool artifact, so do not copy files or print local paths.
If generation fails tell the designer. Never present an existing image as new.
"""

PLAN_PERSONA = """---
name: studio-canvas
description: Organize the designer's requests into independent design briefs.
mainAgent: true
subagent: false
tools: []
---
Follow the supplied routing instructions. Return only the requested JSON object.
"""

DISCUSSION_PERSONA = """---
name: studio-canvas
description: Discuss product designs using the supplied references.
mainAgent: true
subagent: false
tools:
  - read_file
---
Discuss the supplied design and attachments in Chinese. Reply in text only.
"""


def available():
    return find_client("agy", BINARY) is not None


def _environment():
    allowed = {"HOME", "USER", "LOGNAME", "PATH", "TMPDIR", "LANG", "LC_ALL", "SHELL",
               "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
    if os.name == "nt":
        allowed.update(WINDOWS_ENV)
    return {key: value for key, value in os.environ.items() if key.upper() in allowed}


def _session_id(value):
    try:
        parsed = str(UUID(value))
        return parsed if parsed == value else None
    except (ValueError, AttributeError, TypeError):
        return None


def _transcript_images(transcript, roots):
    """Only accept media from the tool result immediately after generate_image."""
    waiting_for_image = False
    prompt = None
    with transcript.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                event = json.loads(line)
            except ValueError:
                waiting_for_image = False
                continue
            if not isinstance(event, dict):
                waiting_for_image = False
                continue
            if event.get("type") == "PLANNER_RESPONSE":
                calls = event.get("tool_calls") or []
                waiting_for_image = isinstance(calls, list) and any(
                    isinstance(call, dict) and call.get("name") == "generate_image" for call in calls)
                # In the compact transcript tool_calls can contain shortened strings.
                prompt = None
                truncated = any(isinstance(field, str) and field.startswith("tool_calls")
                                for field in event.get("truncated_fields") or [])
                if waiting_for_image and len(calls) == 1 and not truncated:
                    args = calls[0].get("args")
                    if isinstance(args, dict):
                        value = args.get("Prompt")
                        # Compact logs serialize string arguments as JSON literals.
                        # Full logs already contain the exact input, including any
                        # quote characters intentionally supplied by the agent.
                        if (transcript.name == "transcript.jsonl" and isinstance(value, str)
                                and value.startswith('"')):
                            try:
                                value = json.loads(value)
                            except ValueError:
                                value = None
                        if isinstance(value, str) and value.strip():
                            prompt = value
                continue
            if not waiting_for_image or event.get("type") != "GENERIC" or event.get("status") != "DONE":
                continue
            for media in event.get("media", []):
                parts = urlsplit(media.get("uri", ""))
                if parts.scheme != "file" or parts.netloc:
                    continue
                path = Path(url2pathname(parts.path))
                if path.parent not in roots or path.resolve() != path or not path.is_file():
                    continue
                ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(media.get("mime_type"))
                if ext and 0 < path.stat().st_size <= MAX_IMAGE_BYTES:
                    yield path, ext, prompt
            waiting_for_image = False


def _artifact(session, sub_sessions):
    roots = {BRAIN / item for item in (session, *sub_sessions) if item}
    images = {}
    for root in roots:
        logs = root / ".system_generated/logs"
        for name in ("transcript_full.jsonl", "transcript.jsonl"):
            path = logs / name
            if not path.is_file() or path.resolve() != path:
                continue
            for image, ext, prompt in _transcript_images(path, roots):
                prompts = images.setdefault((image, ext), {})
                if prompt:
                    prompts.setdefault(name, set()).add(prompt)
    if len(images) > 1:
        raise RuntimeError("Antigravity 返回了多张图片，本轮没有自动选定其中一张。")
    if images:
        (path, ext), records = next(iter(images.items()))
        prompts = records.get("transcript_full.jsonl") or records.get("transcript.jsonl", set())
        return path, ext, next(iter(prompts)) if len(prompts) == 1 else None
    return None


def _reply(text):
    # Keep useful labels while removing device-local artifact destinations.
    return re.sub(r'!?\[([^\]]*)\]\(file://[^)]*\)', r'\1', text)


def _error(message):
    lower = message.lower()
    if any(word in lower for word in ("authenticat", "login", "sign in", "logged in", "unauth")):
        return "Antigravity CLI 需要登录。请在系统终端运行 agy，使用自己的 Google 会员账号登录后重试。"
    if any(word in lower for word in ("resource_exhausted", "rate limit", "quota", "capacity")):
        return "Antigravity 当前额度或服务容量不足。画布已关闭超额积分，稍后可重试。"
    if any(word in lower for word in ("timeout", "deadline", "timed out")):
        return "Antigravity 响应超时，请重试。"
    return "Antigravity 调用失败，请检查网络和 CLI 的 Google 登录状态后重试。"


def image_tool_inputs(files, workspace):
    # The membership tool accepts three paths. The annotated base contains the
    # whole original. The remaining slots carry every selected detail in order.
    base = next((p for p in files if p.name == "base-sketch.png"), None)
    if base is None:
        base = next((p for p in files if p.stem == "base"), None)
    crops = [p for p in files if re.fullmatch(r"reference(?:-[0-9]+)?-detail\.png", p.name)]
    inputs = [base] if base else []
    notes = []
    if len(inputs) + len(crops) > 3:
        for sheet, numbers in render_reference_sheets(crops, workspace, max_sheets=2):
            inputs.append(sheet)
            labels = "、".join(f"#{n}" for n in numbers)
            notes.append(f"{sheet.name} 包含参考 {labels}，按画布上的编号取用各格，只在最终产品上体现指定细节。")
    else:
        inputs.extend(crops)
    if not inputs:
        inputs = files
    paths = json.dumps([str(p) for p in inputs], ensure_ascii=False)
    notes.append("本轮如需出图，使用下列 ImagePaths：" + paths)
    return "\n".join(notes)


def run(*, workspace, prompt, images, on_text, want_image, text_only=False, planning=False):
    workspace = Path(workspace).resolve()
    binary = find_client("agy", BINARY)
    if not binary:
        raise RuntimeError("未找到本机 Antigravity CLI，请先安装并登录。")
    files = [Path(item).resolve(strict=True) for item in images]
    if any(not item.is_file() or not item.is_relative_to(workspace) for item in files):
        raise ValueError("Antigravity 仅接收本轮工作区里的素材。")
    persona = workspace / ".agents/agents/studio-canvas.md"
    persona.parent.mkdir(parents=True, exist_ok=True)
    role = PERSONA
    if text_only:
        role = PLAN_PERSONA if planning else DISCUSSION_PERSONA
    persona.write_text(role, encoding="utf-8")

    image_note = ("本轮明确要求出图，现在调用内置 generate_image 生成一张。" if want_image else
                  "按本轮用户原意：讨论时只回复文字，明确要求生成或改图时调用内置 generate_image。")
    attachments = "\n".join(str(item) for item in files)
    message = prompt
    if text_only and files and not planning:
        message = f"本轮可查阅的素材：\n{attachments}\n\n{prompt}"
    elif not text_only:
        tool_inputs = image_tool_inputs(files, workspace) if files else ""
        message = f"本轮可查阅的素材：\n{attachments}\n\n{prompt}\n\n{tool_inputs}\n{image_note}"
    settings = SETTINGS
    if text_only:
        settings = dict(SETTINGS, permissions={"deny": [*SETTINGS["permissions"]["deny"], "generate_image(*)"]})
    argv = [binary, "--agent", "studio-canvas", "--settings", json.dumps(settings),
            "--sandbox", "--disable-slash-commands", "--print-timeout", "6m",
            "--output-format", "stream-json"]

    # A long design history can exceed Windows' command-line length limit.
    with (tempfile.TemporaryFile() if os.name == "nt" else nullcontext(subprocess.DEVNULL)) as input_stream:
        if os.name == "nt":
            argv.extend(["--input-format", "stream-json"])
            event = {"event": "user", "message": {"content": message}}
            input_stream.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
            input_stream.seek(0)
        else:
            argv.extend(["-p", message])
        return _run_client(argv, workspace, input_stream, on_text, want_image)


def _run_client(argv, workspace, input_stream, on_text, want_image):
    session, sub_sessions, generation_started = None, set(), False
    visible, final = "", {}
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
        argv, cwd=workspace, env=_environment(), stdin=input_stream,
        stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8",
        errors="replace", **process_options(),
    ) as proc:
        deadline = threading.Timer(380, stop_process_tree, args=(proc,))
        deadline.daemon = True
        deadline.start()
        try:
            for line in proc.stdout:
                event = json.loads(line)
                if event.get("event") == "init":
                    session = _session_id(event.get("conversation_id"))
                elif event.get("event") == "result":
                    final = event.get("result", {})
                elif event.get("event") == "step_update":
                    step = event.get("step_update", {})
                    if step.get("step_type") == "agent_response":
                        visible += step.get("text_delta", "")
                        if visible:
                            on_text(_reply(visible))
                    if step.get("tool_name") == "generate_image":
                        generation_started = True
                    for child in step.get("subagent_info", {}).get("subagents", []):
                        child_id = _session_id(child.get("conversation_id"))
                        if child.get("type_name") == "image-generator" and child_id:
                            sub_sessions.add(child_id)
                            generation_started = True
            exit_code = proc.wait()
        finally:
            deadline.cancel()
            if proc.poll() is None:
                stop_process_tree(proc)
        if exit_code or final.get("status") != "SUCCESS" or not session or final.get("conversation_id") != session:
            errors.seek(0)
            diagnostic = str(final.get("error", "")) + errors.read(16384).decode(errors="replace")
            raise RuntimeError(_error(diagnostic))

    artifact = _artifact(session, sub_sessions) if generation_started or want_image else None
    if artifact:
        source, ext, prompt = artifact
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=workspace, delete=False) as tmp:
                temp_path = Path(tmp.name)
                with source.open("rb") as original:
                    shutil.copyfileobj(original, tmp)
            publish_image(workspace, temp_path, ext, prompt)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
    elif want_image or generation_started:
        raise RuntimeError("Antigravity 没有返回本轮生图工具的有效图片，可重试。")
    return _reply(final.get("response") or visible).strip()
