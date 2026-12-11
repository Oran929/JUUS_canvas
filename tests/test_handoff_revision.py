"""Review decisions, model returns and edits to the underlying handoff question."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import server
from features.handoff_files import store_model


class RevisionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = server.Workspace(Path(temporary.name), None)
        self.addCleanup(self.workspace.lock_file.close)
        self.canvas = self.workspace.active()
        self.owner = {"projectId": "default", "nodeId": "B2"}
        self.q = dict(id="q1", x=.7, y=.4, kind="question", title="圆窝深度",
                      status="pending", view="front", sourceNodeId="initial")
        self.a = dict(id="a", title="浅窝", nodeId="shallow", note="深 0.6 mm",
                      rect=dict(x=.2, y=.2, w=.3, h=.3))
        self.b = dict(id="b", title="深窝", nodeId="deep")
        nodes = [{"id": name, "label": name} for name in
                 ("B2", "initial", "shallow", "deep", "new", "section")]
        self.canvas.save(dict(self.canvas.state, nodes=nodes))
        self.post("mark", mark=self.q, previousMark=None)

    def post(self, route, **fields):
        handler = Mock()
        handler.server.workspace = self.workspace
        handler.path = "/api/handoff/" + route
        handler.form.return_value = {**self.owner, **fields}
        handler.json.side_effect = lambda v: v
        return server.Handler.route(handler, "POST")

    def change(self, version, rid, action, **fields):
        return self.post("review", id="q1", expectedVersion=version, requestId=rid,
                         action=action, **fields)["handoffMarks"][0]

    def rejected(self, status, callback, *args, **fields):
        before = self.canvas.state_file.read_bytes()
        with self.assertRaises(server.RequestError) as error:
            callback(*args, **fields)
        self.assertEqual(error.exception.status, status)
        self.assertEqual(self.canvas.state_file.read_bytes(), before)

    def test_modify_return_reject_and_verify_with_model_and_section(self):
        self.change(0, "r1", "putOption", option=self.a)
        self.change(1, "r2", "putOption", option=self.b)
        chosen = self.change(2, "choice", "select", optionId="a")
        self.assertEqual(chosen["review"]["decisions"][0]["option"], self.a)
        self.assertEqual(chosen["review"]["decisions"][0]["baseline"]["nodeId"], "initial")
        self.assertEqual(chosen["status"], "pending")
        attached = store_model(self.canvas.directory, "B2-v002.blend", b"mock B2 model")
        submitted = dict(nodeId="new", sectionNodeId="section", versionLabel="v002",
                         modelFileId=attached["id"], modelFileName="untrusted.stl")
        self.change(3, "submit1", "submit", decisionId="choice", submission=submitted)
        self.rejected(400, self.change, 4, "invalid", "verify", decisionId="choice",
                      submissionId="submit1", verdict="changes", note="  ")
        self.change(4, "return1", "verify", decisionId="choice", submissionId="submit1",
                    verdict="changes", note="补充剖面")
        result = self.change(5, "submit2", "submit", decisionId="choice",
                             submission={**submitted, "versionLabel": "v003"})
        self.assertEqual(result["status"], "pending")
        self.rejected(409, self.change, 6, "late", "verify", decisionId="choice",
                      submissionId="submit1", verdict="passed")
        verified = self.change(6, "verify", "verify", decisionId="choice",
                               submissionId="submit2", verdict="passed", note="已重开量取")
        self.assertEqual(verified["status"], "confirmed")
        history = verified["review"]["decisions"][0]["submissions"]
        self.assertEqual([item["versionLabel"] for item in history], ["v002", "v003"])
        self.assertEqual([item["result"]["verdict"] for item in history], ["changes", "passed"])
        self.assertEqual(history[-1]["modelFileName"], "B2-v002.blend")
        self.assertEqual(history[-1]["sectionNodeId"], "section")
        loaded = server.Canvas(self.canvas.directory, use_lock=False).node("B2")
        self.assertEqual(loaded["handoffMarks"], [verified])
        replay = self.change(3, "submit1", "submit", decisionId="choice", submission=submitted)
        self.assertEqual(replay, verified)
        self.rejected(409, self.change, 7, "submit1", "removeOption", optionId="a")

    def test_reselect_preserves_decision_snapshot_and_old_results(self):
        self.change(0, "add", "putOption", option=self.a)
        self.change(1, "chooseA", "select", optionId="a")
        self.change(2, "applyA", "submit", decisionId="chooseA",
                    submission=dict(nodeId="new", versionLabel="v002"))
        self.change(3, "ok", "verify", decisionId="chooseA", submissionId="applyA", verdict="passed")
        self.change(4, "edit", "putOption", option={**self.a, "title": "改名", "nodeId": "deep"})
        self.change(5, "delete", "removeOption", optionId="a")
        original = self.change(6, "same", "select", optionId="current")
        self.assertEqual(original["status"], "confirmed")
        historical = original["review"]["decisions"][0]
        self.assertEqual(historical["option"], self.a)
        self.assertEqual(historical["submissions"][0]["result"]["verdict"], "passed")
        self.rejected(409, self.change, 7, "old", "submit", decisionId="chooseA",
                      submission=dict(nodeId="new", versionLabel="v003"))
        self.rejected(409, self.change, 7, "none", "submit", decisionId="same",
                      submission=dict(nodeId="new", versionLabel="v003"))
        self.change(7, "addB", "putOption", option=self.b)
        changed = self.change(8, "chooseB", "select", optionId="b")
        self.assertEqual(changed["status"], "pending")
        self.assertEqual(changed["review"]["decisions"][-1]["submissions"], [])

    def test_ordinary_edits_do_not_replace_choices_or_bypass_verification(self):
        added = self.change(0, "add", "putOption", option=self.a)
        chosen = self.change(1, "select", "select", optionId="a")
        response = self.post("mark", mark={**self.q, "title": "圆窝", "status": "confirmed",
                                            "review": {"version": 100}}, previousMark=self.q)
        updated = response["handoffMarks"][0]
        self.assertEqual(updated["review"], chosen["review"])
        self.assertEqual(updated["status"], "pending")
        self.rejected(409, self.post, "mark", mark={**updated, "kind": "dimension"},
                      previousMark=updated)
        self.rejected(409, self.post, "mark", id="q1", remove=True, previousMark=added)
        self.rejected(409, self.post, "mark", id="q1", remove=True)
        lightweight = {k:v for k,v in updated.items() if k != "review"}
        delete = dict(id="q1", remove=True, previousMark=lightweight, previousReviewVersion=2)
        self.assertEqual(self.post("mark", **delete)["handoffMarks"], [])
        self.assertEqual(self.post("mark", **delete)["handoffMarks"], [])

    def test_wrong_project_stale_version_and_validation_leave_the_mark_unchanged(self):
        extra = self.workspace.create_project({"name": "另一工程"})
        other = self.workspace.canvas(extra["projectId"])
        other.save(dict(other.state, nodes=[{"id": "unique", "label": "C"}]))
        self.rejected(400, self.change, 0, "bad", "putOption", projectId="", option=self.a)
        self.rejected(404, self.change, 0, "foreign", "putOption", option={**self.a, "nodeId": "unique"})
        self.rejected(400, self.change, 0, "bounds", "putOption",
                      option={**self.a, "rect": dict(x=.9, y=.2, w=.3, h=.3)})
        self.rejected(400, self.change, False, "badversion", "putOption", option=self.a)
        self.rejected(409, self.change, 0, "early", "submit", decisionId="missing",
                      submission=dict(nodeId="new", versionLabel="v002"))
        self.rejected(404, self.change, 0, "nooption", "select", optionId="none")
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(self.change, 0, opt["id"], "putOption", option=opt)
                        for opt in (self.a, self.b)]
            outcomes = [req.exception() for req in requests]
        self.assertEqual(sum(result is None for result in outcomes), 1)
        self.assertEqual([result.status for result in outcomes if result is not None], [409])
        option = self.canvas.node("B2")["handoffMarks"][0]["review"]["options"][0]
        self.change(1, "choose", "select", optionId=option["id"])
        args = dict(decisionId="choose", submission=dict(nodeId="new", versionLabel="v002"))
        self.rejected(400, self.change, 2, "file", "submit", **{**args, "submission": {
            **args["submission"], "modelFileId": "0"*64}})
        self.rejected(404, self.change, 2, "section", "submit", **{**args, "submission": {
            **args["submission"], "sectionNodeId": "unique"}})
