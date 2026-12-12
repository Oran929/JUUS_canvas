"""Real turn state machine, disposable skills, no account or external calls."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

import server
import variant_plan
if __package__:
    from .test_prompt_nodes import png
else:
    from test_prompt_nodes import png


class RoutingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.canvas = server.Canvas(self.root, use_lock=False)
        self.base = self.canvas.add_upload(png(1), "image/png")
        self.calls = []
        self.reply = '{"action":"image","instruction":"按参考做紫色，保留四角"}'
        self.providers = {}
        for name in ("Antigravity", "Codex"):
            provider = self.providers[name] = Mock()
            provider.status.return_value = {"available": True, "reason": ""}
            provider.run.side_effect = lambda name=name, **kwargs: self.run_call(name, **kwargs)
        skills = self.root / "skills"
        for name in ("product-fit-validation", "project-grill", "design-reference-cards"):
            path = skills / name
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: 测试\n---\n# 工作室技能\n方法-{name}", encoding="utf-8")
        for mocked in (patch.dict(os.environ, {"JUUS_SKILLS_DIR": str(skills)}),
                       patch.dict(server.PROVIDERS, self.providers), patch.object(server.threading.Thread, "start")):
            mocked.start()
            self.addCleanup(mocked.stop)

    def run_call(self, name, **kwargs):
        self.calls.append((name, kwargs))
        if kwargs.get("text_only"):
            return self.reply
        (kwargs["workspace"] / "result.png").write_bytes(png(2 + len(self.calls)))
        return "完成"

    def request(self, **fields):
        return {"id": str(uuid.uuid4()), "agent": "Codex", "imageAgent": "Antigravity",
                "text": "画一张带膜卡夹设计图", "mode": "auto", "baseId": self.base["id"], **fields}

    def send(self, **fields):
        payload = self.request(**fields)
        self.canvas.run_turn(self.canvas.chat(payload))
        return self.canvas.chat(payload)

    def test_four_pairs_direct_skip_main_and_record_executor_and_skills(self):
        for main in self.providers:
            for target in self.providers:
                for skill in ("product-fit-validation", "design-reference-cards", "project-grill"):
                    with self.subTest(main=main, target=target, skill=skill):
                        self.calls.clear()
                        result = self.send(agent=main, imageAgent=target, mode="image", skill=skill)
                        self.assertTrue(result["directImage"])
                        self.assertEqual(result["skills"], [skill])
                        self.assertEqual([name for name, _ in self.calls], [target])
                        args = self.calls[0][1]
                        self.assertTrue(args["want_image"])
                        self.assertIn("方法-" + skill, args["prompt"])
                        self.assertEqual(self.canvas.node(result["resultId"])["source"], target)
                        self.assertEqual(self.canvas.state["tasks"][-1]["mainAgent"], main)
                        self.assertNotIn("activeAgent", result)
        self.assertNotIn("方法-", self.canvas.state_file.read_text(encoding="utf-8"))

    def test_cross_auto_uses_brief_not_raw_chat_and_frees_chat_slot(self):
        old = self.request(mode="auto", agent="Antigravity", text="最初讨论的私有细节")
        del old["imageAgent"]
        self.canvas.save(dict(self.canvas.state, turns=[dict(old, status="done", reply="旧答复")]))
        busy = []
        def check(**kwargs):
            busy.append((self.canvas.agent_busy("Codex"), self.canvas.agent_busy("Antigravity")))
            return self.run_call("Antigravity", **kwargs)
        self.providers["Antigravity"].run.side_effect = check
        result = self.send()
        self.assertEqual([name for name, _ in self.calls], ["Codex", "Antigravity"])
        self.assertEqual(busy, [(False, True)])
        main, draw = [opts for _, opts in self.calls]
        self.assertIn("私有细节", main["prompt"])
        self.assertTrue(main["text_only"])
        self.assertIn("保留四角", draw["prompt"])
        self.assertNotIn("私有细节", draw["prompt"])
        self.assertNotIn("旧答复", draw["prompt"])
        self.assertTrue(draw["want_image"])
        for opts in [main, draw]:
            self.assertIn("方法-product-fit-validation", opts["prompt"])
            self.assertEqual([p.name for p in opts["images"]], ["base.png"])
        self.assertNotEqual(draw["workspace"], main["workspace"])
        self.assertEqual(result["imageBrief"], "按参考做紫色，保留四角")
        self.assertEqual(self.canvas.node(result["resultId"])["source"], "Antigravity")

    def test_same_provider_auto_is_one_call(self):
        result = self.send(imageAgent="Codex", skill="none")
        self.assertEqual([name for name, _ in self.calls], ["Codex"])
        self.assertFalse(self.calls[0][1].get("text_only"))
        self.assertEqual(result["skills"], [])
        self.assertNotIn("方法-", self.calls[0][1]["prompt"])

    def test_no_drawing_when_discussing_or_requesting_only_text(self):
        self.reply = "可以先验证袋角。"
        self.providers["Antigravity"].status.return_value = {"available": False, "reason": "没有生图账号"}
        for mode, text in (("auto", "卡槽顶端怎么设计？"), ("image", "带膜卡夹，先不要画")):
            turn = self.send(mode=mode, text=text)
            self.assertEqual(turn["reply"], self.reply)
            self.assertNotIn("resultId", turn)
        self.assertEqual([name for name, _ in self.calls], ["Codex", "Codex"])
        self.assertTrue(all(opts["text_only"] for _, opts in self.calls))

    def test_direct_no_main_or_historical_context_needed(self):
        self.reply = "私有讨论"
        self.send(text="能介绍一下吗")
        self.providers["Codex"].status.return_value = {"available": False, "reason": "未登录"}
        turn = self.send(mode="image")
        self.assertEqual(turn["status"], "done")
        self.assertNotIn("私有讨论", self.calls[-1][1]["prompt"])

    def test_busy_or_missing_target_does_not_generate_with_other_provider(self):
        self.providers["Antigravity"].status.return_value = {"available": False, "reason": "未接通"}
        unavailable = self.send()
        self.assertEqual(unavailable["error"], "未接通")
        self.assertIn("保留四角", unavailable["imageBrief"])
        self.providers["Antigravity"].status.return_value = {"available": True}
        self.canvas.proposing_agents.add("Antigravity")
        self.assertIn("正忙", self.send()["error"])
        self.assertEqual([name for name, _ in self.calls], ["Codex", "Codex"])
        self.assertTrue(all(opts["text_only"] for _, opts in self.calls))

    def test_comparison_is_not_an_image_plan_even_with_multiple_designs(self):
        self.reply = "第一款更轻。"
        turn = self.send(text="两个方案有什么区别？")
        self.assertEqual(turn["reply"], self.reply)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0][1]["text_only"])
        self.assertFalse(self.calls[0][1].get("planning"))

    def test_no_rebilling_or_fallback_on_generation_error(self):
        payload = self.request()
        provider = self.providers["Antigravity"]
        provider.run.side_effect = RuntimeError("当前额度不足")
        self.canvas.run_turn(self.canvas.chat(payload))
        result = self.canvas.chat(payload)
        self.assertEqual(result["status"], "error")
        self.assertIn("额度", result["error"])
        self.assertEqual(provider.run.call_count, 1)
        self.assertEqual(self.providers["Codex"].run.call_count, 1)
        for args in (dict(imageAgent="Codex"), dict(skill="none")):
            with self.assertRaises(server.RequestError) as error:
                self.canvas.chat(dict(payload, **args))
            self.assertEqual(error.exception.status, 409)

    def test_invalid_input_or_handoff_never_runs_image(self):
        for fields in (dict(imageAgent="other"), dict(imageAgent=[]), dict(skill="unknown")):
            with self.assertRaises(server.RequestError):
                self.canvas.chat(self.request(**fields))
        for self.reply in ('{"action":"image","instruction":""}', '{"action":"image","instruction":',
                           '{"action":"image","instruction":"TEST","agent":"Codex"}'):
            self.assertEqual(self.send()["status"], "error")
        self.assertFalse(self.providers["Antigravity"].run.called)
        self.assertIsNone(variant_plan.handoff_instruction('{"notes":"image"}'))

    def test_cross_batch_planned_by_main_and_generated_by_image_provider(self):
        self.reply = "上次讨论了两种方案"
        self.send(agent="Antigravity", imageAgent="Codex", text="先讨论，不出图")
        self.calls.clear()
        self.reply = json.dumps({"action": "batch", "variants": [
            {"title": color, "instruction": "画" + color} for color in ["红色", "绿色"]]})
        turn = self.send(text="给我两个方案各出一张", skill="design-reference-cards")
        self.assertEqual([name for name, _ in self.calls], ["Codex", "Antigravity", "Antigravity"])
        self.assertIn("上次讨论", self.calls[0][1]["prompt"])
        self.assertTrue(all("方法-design-reference-cards" in call["prompt"] for _, call in self.calls))
        self.assertTrue(all("上次讨论" not in call["prompt"] for _, call in self.calls[1:]))
        self.assertEqual([self.canvas.node(key)["source"] for key in turn["resultIds"]], ["Antigravity"] * 2)
