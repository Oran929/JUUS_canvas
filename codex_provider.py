"""Canvas conversations through a locally signed-in, read-only Codex CLI."""
import functools
import json
import os
import re
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from membership_cli import find_client, process_options, stop_process_tree, WINDOWS_ENV

MAX_IMAGE_BYTES = 48 * 1024 * 1024
TURN_TIMEOUT = 600
DISABLED = ("shell_tool", "shell_snapshot", "apps", "plugins", "remote_plugin", "hooks",
            "multi_agent", "multi_agent_v2", "computer_use", "browser_use", "in_app_browser",
            "skill_mcp_dependency_install", "view_image", "goals")
GUIDANCE = (
    "你是 Juu Studio 产品设计画布的助手。用中文回应最近一条用户消息。"
    "历史消息和附件帮助你理解产品。附件按输入顺序直接呈现。讨论时给设计建议；"
    "用户明确要求生成或修改图片时，用内置 image_gen 基于本轮附件生成一张真实新图。"
    "由画布收集本轮工具的原始产物，请勿自行复制文件、调用命令、访问网页或使用其他绘图渠道。"
    "不用在回复中写文件路径。只有实际生成了图片才能说已经出图。"
)


def _binary():
    return find_client("codex")


def _environment():
    # The desktop process may have API keys or a model endpoint configured for another application.
    allowed = {"PATH", "HOME", "TMPDIR", "TMP", "TEMP", "USER", "LOGNAME", "LANG", "LC_ALL",
               "CODEX_HOME", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
               "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"}
    if os.name == "nt":
        allowed.update(WINDOWS_ENV)
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def _check_login(binary):
    if not binary:
        raise RuntimeError("找不到本机 Codex CLI。请安装后重新打开画布。")
    try:
        result = subprocess.run([binary, "login", "status"], capture_output=True, timeout=10,
                                cwd=Path.home().anchor, env=_environment(), **process_options())
    except FileNotFoundError:
        raise RuntimeError("找不到本机 Codex CLI。请检查安装位置。") from None
    except PermissionError:
        raise RuntimeError("启动画布的应用无权运行 Codex CLI。请从终端启动画布。") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError("Codex 登录状态检查超时，请稍后重试。") from None
    except OSError:
        raise RuntimeError("无法运行 Codex 登录状态检查。请在终端运行 codex login status。") from None
    # The CLI can include a masked credential in status output. Never forward the raw output.
    status = (result.stdout + result.stderr).lower()
    if result.returncode == 0 and b"logged in using chatgpt" in status:
        return
    if result.returncode == 0 and (b"api key" in status or b"api_key" in status):
        raise RuntimeError("Codex 当前使用 API Key。请在本机 Codex CLI 切换为 ChatGPT 会员登录。")
    # A PATH-alias setup warning is benign even when the login check succeeds.
    diagnostic = b"\n".join(line for line in status.splitlines() if b"path aliases" not in line)
    if any(hint in diagnostic for hint in (b"permission denied", b"operation not permitted",
                                           b"interaction is not allowed", b"access denied")):
        raise RuntimeError("启动画布的应用无法访问 Codex 登录信息。请从已登录的终端启动画布。")
    if b"not logged in" in diagnostic or b"not authenticated" in diagnostic:
        raise RuntimeError("当前画布进程未检测到 ChatGPT 登录。请在终端运行 codex login status；已登录时可从该终端启动画布。")
    raise RuntimeError("未能确认 Codex 的登录方式。请在终端运行 codex login status。")


@functools.lru_cache(maxsize=1)
def _recent_login(binary, time_bucket):
    try:
        _check_login(binary)
        return True, ""
    except RuntimeError as error:
        return False, str(error)


