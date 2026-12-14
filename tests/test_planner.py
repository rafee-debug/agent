import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from pvagent import __main__ as cli
from pvagent.agent import call, decide, format_query
from pvagent.journal import Journal
from pvagent.planner import Planner


ENV = {"LLM_API_URL": "https://planner.example/v1/", "LLM_MODEL_NAME": "test-model",
       "LLM_API_KEY": "unit-test-token"}


def response(content):
    return {"choices": [{"message": {"content": json.dumps(content)}}]}


class PlannerTests(unittest.TestCase):
    def test_required_configuration_and_url(self):
        for name in ENV:
            with self.subTest(name=name), patch.dict(os.environ, {**ENV, name: "  "}, clear=True):
                with self.assertRaisesRegex(ValueError, name):
                    Planner.from_env()
        for url in ("planner.example", "https://user:pwd@planner.example/v1", "https://host/v1?key=secret"):
            with self.subTest(url=url), patch.dict(os.environ, {**ENV, "LLM_API_URL": url}):
                with self.assertRaisesRegex(ValueError, "LLM_API_URL"):
                    Planner.from_env()

    def test_configured_action_preserves_enum_and_sampling_parameters(self):
        full = "https://planner.example/v1/chat/completions"
        with patch.dict(os.environ, {**ENV, "LLM_API_URL": full}):
            planner = Planner.from_env()
        self.assertNotIn(ENV["LLM_API_KEY"], repr(planner))
        journal = Mock()
        journal.http.return_value.json.return_value = response({"action": "A2"})
        menu = [{"tool": "materials"}, {"tool": "literature"}]
        choice = decide(journal, menu, [], {"purpose": "screen", "target": {"value": 10}}, planner)
        self.assertEqual(choice, menu[1])
        args, kwargs = journal.http.call_args
        self.assertEqual(args, ("POST", full))
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer " + ENV["LLM_API_KEY"]})
        body = kwargs["json"]
        self.assertEqual((body["model"], body["seed"], body["temperature"], body["max_tokens"]),
                         (ENV["LLM_MODEL_NAME"], 73, 0, 40))
        self.assertEqual(body["response_format"], {"type": "json_schema", "json_schema": {
            "name": "next_pv_action", "strict": True, "schema": {"type": "object",
            "properties": {"action": {"type": "string", "enum": ["A1", "A2"]}},
            "required": ["action"], "additionalProperties": False}}})
        self.assertEqual(journal.log.call_args.args[1]["action"], choice)

    def test_query_formatting_cannot_change_locked_identifiers_or_add_terms(self):
        planner = Mock()
        journal = Mock()
        self.assertIsNone(format_query(journal, call("materials", formula="CsI3Pb"), planner))
        self.assertIsNone(format_query(journal, call("literature", query="DOI:10.1039/D5DT02879E"), planner))
        planner.pick.assert_not_called()

        query = "perovskite silicon tandem current matching"
        action = call("web", query=query)
        planner.pick.return_value = "tail_phrase"
        self.assertEqual(format_query(journal, action, planner), 'perovskite silicon tandem "current matching"')
        self.assertEqual(journal.log.call_args.args[1]["action"], action)
        planner.pick.return_value = "invented topic"
        self.assertEqual(format_query(journal, action, planner), query)

    def test_startup_probe_requires_an_authenticated_valid_selection(self):
        with patch.dict(os.environ, ENV):
            planner = Planner.from_env()
        journal = Mock()
        journal.http.return_value.json.return_value = response({"action": "ready"})
        planner.check_endpoint(journal)
        options = journal.http.call_args.kwargs["json"]["response_format"]["json_schema"]["schema"]
        self.assertEqual(options["properties"]["action"]["enum"], ["ready"])
        for invalid in ({"action": "other"}, {"action": "ready", "extra": 0}, {"action": []}, {}):
            with self.subTest(invalid=invalid):
                journal.http.return_value.json.return_value = response(invalid)
                with self.assertRaisesRegex(ValueError, "startup check failed"):
                    planner.check_endpoint(journal)

    def test_unreachable_endpoint_stops_cli_before_campaign(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ENV), \
                patch("sys.argv", ["pvagent", "run", "--run-dir", tmp]), \
                patch.object(Journal, "http", side_effect=requests.ConnectionError("connection refused")), \
                patch.object(cli, "run") as run, redirect_stderr(StringIO()) as stderr:
            with self.assertRaises(SystemExit):
                cli.main()
            self.assertIn("startup check failed", stderr.getvalue())
            self.assertIn("connection refused", stderr.getvalue())
            self.assertNotIn(ENV["LLM_API_KEY"], stderr.getvalue())
            run.assert_not_called()
            journal = Journal(Path(tmp))
            try:
                self.assertFalse(any(k in ("campaign", "tool_call", "decision") for _, _, k, *_ in journal.events()))
            finally:
                journal.db.close()
