"""Ephemeral integration server for smoke_agent_choices.cjs. Never invokes a real CLI."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
from test_prompt_nodes import png


class FakeProvider:
    def __init__(self, name, root):
        self.name = name
        self.root = root
        self.calls = 0

    def status(self):
        offline = (self.root / f"{self.name}.offline").exists()
        return {"available": not offline, "reason": "模拟未接通" if offline else ""}

    def run(self, *, workspace, prompt, text_only=False, **_):
        self.calls += 1
        with (self.root / "calls.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps([self.name, text_only, prompt], ensure_ascii=False) + "\n")
        if text_only:
            if "生成一张收纳盒" in prompt:
                return json.dumps({"action": "image", "instruction": "紫色收纳盒，保留圆角"})
            return "检查带膜尺寸，并保留四角空间。"
        red = (90 if self.name == "Codex" else 40) + self.calls
        (workspace / "result.png").write_bytes(png(red, 64, 64))
        (workspace / "result.prompt.txt").write_text("测试图 " + self.name, encoding="utf-8")
        return "已交付试验图"


def main():
    # All files including the skill and the images are disposable fixtures.
    with tempfile.TemporaryDirectory(prefix="juu-route-") as tmp:
        root = Path(tmp)
        skills = root / "skills"
        skill = skills / "product-fit-validation"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: product-fit-validation\ndescription: 产品配合与尺寸验证\n---\n"
            "# 产品配合与尺寸验证\n\n检查试件，保留四角。SKILL_SENTINEL\n", encoding="utf-8")
        os.environ["JUUS_SKILLS_DIR"] = str(skills)
        server.PROVIDERS = {name: FakeProvider(name, root) for name in ("Codex", "Antigravity")}
        with server.LocalHTTPServer(("127.0.0.1", 0), server.Handler) as http:
            http.workspace = server.Workspace(root / "canvas", None)
            http.workspace.active().rename("卡夹试装")
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            print(json.dumps({"url": f"http://127.0.0.1:{http.server_port}/", "root": tmp}), flush=True)
            try:
                sys.stdin.read()
            finally:
                http.shutdown()
                worker.join()
                http.workspace.lock_file.close()


if __name__ == "__main__":
    main()