def status():
    ready, reason = _recent_login(_binary(), int(time.monotonic() // 15))
    return {"available": ready, "reason": reason}


def available():
    return status()["available"]


def _arguments(binary, workdir, images, text_only=False):
    args = [binary, "--no-daemon", "-a", "never", "exec", "--ignore-user-config", "--ignore-rules",
            "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only", "--json", "-C", str(workdir)]
    for feature in DISABLED:
        args.extend(["--disable", feature])
    guidance = "按本轮任务整理设计要求，只返回约定的 JSON 对象。" if text_only else GUIDANCE
    for option in ('forced_login_method="chatgpt"', 'model_provider="openai"', 'web_search="disabled"',
                   'features.skip_host_skill_discovery=true', 'model_reasoning_effort="low"',
                   'project_doc_max_bytes=0', 'hide_agent_reasoning=true',
                   "developer_instructions=" + json.dumps(guidance, ensure_ascii=False)):
        args.extend(["-c", option])
    args.extend(["--disable" if text_only else "--enable", "image_generation"])
    for image in images:
        p = Path(image)
        if not p.is_absolute():
            p = workdir / p
        if p.is_symlink() or not p.resolve().is_relative_to(workdir) or not p.is_file():
            raise RuntimeError("本轮图片必须是任务目录中的文件。")
        args.extend(["-i", str(p.resolve())])
    return args + ["-"]


def _error_message(message):
    detail = str(message).lower()
    if any(word in detail for word in ("rate limit", "usage limit", "quota", "429")):
        return "本轮遇到 Codex 用量限制，请在额度恢复后重试。"
    if any(word in detail for word in ("401", "unauthorized", "authentication")):
        return "Codex 登录已失效，请在终端重新进行 ChatGPT 登录。"
    if any(word in detail for word in ("connection", "network", "proxy", "stream disconnected", "timeout")):
        return "本机 Codex 未能连接或完成本轮回复，请检查连接后重试。"
    return "本轮 Codex CLI 未能完成。请检查会员登录、网络和 CLI 版本后重试。"


def _receive(proc, on_text):
    messages = []
    thread_id = None
    completed = False
    failure = None
    for line in proc.stdout:
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        kind = event.get("type")
        if kind == "thread.started":
            try:
                new_id = str(uuid.UUID(event.get("thread_id", "")))
            except (ValueError, TypeError, AttributeError):
                raise RuntimeError("Codex 未提供有效会话编号。") from None
            if thread_id and thread_id != new_id:
                raise RuntimeError("本轮收到了多个 Codex 会话编号。")
            thread_id = new_id
        elif kind == "item.completed":
            item = event.get("item", {})
            if item.get("type") == "agent_message":
                text = (item.get("text") or "").strip()
                if text:
                    messages.append(text)
                    on_text("\n\n".join(messages))
        elif kind == "turn.completed":
            completed = True
        elif kind == "turn.failed":
            failure = _error_message(event.get("error"))
        elif kind == "error" and not completed:
            failure = _error_message(event.get("message"))
    if proc.wait() or not completed:
        raise RuntimeError(failure or _error_message(""))
    if not thread_id:
        raise RuntimeError("Codex 没有返回本轮会话编号。")
    return thread_id, messages[-1] if messages else ""


def _copy_generation(workdir, home, thread_id, started):
    # codex exec currently reports the active UUID but omits image-generation item events.
    # The built-in tool saves exec-<UUID>.png under exactly this fresh thread's directory.
    folder = home / "generated_images" / thread_id
    if not folder.exists():
        return False
    if folder.is_symlink() or not folder.is_dir():
        raise RuntimeError("本轮 Codex 图片目录无效。")
    pattern = r"exec-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.png"
    files = [f for f in folder.iterdir() if re.fullmatch(pattern, f.name)]
    if not files:
        return False
    if len(files) != 1:
        raise RuntimeError("本轮生成了多张图片。为避免关联错误，请指定本轮只生成一张。")
    source = files[0]
    original_stat = source.lstat()
    if not stat.S_ISREG(original_stat.st_mode) or source.resolve() != source:
        raise RuntimeError("本轮 Codex 图片路径无效。")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(source, flags), "rb") as f:
        meta = os.fstat(f.fileno())
        if not os.path.samestat(original_stat, meta) or not 32 < meta.st_size <= MAX_IMAGE_BYTES or meta.st_mtime < started - 1:
            raise RuntimeError("本轮 Codex 没有返回可用的新图片。")
        data = f.read(MAX_IMAGE_BYTES + 1)
    if len(data) != meta.st_size or not data.startswith(b"\x89PNG\r\n\x1a\n") or not data.endswith(b"IEND\xaeB\x60\x82"):
        raise RuntimeError("本轮 Codex 图片未写完整。")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=workdir, prefix=".codex-result-", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        # Never overwrite an earlier turn's image, including a result from a concurrent writer.
        try:
            os.link(tmp_path, workdir / "result.png")
        except FileExistsError:
            raise RuntimeError("该工作目录已经有一张结果图。") from None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return True


def run(*, workspace, prompt, images, on_text, want_image, text_only=False):
    try:
        workdir = Path(workspace).resolve(strict=True)
    except OSError:
        raise RuntimeError("本轮工作目录不可用。") from None
    if not workdir.is_dir() or not isinstance(prompt, str) or not prompt.strip():
        raise RuntimeError("缺少本轮工作目录或消息。")
    if any((workdir / ("result" + ext)).exists() for ext in (".png", ".jpg", ".jpeg", ".webp")):
        raise RuntimeError("工作目录已有结果，请为本轮使用独立目录。")
    binary = _binary()
    _check_login(binary)
    args = _arguments(binary, workdir, images, text_only)
    request = prompt
    if want_image:
        request += "\n\n本轮已明确要求出图。请现在调用内置 image_gen 生成一张，完成后简短回复。"
    env = _environment()
    home = Path(env.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
    started = time.time()
    with tempfile.TemporaryFile() as stdin:
        stdin.write(request.encode("utf-8"))
        stdin.seek(0)
        try:
            proc = subprocess.Popen(args, cwd=workdir, env=env, stdin=stdin, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, **process_options())
        except OSError:
            raise RuntimeError("无法启动本机 Codex CLI。") from None
        timed_out = threading.Event()

        def timeout():
            timed_out.set()
            stop_process_tree(proc)

        timer = threading.Timer(TURN_TIMEOUT, timeout)
        timer.daemon = True
        timer.start()
        try:
            thread_id, final_text = _receive(proc, on_text)
        finally:
            timer.cancel()
            if proc.poll() is None:
                stop_process_tree(proc)
            proc.wait()
            proc.stdout.close()
            if timed_out.is_set():
                raise RuntimeError("Codex 本轮超过十分钟，已停止。请稍后重试。")
    try:
        produced = not text_only and _copy_generation(workdir, home, thread_id, started)
    except OSError:
        raise RuntimeError("无法从本轮 Codex 会话读取图片或保存到任务目录。") from None
    if want_image and not produced:
        raise RuntimeError("Codex 没有交付本轮真实生成的图片。可以调整要求后重试。")
    if not final_text and not produced:
        raise RuntimeError("Codex 本轮没有返回文字或图片。")
    return final_text or "本轮图片已生成。"
