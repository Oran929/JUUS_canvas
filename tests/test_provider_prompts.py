import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agy_provider
import codex_provider
from membership_cli import publish_image


def write_lines(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
                    encoding="utf-8")


class ProviderPromptTests(unittest.TestCase):
    def test_codex_text_reply_disables_generation_but_keeps_image_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            base = root / "base.png"
            base.write_bytes(b"source")
            for planning in (False, True):
                args = codex_provider._arguments("codex", root, [] if planning else [base],
                                                 text_only=True, planning=planning)
                self.assertEqual(args[args.index("image_generation") - 1], "--disable")
                self.assertEqual(str(base) in args, not planning)
                self.assertEqual("JSON" in " ".join(args), planning)

    def test_agy_discussion_allows_reading_the_base_without_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            base = root / "base.png"
            base.write_bytes(b"source")
            def check(argv, workspace, stream, on_text, want_image):
                settings = json.loads(argv[argv.index("--settings") + 1])
                self.assertIn("generate_image(*)", settings["permissions"]["deny"])
                self.assertFalse(want_image)
                role = (workspace / ".agents/agents/studio-canvas.md").read_text(encoding="utf-8")
                self.assertIn("read_file", role)
                self.assertNotIn("generate_image", role)
                self.assertNotIn("JSON", role)
                if "-p" in argv:
                    message = argv[argv.index("-p") + 1]
                else:
                    message = json.loads(stream.read())["message"]["content"]
                self.assertIn(str(base), message)
                self.assertIn("先不要画", message)
                return "先比较三个方案。"
            with patch.object(agy_provider, "find_client", return_value="agy"), \
                    patch.object(agy_provider, "_run_client", side_effect=check):
                agy_provider.run(workspace=root, prompt="先不要画", images=[base],
                                 on_text=lambda _: None, want_image=False, text_only=True)

    def test_codex_matches_the_returned_file_to_its_literal_tool_call(self):
        with tempfile.TemporaryDirectory() as directory:
            rollout = Path(directory) / "rollout.jsonl"
            # The installed CLI's raw response items; exec --json omits the image tool arguments.
            prompt = '  A 中的 key: 和 "B"\nsecond line  '
            def image_call(call_id, value):
                code = ("// @exec: {\"yield_time_ms\": 120000}\nconst result = await "
                        "tools.image_gen__imagegen({prompt:" + json.dumps(value) + "}); generatedImage(result);")
                return {"type": "custom_tool_call", "call_id": call_id, "name": "exec", "input": code}
            items = [
                image_call("other", "a different image"),
                {"type": "custom_tool_call_output", "call_id": "other", "output": [
                    {"type": "input_text", "text": "Saved to /tmp/exec-other.png by default."}]},
                image_call("target", prompt),
                {"type": "custom_tool_call_output", "call_id": "target", "output": [
                    {"type": "input_text", "text": "Script running with cell ID g1:12"}]},
                {"type": "function_call", "name": "wait", "arguments": '{"cell_id":"g1:12"}', "call_id": "wait1"},
                {"type": "function_call_output", "call_id": "wait1", "output": [
                    {"type": "input_image", "image_url": "data:image/png;base64,AA=="},
                    {"type": "input_text", "text": "Generated images are saved … /tmp/exec-target.png by default."}]},
            ]
            write_lines(rollout, [{"type": "response_item", "payload": item} for item in items])
            self.assertEqual(codex_provider._rollout_prompt(rollout, "exec-target.png"), prompt)
            self.assertIsNone(codex_provider._rollout_prompt(rollout, "exec-missing.png"))
            dynamic = image_call("dynamic", prompt)
            dynamic["input"] = dynamic["input"].replace(json.dumps(prompt), "someVariable")
            self.assertIsNone(codex_provider._literal_image_prompt(dynamic))
            nested = {"type": "custom_tool_call", "name": "exec",
                      "input": "generatedImage(await tools.image_gen__imagegen("
                               + json.dumps({"prompt": prompt, "transparent_background": False}) + "));"}
            self.assertEqual(codex_provider._literal_image_prompt(nested), prompt)

    def test_agy_pairs_full_arguments_with_the_immediately_following_image(self):
        with tempfile.TemporaryDirectory() as directory:
            brain = Path(directory).resolve()
            session = "11111111-1111-4111-8111-111111111111"
            root = brain / session
            root.mkdir()
            image = root / "result.jpg"
            image.write_bytes(b"testing")
            prompt = " inspect this\n  exact: 原文 "
            call = {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "generate_image", "args": {"ImageName": "diagram", "Prompt": prompt}}]}
            result = {"type": "GENERIC", "status": "DONE", "media": [
                {"mime_type": "image/jpeg", "uri": image.as_uri()}]}
            logs = root / ".system_generated/logs"
            write_lines(logs / "transcript.jsonl", [dict(call, truncated_fields=["tool_calls"]), result])
            full = logs / "transcript_full.jsonl"
            write_lines(full, [call, result])
            with patch.object(agy_provider, "BRAIN", brain):
                self.assertEqual(agy_provider._artifact(session, set()), (image, ".jpg", prompt))
                full.unlink()
                self.assertEqual(agy_provider._artifact(session, set()), (image, ".jpg", None))
                # On a real edit the CLI JSON-encodes the individual arguments
                # in the compact log, even when the field is not truncated.
                quoted_prompt = '"保留原文的引号"\nnext line '
                compact = {"type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "generate_image", "args": {"Prompt": json.dumps(quoted_prompt)}}]}
                write_lines(logs / "transcript.jsonl", [compact, result])
                self.assertEqual(agy_provider._artifact(session, set()), (image, ".jpg", quoted_prompt))
                call["tool_calls"][0]["args"]["Prompt"] = quoted_prompt
                write_lines(full, [call, result])
                self.assertEqual(agy_provider._artifact(session, set()), (image, ".jpg", quoted_prompt))

    def test_published_prompt_preserves_bytes_and_existing_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "staged"
            image.write_bytes(b"first")
            prompt = "abc\r\n  中文\n"
            publish_image(root, image, ".png", prompt)
            with self.assertRaises(RuntimeError):
                publish_image(root, image, ".png", "another")
            self.assertEqual((root / "result.prompt.txt").read_bytes(), prompt.encode())
            self.assertEqual((root / "result.prompt.source").read_text(), "tool-call")
            self.assertEqual((root / "result.png").read_bytes(), b"first")

    def test_gemini_tool_inputs_keep_the_guide_and_all_selected_crops(self):
        root = Path("/test")
        base = root / "base.jpg"
        guide = root / "base-sketch.png"
        crops = [root / f"reference-{n}-detail.png" for n in range(1, 4)]
        source = root / "reference-1.png"
        def paths(note):
            return json.loads(note.split("ImagePaths：")[-1])
        note = agy_provider.image_tool_inputs([base, guide, source, *crops[:2]], root)
        self.assertEqual(paths(note), list(map(str, [guide, *crops[:2]])))
        self.assertEqual(paths(agy_provider.image_tool_inputs([source, *crops], root)), list(map(str, crops)))
        sheet = root / "references-sheet-1.png"
        with patch.object(agy_provider, "render_reference_sheets", return_value=[(sheet, [1, 2, 3])]) as draw:
            note = agy_provider.image_tool_inputs([base, guide, source, *crops], root)
            draw.assert_called_once_with(crops, root, max_sheets=2)
        self.assertEqual(paths(note), list(map(str, [guide, sheet])))
        self.assertIn("#1、#2、#3", note)
