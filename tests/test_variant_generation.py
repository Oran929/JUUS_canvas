"""Exercise a selected base through planning, separate deliveries and reload."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

import server

if __package__:
    from .test_prompt_nodes import png
else:
    from test_prompt_nodes import png


REQUEST = "以 A 作为底，参考超进化、极巨化、太晶化，三种进化各出一个方案 再给我看看"
TITLES = ["超进化", "极巨化", "太晶化"]
VARIANTS = [{"title": title, "instruction": f"以{title}为灵感修改外壳"} for title in TITLES]
BATCH = {"action": "batch", "variants": VARIANTS}
NORMAL = {"action": "normal"}


class VariantGenerationTests(unittest.TestCase):
    def run_request(self, plans, fail_at=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        canvas = server.Canvas(root, use_lock=False)
        base = canvas.add_upload(png(10), "image/png")
        position = {"x": 12, "y": 610}
        canvas.set_node_position({"projectId": canvas.project_id, "nodeId": base["id"], "position": position})
        request = {"id": str(uuid.uuid4()), "agent": "Antigravity", "mode": "auto",
                   "baseId": base["id"], "text": REQUEST}
        self.generations = []
        replies = iter(plans)

        def run(*, workspace, prompt, images, want_image, text_only=False, **kwargs):
            if text_only:
                return json.dumps(next(replies), ensure_ascii=False)
            self.generations.append((prompt, [p.read_bytes() for p in images], want_image))
            index = len(self.generations)
            if index == fail_at:
                raise RuntimeError("本方向生图失败")
            (workspace / "result.png").write_bytes(png(index))
            (workspace / "result.prompt.txt").write_text(f"提示词 {index}", encoding="utf-8")
            return "已交付"

        provider = Mock()
        provider.status.return_value = {"available": True}
        provider.run.side_effect = run
        with patch.dict(server.PROVIDERS, {"Antigravity": provider}), patch.object(server.threading.Thread, "start"):
            canvas.run_turn(canvas.chat(request))
        self.assertEqual(provider.run.call_count - len(self.generations), len(plans))
        self.reopened = server.Canvas(root, use_lock=False)
        nodes = self.reopened.state["nodes"]
        self.assertEqual(nodes[0], dict(base, boardPosition=position))
        self.children = nodes[1:]
        self.assertEqual(self.reopened.image_path(base["id"]).read_bytes(), png(10))
        self.assertTrue(all(node["parentId"] == base["id"] for node in self.children))
        return self.reopened.state["turns"][0]

    def test_replans_single_image_as_three_independent_siblings(self):
        turn = self.run_request([NORMAL, BATCH])
        self.assertEqual(turn["status"], "done", turn.get("error"))
        self.assertEqual(len(self.generations), 3)
        for title, (prompt, images, want_image) in zip(TITLES, self.generations):
            self.assertTrue(want_image)
            self.assertEqual(images, [png(10)])
            self.assertEqual([name for name in TITLES if name in prompt], [title])
        self.assertEqual([node["label"] for node in self.children], ["A1", "A2", "A3"])
        self.assertEqual([node["variantTitle"] for node in self.children], TITLES)
        self.assertEqual([node["generationPrompt"] for node in self.children], ["提示词 1", "提示词 2", "提示词 3"])
        self.assertEqual(len(set(turn["resultIds"])), 3)
        self.assertEqual(turn["resultIds"], [node["id"] for node in self.children])
        self.assertEqual(turn["resultIds"], [v["resultId"] for v in turn["variants"]])
        self.assertEqual([self.reopened.image_path(key).read_bytes() for key in turn["resultIds"]],
                         [png(1), png(2), png(3)])

    def test_bad_count_after_replanning_never_falls_back_to_a_collage(self):
        turn = self.run_request([NORMAL, {"action": "batch", "variants": VARIANTS[:2]}])
        self.assertEqual(turn["status"], "error")
        self.assertFalse(self.generations)
        self.assertFalse(self.children)

    def test_one_failure_keeps_both_other_images_on_the_original_base(self):
        turn = self.run_request([BATCH], fail_at=2)
        self.assertEqual(turn["status"], "error")
        self.assertEqual([v["status"] for v in turn["variants"]], ["done", "error", "done"])
        self.assertIsNone(turn["variants"][1]["resultId"])
        self.assertEqual([node["variantTitle"] for node in self.children], [TITLES[0], TITLES[2]])
        self.assertEqual(turn["resultIds"], [node["id"] for node in self.children])
        self.assertEqual([self.reopened.image_path(key).read_bytes() for key in turn["resultIds"]],
                         [png(1), png(3)])
