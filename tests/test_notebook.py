"""Notebook boundary tests. Live setup and HTTP services are unnecessary here."""
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from unittest.mock import Mock, patch

import requests

from notebooks import runner
from pvagent.diagnostics import CHECKS
from pvagent.journal import Journal
from pvagent.physics import DECK, ROOT, digest

API = {"LLM_API_URL": "https://planner.invalid/v1", "LLM_MODEL_NAME": "picker",
       "LLM_API_KEY": "private-test-credential"}


class TestNotebook(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.tmp / "saved run"
        self.argv = ["runner.py", "run", "--run-dir", str(self.folder)]

    def test_cell_missing_and_configured_credentials(self):
        cell = ROOT / "notebooks/cell.py"
        code = compile(cell.read_bytes(), str(cell), "exec")
        for source in ("environment", "colab", "kaggle", "prompt"):
            key = "test-ifm-private"
            settings = dict(API, IFM_API_KEY=key if source == "environment" else " ")
            colab, kaggle = Mock(), Mock()
            colab.userdata.get.return_value = key if source == "colab" else None
            kaggle.UserSecretsClient.return_value.get_secret.return_value = key if source == "kaggle" else None
            modules = {"google": Mock(colab=colab), "google.colab": colab, "kaggle_secrets": kaggle}
            with self.subTest(source=source), patch.dict(os.environ, settings, clear=True), \
                    patch.dict(sys.modules, modules), patch("getpass.getpass", return_value=key) as masked, \
                    patch("subprocess.check_output") as git, patch.object(runpy, "run_path") as load, \
                    redirect_stdout(io.StringIO()) as out:
                namespace = {}
                launch = Mock()
                load.return_value = {"launch": launch}
                git.side_effect = lambda *a, **kw: namespace["REV"]
                exec(code, namespace)
                self.assertRegex(namespace["REV"], r"^[0-9a-f]{40}$")
                self.assertEqual(masked.call_count, int(source == "prompt"))
                if source != "environment":
                    colab.userdata.get.assert_called_once_with("IFM_API_KEY")
                if source in ("kaggle", "prompt"):
                    kaggle.UserSecretsClient.return_value.get_secret.assert_called_once_with("IFM_API_KEY")
                self.assertEqual(namespace["RUN_DIR"].name, "saygili-ifm")
                launch.assert_called_once_with(namespace["RUN_DIR"], None, None, "https://api.ifm.ai/v1",
                                               "IFM/K2-Horizon-375B-A23B", key)
                for secret in (key, API["LLM_API_KEY"]):
                    self.assertNotIn(secret, str(git.call_args_list) + out.getvalue())

    def test_setup_and_worker_command_receive_no_key(self):
        key = API["LLM_API_KEY"]
        with patch.dict(os.environ, {**API, "IFM_API_KEY": key}), patch.object(runner, "setup", return_value=sys.executable) as setup, \
                patch("subprocess.Popen") as popen, redirect_stdout(io.StringIO()) as out:
            child = popen.return_value
            child.stdin = io.StringIO()
            child.stdout = io.StringIO("noise\n" + runner.PREFIX + key + "\n")
            child.wait.return_value = 0
            runner.launch(self.folder, None, None, *API.values())
        self.assertNotIn(key, str(setup.call_args) + str(popen.call_args) + out.getvalue())
        self.assertIn("[redacted]", out.getvalue())
        self.assertNotIn("noise", out.getvalue())

    def test_reject_unpinned_or_changed_study_before_setup(self):
        path = ROOT / "example-study.json"
        with patch.object(runner, "setup") as setup, redirect_stdout(io.StringIO()):
            for study, expected in ((path, None), (None, digest(path)), (path, "0"*64)):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    runner.launch(self.folder, study, expected, *API.values())
            setup.assert_not_called()

    def test_progress_follows_commit(self):
        lines = []

        def observe(n, kind, payload):
            with closing(sqlite3.connect(self.folder / "journal.sqlite3")) as reader:
                self.assertEqual(reader.execute("SELECT n,kind FROM events").fetchall(), [(n, kind)])
            runner.progress(lines.append, n, kind, payload)

        journal = Journal(self.folder, on_event=observe)
        with closing(journal.db):
            journal.log("tool_result", {"tool": "materials", "args": {"formula": "Si"},
                                        "output": {"total": 2}})
        self.assertEqual(lines, ["#1 materials completed  Si · 2 matching entries"])

    def test_planner_echo_and_transport_error_are_not_saved(self):
        key = API["LLM_API_KEY"]
        journal = Journal(self.folder)
        headers = {"Authorization": "Bearer " + key}
        response = requests.Response()
        response.status_code = 200
        response._content = key.encode()
        failure = requests.ConnectionError(key)
        with closing(journal.db), patch("time.sleep"), \
                patch("requests.request", side_effect=[response, failure, failure]):
            with self.assertRaisesRegex(ValueError, "credential"):
                journal.http("POST", API["LLM_API_URL"], headers=headers)
            with self.assertRaises(requests.ConnectionError):
                journal.http("POST", API["LLM_API_URL"], headers=headers)
            self.assertEqual(sum(k == "http_error" for _, _, k, *_ in journal.events()), 3)
            journal.verify()
        for file in self.folder.rglob("*"):
            if file.is_file():
                self.assertNotIn(key.encode(), file.read_bytes())

    def test_interruption_then_failed_reference_replays_without_export_or_retry(self):
        # Use a deliberately inconsistent published metric in a private test catalog.
        study = self.tmp / "study.json"
        spec = json.loads((ROOT / "example-study.json").read_bytes())
        spec["published"]["voc_V"] = 1.4
        shutil.copyfile(DECK, self.tmp / DECK.name)
        for case in spec["cases"]:
            case["deck"] = DECK.name
        study.write_text(json.dumps(spec), encoding="utf-8")
        self.argv.extend(["--study", str(study), "--study-sha256", digest(study)])
        lines = []

        def interrupt(text):
            if "materials completed" in text:
                raise KeyboardInterrupt

        def choose(journal, menu, messages):
            return next(k for k, a in menu.items() if a["tool"] in {"materials", "solcore"})

        with patch.dict(os.environ, API), patch.object(sys, "argv", self.argv), \
                patch("pvagent.planner.Planner.check_endpoint"), patch("pvagent.planner.Planner.pick", side_effect=choose), \
                patch("pvagent.agent.materials", return_value={"total": 1, "entries": []}) as lookup, \
                patch.object(runner, "export") as export:
            with self.assertRaises(KeyboardInterrupt):
                runner.campaign(self.folder, interrupt)
            self.assertFalse((self.folder / "result.json").exists())
            self.assertEqual(runner.campaign(self.folder, lines.append), 2)
            lookup.assert_called_once()
            self.assertTrue(any("solcore voc_V" in line for line in lines))
            self.assertTrue(any("REPRODUCTION_FAILED" in line for line in lines))
            self.assertTrue(any("Human review" in line for line in lines))
            result = self.folder / "result.json"
            self.assertEqual({d["check"] for d in json.loads(result.read_bytes())["diagnostics"]}, set(CHECKS))
            original = result.read_bytes()
            result.unlink()  # Simulate an interrupt after the terminal commit but before rename.
            with patch("pvagent.__main__.main", side_effect=AssertionError("blind retry")):
                self.assertEqual(runner.campaign(self.folder, lines.append), 2)
                self.assertEqual(json.loads(result.read_bytes()), json.loads(original))
                result.write_text("{}", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Summary file differs"):
                    runner.campaign(self.folder, lines.append)
            export.assert_not_called()
