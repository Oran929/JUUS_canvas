"""Require one brief per requested output without counting references as outputs."""
import json
import unittest

import variant_plan


def briefs(count):
    return json.dumps({"action": "batch", "variants": [
        {"title": str(i), "instruction": f"做第 {i} 款的独立设计"} for i in range(count)
    ]})


class VariantPlanTests(unittest.TestCase):
    def test_exploring_a_base_needs_independent_images(self):
        for text, count in [
            ("以 A 为基底，想要看更多的方向", 3),
            ("再看几个方向", 3),
            ("以 A 为底，三个方向三张图。", 3),
            ("以 A 为底，再出 A1、A2、A3", 3),
            ("三种进化各出一个方案，不要把它们融在同一张图片里", 3),
            ("再给我更多的方向，红色和蓝色两种即可", 2),
            ("给我 4 个不同的方向，每个出一张图", 4),
            ("以 A 为底，生成两款设计", 2),
            ("三个方向，每个方向各出一张", 3),
            ("三个不同的方向分别生成一张图", 3),
            ("三个方向分别出图，不要拼在同一张", 3),
            ("三个方向，每个方向只出一张", 3),
            ("三个方向每方向出一张", 3),
            ("不要画背景，给我三个方向", 3),
            ("不用画成一张对比图，生成三张", 3),
            ("给我三个方向，不要出图案", 3),
        ]:
            with self.subTest(text=text):
                self.assertFalse(variant_plan.text_only_request(text))
                self.assertFalse(variant_plan.single_output_request(text))
                self.assertRegex(text, variant_plan.MULTIPLE)
                self.assertEqual(variant_plan.batch_request(text), (True, count))
                with self.assertRaises(ValueError):
                    variant_plan.parse_plan('{"action":"normal"}', text)
                with self.assertRaises(ValueError):
                    variant_plan.parse_plan(briefs(count + 1), text)
                result = variant_plan.parse_plan(briefs(count), text)
                self.assertEqual(len(result["variants"]), count)

    def assert_no_batch(self, text):
        for mode in ("auto", "image"):
            self.assertEqual(variant_plan.batch_request(text, mode), (False, None))
            prompt = variant_plan.planning_prompt({"text": text, "mode": mode}, [])
            self.assertIn('{"action":"normal"}', prompt)
            self.assertNotIn("batch", prompt)
            self.assertEqual(variant_plan.parse_plan('{"action":"normal"}', text, mode=mode)["action"], "normal")
            with self.assertRaises(ValueError):
                variant_plan.parse_plan(briefs(3), text, mode=mode)

    def test_explicit_no_image_overrides_a_batch_plan(self):
        for text in [
            "给我三个方案，不出图",
            "以 A 为底，给我三个方案，先不要画",
            "先给我三个方向，暂不出图。",
            "给我三个方案，等我确定了再出图",
            "给我三个方案，先不要生成任何图片",
            "三种进化各出一个方案，先讨论优缺点，不要出图",
            "只要文字说明，给我三个方向",
            "我想看更多方向，先给点建议，暂时不需要图片",
        ]:
            with self.subTest(text=text):
                self.assertTrue(variant_plan.text_only_request(text))
                self.assert_no_batch(text)

    def test_explicit_single_output_overrides_reference_count(self):
        for text in [
            "以A为底，参考这三个方案，生成一张新图",
            "参考三个方案，生成一张图",
            "生成 1 张图，用这三个方向做参考",
            "参考三个不同的设计生成一款产品",
            "参考我发的三张图，生成一个设计",
            "把三个方向排在同一张图里",
            "帮我把三个方向都放在同一张图里",
            "给我一张拼图，放三个方案",
            "只看一款，把三个方向的特点融合在一个产品上",
        ]:
            with self.subTest(text=text):
                self.assertFalse(variant_plan.text_only_request(text))
                self.assertTrue(variant_plan.single_output_request(text))
                self.assert_no_batch(text)

    def test_ambiguous_discussion_inputs_leave_the_choice_to_the_planner(self):
        for text in [
            "想看三个方向的提示词",
            "帮我看看这三个方案有什么不同",
        ]:
            with self.subTest(text=text):
                self.assertFalse(variant_plan.text_only_request(text))
                self.assertFalse(variant_plan.single_output_request(text))
                plan = variant_plan.parse_plan('{"action":"normal"}', text)
                self.assertEqual(plan["action"], "normal")

    def test_direct_image_mode_and_selected_base_inform_the_planner(self):
        turn = {"text": "三个方向", "mode": "image"}
        prompt = variant_plan.planning_prompt(turn, [], {"label": "A", "variantTitle": "折叠支架"})
        self.assertIn("A 折叠支架", prompt)
        self.assertIn("恰好 3 项", prompt)
        with self.assertRaises(ValueError):
            variant_plan.parse_plan('{"action":"normal"}', turn["text"], mode="image")
