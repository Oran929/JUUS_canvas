"""Physical sample plans and evidence must stay on their approved model and plate."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest

import server
from features.handoff_files import store_model


class SampleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = server.Workspace(Path(temp.name), None)
        self.addCleanup(self.workspace.lock_file.close)
        self.canvas = self.workspace.active()
        nodes = [{"id": key, "label": key} for key in ("B2", "shallow", "new", "slice", "photo")]
        self.canvas.save(dict(self.canvas.state, nodes=nodes))
        self.owner = {"projectId": "default", "nodeId": "B2"}
        self.canvas.set_handoff_mark(dict(self.owner, mark=dict(
            id="q1", x=.7, y=.4, kind="question", title="圆窝深度", status="pending", view="top")))
        self.change("putOption", "add", option={"id": "a", "nodeId": "shallow", "title": "A"})
        self.change("select", "selected", optionId="a")
        self.change("submit", "v002", decisionId="selected", submission={"versionLabel": "v002", "nodeId": "new"})
        self.source = {"decisionId": "selected", "submissionId": "v002"}
        self.plan = {"scope": "只验右后圆窝", "method": "量深度，拍俯视照"}

    def change(self, action, rid, **data):
        saved = self.canvas.node("B2")["handoffMarks"][0].get("review", {})
        form = dict(self.owner, id="q1", action=action, requestId=rid, expectedVersion=saved.get("version", 0))
        response = self.canvas.set_handoff_review({**form, **data})
        return response["handoffMarks"][0]["review"]

    def start(self, **data):
        return self.change("startSample", "sample1", **{**self.source, "plan": self.plan, **data})

    def record(self, verdict, rid, sample="sample1", **data):
        return self.change("recordSample", rid, **self.source, sampleId=sample,
                           result={"verdict": verdict, **data})

    def assert_rejected(self, status, operation, *args, **kwargs):
        before = self.canvas.state_file.read_bytes()
        with self.assertRaises(server.RequestError) as caught:
            operation(*args, **kwargs)
        self.assertEqual(caught.exception.status, status)
        self.assertEqual(self.canvas.state_file.read_bytes(), before)

    def test_full_handoff_and_physical_result_history(self):
        self.assert_rejected(409, self.start)
        self.change("verify", "verify", **self.source, verdict="passed")
        self.start()
        stl = store_model(self.canvas.directory, "试片.STL", b"test-stl")["id"]
        project = store_model(self.canvas.directory, "局部.3mf", b"test-3mf")["id"]
        plan = {**self.plan, "meshFileId": stl, "projectFileId": project, "previewNodeId": "slice",
                "estimate": "8 分钟", "setup": "0.4 mm", "projectFileName": "伪造的名字.3mf"}
        updated = self.change("editSample", "attach", **self.source, sampleId="sample1", plan=plan)
        sample = updated["decisions"][0]["submissions"][0]["samples"][0]
        self.assertEqual(sample["plan"]["projectFileName"], "局部.3mf")
        self.assertEqual(sample["plan"]["meshFileName"], "试片.STL")
        self.assertEqual((sample["label"], sample["results"]), ("P01", []))
        self.record("pending", "pending", note="等待量具", photoNodeIds=["photo", "photo"])
        self.assert_rejected(409, self.change, "editSample", "rewrite", **self.source,
                             sampleId="sample1", plan=self.plan)
        self.record("reslice", "record", measurements="0.5 mm", reviewer="核对人", actualSetup="PLA",
                    actualUsage="1.4 g", note="改层高再试")
        self.assert_rejected(409, self.record, "passed", "replace", note="改写历史")
        self.assert_rejected(409, self.change, "startSample", "wrong", **self.source, plan=self.plan)
        self.change("startSample", "p2", **self.source, previousId="sample1",
                    plan={**self.plan, "setup": "新层高"})
        self.assert_rejected(409, self.record, "pending", "old", note="旧盘")
        final = self.record("remodel", "back", sample="p2", photoNodeIds=["photo"])
        samples = final["decisions"][0]["submissions"][0]["samples"]
        self.assertEqual([p["label"] for p in samples], ["P01", "P02"])
        self.assertEqual(samples[1]["previousId"], samples[0]["id"])
        self.assertEqual([r["verdict"] for r in samples[0]["results"]], ["pending", "reslice"])
        self.assertEqual(samples[0]["results"][0]["photoNodeIds"], ["photo"])
        self.assertEqual(samples[0]["results"][1]["reviewer"], "核对人")
        self.assert_rejected(409, self.change, "startSample", "p3", **self.source,
                             previousId="p2", plan=self.plan)

    def test_project_validation_and_idempotent_concurrent_start(self):
        self.change("verify", "verify", **self.source, verdict="passed")
        other = self.workspace.canvas(self.workspace.create_project({"name": "other"})["projectId"])
        foreign_file = store_model(other.directory, "other.stl", b"foreign")["id"]
        foreign_image = {"id": "other-photo", "label": "other"}
        other.save(dict(other.state, nodes=[foreign_image]))
        self.assert_rejected(400, self.start, plan={**self.plan, "meshFileId": foreign_file})
        stl = store_model(self.canvas.directory, "part.stl", b"here")["id"]
        self.assert_rejected(400, self.start, plan={**self.plan, "projectFileId": stl})
        self.assert_rejected(404, self.start, plan={**self.plan, "previewNodeId": "other-photo"})
        self.assert_rejected(400, self.start, plan={"scope": "局部"})
        self.assert_rejected(404, self.start, submissionId="somewhere")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(self.change, "startSample", rid, **self.source,
                                   expectedVersion=4, plan=self.plan) for rid in ("one", "two")]
        self.assertEqual(sum(task.exception() is None for task in results), 1)
        self.assertEqual([task.exception().status for task in results if task.exception()], [409])
        applied = next(task.result() for task in results if not task.exception())
        key = applied["decisions"][0]["submissions"][0]["samples"][0]["id"]
        replay = self.change("startSample", key, **self.source, expectedVersion=4, plan=self.plan)
        self.assertEqual(replay, applied)
        self.assert_rejected(409, self.change, "startSample", key, **self.source, expectedVersion=4,
                             plan={**self.plan, "scope": "其他"})
        self.assert_rejected(404, self.record, "pending", "foreign", sample=key, photoNodeIds=["other-photo"])
        self.assert_rejected(400, self.record, "passed", "empty", sample=key)
        self.assert_rejected(400, self.record, "typo", "invalid", sample=key, note="记录")

    def test_new_work_cannot_silently_change_the_sample_source(self):
        self.change("verify", "verify", **self.source, verdict="passed")
        self.start()
        self.change("submit", "v003", decisionId="selected",
                    submission={"versionLabel": "v003", "nodeId": "new"})
        self.change("select", "different", optionId="current")
        self.assert_rejected(404, self.change, "startSample", "cross", decisionId="different",
                             submissionId="v002", plan=self.plan)
        # Physical evidence can arrive after design work moves to another model.
        reviewed = self.record("passed", "done", measurements="0.60 mm")
        source = reviewed["decisions"][0]["submissions"][0]
        self.assertEqual((source["versionLabel"], source["samples"][0]["results"][0]["verdict"]),
                         ("v002", "passed"))
        self.assertNotIn("samples", reviewed["decisions"][0]["submissions"][1])
        self.assert_rejected(409, self.change, "startSample", "again", **self.source,
                             previousId="sample1", plan=self.plan)
