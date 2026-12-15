"""IFM transport fixtures exercise the real campaign, solvers, replay and export."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import requests

from notebooks import runner
from pvagent.journal import Journal
from pvagent.physics import digest
from pvagent.planner import IFM_ENDPOINT, Planner

MODEL = "IFM/K2-Horizon-375B-A23B"
ENV = {"LLM_API_URL": IFM_ENDPOINT, "LLM_MODEL_NAME": MODEL, "LLM_API_KEY": "test-only-credential"}


def reply(content, reason="stop"):
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"choices": [{"finish_reason": reason, "message": {
        "content": content, "reasoning_content": '{"action":"A1"}'}}]}).encode()
    return response


def answer(action):
    return reply(json.dumps({"action": action}))


class IFMTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "saygili-ifm"
        self.lines = []

    def campaign(self, responses):
        argv = ["runner.py", "run", "--run-dir", str(self.folder)]
        with patch.dict(os.environ, ENV), patch.object(sys, "argv", argv), \
                patch("requests.request", side_effect=responses) as http:
            status = runner.campaign(self.folder, self.lines.append)
        for request in http.call_args_list:
            self.assertEqual(request.args, ("POST", IFM_ENDPOINT + "/chat/completions"))
            self.assertEqual(request.kwargs["json"]["model"], MODEL)
        return status, [request.kwargs["json"] for request in http.call_args_list]

    def events(self, event):
        journal = Journal(self.folder)
        with closing(journal.db):
            journal.verify()
            return [row for _, _, kind, row, *_ in journal.events() if kind == event]

    def test_invalid_replies_are_never_recovered_from_reasoning_or_partial_json(self):
        planner = Planner.from_env(ENV)
        for bad, cause in [
            (reply('{"action":"ready"}', "length"), "finish_reason=length"),
            (reply(None), "empty content"), (reply("  "), "empty content"),
            (reply('{"action":'), "malformed action JSON"),
            (reply('{"action":"ready"} extra'), "malformed action JSON"),
            (reply('{"action":"ready","action":"ready"}'), "duplicate JSON keys"),
            (reply('{"action":[] }'), "invalid action schema"),
            (reply('{"action":"ready","x":1}'), "invalid action schema"),
            (answer("A1"), "out-of-menu action ID"),
        ]:
            with self.subTest(cause=cause):
                journal = Mock()
                journal.http.side_effect = [bad, answer("ready")]
                planner.check_endpoint(journal)
                self.assertEqual(journal.http.call_count, 2)
                journal.log.assert_called_once_with("planner_rejection", {"attempt": 1, "cause": cause})

    def test_no_keyword_fallback_after_query_exhaustion(self):
        status, calls = self.campaign([answer("ready"), answer("A3")] + [answer("A1")] * 3)
        self.assertEqual((status, len(calls)), (2, 5))
        self.assertFalse(self.events("query_format"))
        self.assertFalse(self.events("tool_call"))
        self.assertEqual(self.events("planner_error")[0]["phase"], "query")
        self.assertIn("out-of-menu", self.events("run_status")[0]["message"])
        with patch.dict(ENV, LLM_MODEL_NAME="another-model"), self.assertRaisesRegex(ValueError, "original IFM"):
            self.campaign([])

    def test_invalid_http_body_and_missing_choices(self):
        planner = Planner.from_env(ENV)
        journal = Mock()
        malformed = requests.Response()
        malformed._content = b"not JSON"
        empty = requests.Response()
        empty._content = b'{"choices":[]}'
        journal.http.side_effect = [malformed, empty, answer("ready")]
        planner.check_endpoint(journal)
        self.assertEqual([c.args[1]["cause"] for c in journal.log.call_args_list],
                         ["malformed response JSON", "expected one completion"])

    def test_five_actions_block_resume_and_verify_both_solvers(self):
        # Only retrieval and IFM are fixtures. No solver or critic is mocked.
        with patch("pvagent.agent.materials", return_value={"total": 0, "entries": []}) as lookup:
            status, calls = self.campaign([
                answer("ready"), answer("A2"), answer("A1"), answer("A1"),
                reply(None, "length"), reply('{"action":', "length"), answer("A6")])
            lookup.assert_called_once()
        self.assertEqual((status, len(calls)), (2, 7))
        blocked, = self.events("run_status")
        self.assertTrue(blocked["reference_validated"])
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertIn("finish_reason=length; finish_reason=length; out-of-menu action ID", blocked["message"])
        self.assertEqual(len(blocked["measurements"]), 2)
        self.assertEqual(len(self.events("decision")), 3)
        self.assertFalse(self.folder.with_suffix(".zip").exists())

        status, resumed = self.campaign([reply("", "length"), answer("A2"), answer("A1")])
        self.assertEqual((status, len(resumed)), (0, 3))
        screening = self.events("decision")[3]
        self.assertEqual(screening["selected"], "A2")
        self.assertEqual(screening["action"]["tool"], "solcore")
        ids = ["A1", "A2", "A3", "A4", "A5"]
        menus = []
        for body in calls[-3:] + resumed[:2]:
            self.assertEqual(body["chat_template_kwargs"], {"reasoning_effort": "low"})
            fmt = body["response_format"]
            self.assertEqual(fmt["type"], "json_schema")
            self.assertTrue(fmt["json_schema"]["strict"])
            schema = fmt["json_schema"]["schema"]
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(schema["properties"]["action"]["enum"], ids)
            prompt = body["messages"][-1]["content"]
            self.assertNotIn("observations", prompt)
            self.assertNotIn("doi", prompt)
            menus.append(json.loads(prompt.splitlines()[-1]))
        self.assertEqual(list(menus[0]), ids)
        self.assertTrue(all(m == menus[0] for m in menus))
        self.assertIn("Target PCE", calls[-3]["messages"][-1]["content"])
        self.assertNotIn("Target PCE", calls[-2]["messages"][-1]["content"])
        self.assertIn("tandem", menus[0]["A1"])
        for key in ids[1:]:
            self.assertIn(f"Rs={screening['menu'][key]['args']['rs']:g}", menus[0][key])

        result = self.events("run_status")[-1]
        self.assertEqual(result["status"], "TARGET_MET")
        self.assertEqual(len(result["measurements"]), 4)
        self.assertEqual(result["measurements"][:2], blocked["measurements"])
        self.assertEqual([r["engine"] for r in result["measurements"][2:]], ["solcore", "helioloop_device"])
        path = self.folder.with_suffix(".zip")
        receipt = json.loads((self.folder / "notebook-archive.json").read_bytes())
        self.assertEqual(receipt["sha256"], digest(path))
        with zipfile.ZipFile(path) as package:
            package.extractall(self.folder.parent / "audit")
        check = subprocess.check_output([sys.executable, "-I", "-S", "verify_export.py"],
                                        cwd=self.folder.parent / "audit")
        self.assertEqual(json.loads(check)["journal_head"], receipt["journal_head"])
        self.assertNotIn(ENV["LLM_API_KEY"], str(self.lines))
