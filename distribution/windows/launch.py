"""Open this user's canvas; incoming links cannot supply server arguments."""
import ctypes
import os
from pathlib import Path
import canvas_update


if __name__ == "__main__":
    ctypes.windll.kernel32.SetConsoleTitleW("Juu Studio Canvas · 关闭此窗口即可停止画布")
    data_dir = Path(os.environ["LOCALAPPDATA"]) / "Juu Studio Canvas/data"
    try:
        canvas_update.launch(Path(__file__).resolve().parent, data_dir.parent,
                             ["--open", "--blank", "--port", "18766", "--data-dir", str(data_dir)])
    except (RuntimeError, OSError, ValueError) as error:
        ctypes.windll.user32.MessageBoxW(None, str(error), "画布启动失败", 0x10)
        raise SystemExit(1)
