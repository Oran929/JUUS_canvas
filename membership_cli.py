"""Launch native, per-user AI clients from a desktop-started canvas."""
import os
from pathlib import Path
import shutil
import signal
import subprocess


def find_client(name, bundled=None):
    home = Path.home()
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
        # A .cmd shim would pass model arguments through cmd.exe. Use the native
        # binary provided by the official installers instead.
        executable = name + ".exe"
        install = local / ("agy/bin" if name == "agy" else "Programs/OpenAI/Codex/bin")
        candidates = [shutil.which(executable), install / executable]
        if name == "codex" and not any(p and Path(p).is_file() for p in candidates):
            # The npm installer normally exposes only codex.cmd in its bin folder.
            # Locate its native platform package without executing the shell shim.
            shim = shutil.which("codex.cmd")
            npm = Path(shim).parent if shim else Path(os.environ.get("APPDATA") or home / "AppData/Roaming") / "npm"
            packages = npm / "node_modules/@openai"
            for cpu, target in (("x64", "x86_64"), ("arm64", "aarch64")):
                platform = f"codex-win32-{cpu}"
                for base in (packages / "codex/node_modules/@openai" / platform,
                             packages / platform, packages / "codex"):
                    vendor = base / "vendor" / f"{target}-pc-windows-msvc"
                    candidates.extend((vendor / "bin/codex.exe", vendor / "codex/codex.exe"))
    else:
        candidates = [bundled, shutil.which(name), home / ".local/bin" / name,
                      Path("/opt/homebrew/bin") / name, Path("/usr/local/bin") / name]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


WINDOWS_ENV = {"SYSTEMROOT", "WINDIR", "COMSPEC", "USERPROFILE", "USERNAME",
               "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
               "PROGRAMFILES", "PROGRAMFILES(X86)", "PATHEXT", "TEMP", "TMP"}


def process_options():
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def stop_process_tree(proc):
    if proc.poll() is not None:
        return
    if os.name == "nt":
        taskkill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
        try:
            subprocess.run([str(taskkill), "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=10, **process_options())
        finally:
            if proc.poll() is None:
                proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def publish_image(workspace, temp_image, ext, prompt):
    """The image is the commit marker: publish both metadata files before it."""
    lock = workspace / ".publish-result.lock"
    try:
        lock.touch(exist_ok=False)
    except FileExistsError:
        raise RuntimeError("另一项生成正在交付到这个目录。") from None
    created = []
    try:
        if any((workspace / ("result" + suffix)).exists()
               for suffix in (".png", ".jpg", ".jpeg", ".webp", ".prompt.txt", ".prompt.source")):
            raise RuntimeError("该工作目录已有生成结果。")
        if prompt:
            for name, value in (("result.prompt.txt", prompt), ("result.prompt.source", "tool-call")):
                path = workspace / name
                with path.open("xb") as stream:
                    created.append(path)
                    stream.write(value.encode("utf-8"))
        os.link(temp_image, workspace / ("result" + ext))
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    finally:
        lock.unlink(missing_ok=True)
