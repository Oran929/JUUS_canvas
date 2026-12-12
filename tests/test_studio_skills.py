"""Local skill selection, provider-neutral guidance and path boundaries."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from features import studio_skills as skills


class StudioSkillsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home / "skills"
        env = patch.dict(os.environ, JUUS_SKILLS_DIR=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.write("project-grill", "共脑", "每次只推进一个问题。")
        self.write("design-reference-cards", "形象与风格提取", "区分要保留的和可以换的。")
        self.write("product-fit-validation", "产品配合与尺寸验证", "卡夹带膜通过不能代替评级卡带膜试装。")

    def write(self, name, title, body):
        path = self.root / name / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nname: {name}\ndescription: {title}说明\n---\n\n# {title}\n\n{body}",
                        encoding="utf-8")
        return path

    def test_sources_and_metadata(self):
        self.assertEqual(skills.catalog()[0], {"name": "design-reference-cards", "title": "形象与风格提取",
                                                "description": "形象与风格提取说明"})
        os.environ["JUUS_SKILLS_DIR"] = str(self.home / "missing")
        self.assertEqual(skills.catalog(), [])
        del os.environ["JUUS_SKILLS_DIR"]
        with patch.object(Path, "home", return_value=self.home), \
                patch.object(skills, "__file__", str(self.home / "app" / "features" / "studio_skills.py")):
            user_root = self.home / "Juu_Studio" / "JUUS_Skills" / "skills"
            user_root.mkdir(parents=True)
            self.assertEqual(skills._root(), user_root)
            sibling = self.home / "JUUS_Skills" / "skills"
            sibling.mkdir(parents=True)
            self.assertEqual(skills._root(), sibling)

    def test_inference_and_override(self):
        for text, name in [
            ("调用共脑，帮我梳理取舍", "project-grill"),
            ("请提取这张图的风格", "design-reference-cards"),
            ("试装时卡槽发紧", "product-fit-validation"),
            ("用$product-fit-validation 复核", "product-fit-validation"),
            ("/design-reference-cards 提取卡槽的造型", "design-reference-cards"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(skills.resolve("auto", text), [name])
        self.assertEqual(skills.resolve("auto", "只把颜色改成紫色"), [])
        self.assertEqual(skills.resolve("auto", "https://example.org/project-grill"), [])
        self.assertEqual(skills.resolve("none", "用 $project-grill"), [])
        self.assertEqual(skills.resolve("project-grill", "做风格卡"), ["project-grill"])
        self.assertEqual(skills.resolve("auto", "$project-grill /design-reference-cards $project-grill"),
                         ["project-grill", "design-reference-cards"])
        self.assertEqual(skills.context([]), "")

    def test_discover_and_refresh_future_skill_without_installing_into_either_cli(self):
        path = self.write("palette", "选配色", "检查明度。")
        for text in ("帮我选配色", "$palette", "/palette"):
            self.assertEqual(skills.resolve("auto", text), ["palette"])
        self.assertIn("检查明度", skills.context(["palette"]))
        self.write("palette", "选配色", "检查对比度。")
        self.assertIn("检查对比度", skills.context(["palette"]))
        path.unlink()
        with self.assertRaises(ValueError):
            skills.context(["palette"])

    def test_folded_description_and_discussion_only(self):
        path = self.write("project-grill", "共脑", """### 每次只推进一个问题
1. 接续讨论。
3. 写入工作台。
## 让下次对话接得上
保存到文件。""")
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("共脑说明", ">-\n  讨论并\n  作出决定。"), encoding="utf-8")
        item = next(item for item in skills.catalog() if item["name"] == "project-grill")
        self.assertEqual(item["description"], "讨论并 作出决定。")
        result = skills.context(["project-grill"])
        self.assertIn("接续讨论", result)
        self.assertNotIn("写入工作台", result)
        self.assertNotIn("保存到文件", result)

    def test_invalid_choices_do_not_fall_back(self):
        for name in ("../project-grill", "other", None, ["project-grill"]):
            with self.subTest(name=name), self.assertRaises(ValueError):
                skills.resolve(name, "请用共脑")
            with self.subTest(name=name), self.assertRaises(ValueError):
                skills.context([name])
        for text in ("/missing-skill", "请用 $missing-skill"):
            with self.assertRaises(ValueError):
                skills.resolve("auto", text)

    def test_only_read_selected_instructions(self):
        self.write("palette", "选配色", """按[参考](../secret.txt)核对。
https://example.org/private
/Users/example/private
```sh
do-not-run.sh
```
""" + "蓝色" * 10000)
        result = skills.context(["palette"])
        self.assertIn("按参考核对", result)
        self.assertLess(len(result), 2100)
        for value in ("共脑", "带膜", "secret", "do-not-run", "private", str(self.home)):
            self.assertNotIn(value, result)

    def test_ignore_invalid_names_mismatched_headers_and_links(self):
        self.write("auto", "自动", "不应加载")
        self.write("bad", "错误", "不应加载").write_text(
            "---\nname: another\ndescription: mismatch\n---\nbody", encoding="utf-8")
        self.write("invalid", "错误", "不应加载").write_bytes(b"\xff")
        self.write("large", "过大", "x" * (skills._MAX_BYTES + 1))
        self.assertEqual(len(skills.catalog()), 3)
        outside = self.home / "outside"
        outside.mkdir()
        external = outside / "SKILL.md"
        external.write_text("---\nname: outside\ndescription: leak\n---\ncontent", encoding="utf-8")
        try:
            (self.root / "outside").symlink_to(outside, target_is_directory=True)
            (self.root / "linked").mkdir()
            (self.root / "linked" / "SKILL.md").symlink_to(external)
        except OSError as error:
            self.skipTest(str(error))
        self.assertEqual(len(skills.catalog()), 3)
        self.assertNotIn("linked", dict(skills._files()))
        with self.assertRaises(ValueError):
            skills.context(["outside"])


if __name__ == "__main__":
    unittest.main()
