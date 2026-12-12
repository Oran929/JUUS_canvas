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
        ]:
            with self.subTest(text=text):
                self.assertRegex(text, variant_plan.MULTIPLE)
                self.assertEqual(variant_plan.batch_request(text), (True, count))
                with self.assertRaises(ValueError):
                    variant_plan.parse_plan('{"action":"normal"}', text)
                with self.assertRaises(ValueError):
                    variant_plan.parse_plan(briefs(count + 1), text)
                result = variant_plan.parse_plan(briefs(count), text)
                self.assertEqual(len(result["variants"]), count)

    def test_discussion_inputs_and_explicit_collages_can_stay_single(self):
        for text in [
            "三种进化各出一个方案，先讨论优缺点，不要出图",
            "想看三个方向的提示词",
            "帮我看看这三个方案有什么不同",
            "我想看更多方向，先给点建议，暂时不需要图片",
            "参考我发的三张图，生成一个设计",
            "把三个方向排在同一张图里",
            "给我一张拼图，放三个方案",
            "只看一款，把三个方向的特点融合在一个产品上",
        ]:
            with self.subTest(text=text):
                plan = variant_plan.parse_plan('{"action":"normal"}', text)
                self.assertEqual(plan["action"], "normal")

    def test_direct_image_mode_and_selected_base_inform_the_planner(self):
        turn = {"text": "三个方向", "mode": "image"}
        prompt = variant_plan.planning_prompt(turn, [], {"label": "A", "variantTitle": "折叠支架"})
        self.assertIn("A 折叠支架", prompt)
        self.assertIn("恰好 3 项", prompt)
        with self.assertRaises(ValueError):
            variant_plan.parse_plan('{"action":"normal"}', turn["text"], mode="image")
