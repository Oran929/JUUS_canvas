"""Install entirely under the current Windows profile. Run with bundled Python."""
import ctypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import winreg


def set_protocol_value(subkey, name, value):
    path = r"Software\Classes\juustudio-canvas"
    if subkey:
        path += "\\" + subkey
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def main():
    package = Path(__file__).resolve().parent
    product = Path(os.environ["LOCALAPPDATA"]) / "Juu Studio Canvas"
    versions = product / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    build_id = (package / "build-id.txt").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{16}", build_id):
        raise RuntimeError("安装包版本信息无效，请重新下载安装包。")
    target = versions / build_id
    if not target.is_dir():
        with tempfile.TemporaryDirectory(dir=versions) as work:
            staged = Path(work) / build_id
            shutil.copytree(package / "runtime", staged / "runtime")
            shutil.copytree(package / "app", staged / "app")
            subprocess.run([str(staged / "runtime/python.exe"), "-B", "-c",
                            "import canvas_update, server; from PIL import Image, _webp; import PIL._imaging"],
                           check=True)
            try:
                staged.rename(target)
            except FileExistsError:
                pass  # A simultaneous installation finished first.
    runtime = target / "runtime/python.exe"
    service = target / "app/launch.py"
    # The protocol always performs one fixed action. Avoid passing arbitrary URL
    # text to the command line or through a command shell.
    command = f'"{runtime}" -B "{service}"'
    set_protocol_value("", "", "URL:Juu Studio Canvas")
    set_protocol_value("", "URL Protocol", "")
    set_protocol_value(r"shell\open\command", "", command)
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
    menu = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
    menu.mkdir(parents=True, exist_ok=True)
    (menu / "Juu Studio Canvas.url").write_text(
        "[InternetShortcut]\nURL=juustudio-canvas://open\n", encoding="ascii")
    print("画布已安装。请保留打开的画布服务窗口，关闭它即可停止服务。")
    print("如果旧版服务仍在运行，请关闭旧版窗口，再从开始菜单打开 Juu Studio Canvas。")
    os.startfile("juustudio-canvas://open")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"画布安装失败：{error}")
