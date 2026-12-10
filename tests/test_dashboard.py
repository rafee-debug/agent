import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dashboard import Dashboard, recorded_run, render
from pvagent.journal import Journal
from pvagent.next_protocol import ACTIVE, METRICS, load_next_protocol


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "protocol").mkdir()
        (self.root / "protocol" / ACTIVE.name).write_bytes(ACTIVE.read_bytes())
        (self.root / "PAPER.md").write_text("### Engine change and fresh reproduction", encoding="utf-8")
        self.app = Dashboard(self.root)

    def settings(self):
        return {**dict(zip(METRICS, ["0.020", "0.55", "1.5", "0.25"])),
                "source_doi": "10.1234/new", "target_pct": "11.25", "LLM_API_URL": "http://localhost:9000/v1",
                "LLM_MODEL_NAME": "planner", "LLM_API_KEY": "test-secret-never-saved"}

    def test_edit_launch_and_freeze(self):
        self.app.save(self.settings())
        with patch("dashboard.subprocess.Popen") as popen:
            self.app.launch()
        self.assertEqual(popen.call_args.kwargs["env"]["LLM_API_KEY"], self.settings()["LLM_API_KEY"])
        self.assertNotIn("test-secret", self.app.draft_file.read_text())
        self.assertNotIn("test-secret", render(self.app, ""))
        protocol = json.loads(ACTIVE.read_bytes())
        journal = Journal(self.app.run)
        self.addCleanup(journal.db.close)
        snapshot = self.app.run / "submitted-protocol.json"
        frozen = load_next_protocol(journal, protocol, snapshot)
        self.assertEqual(frozen["source_doi"], "10.1234/new")
        self.assertEqual(frozen["baseline_source_doi"], protocol["source_doi"])
        self.assertEqual(frozen["target"]["value"], 11.25)
        self.assertEqual(frozen["absolute_tolerances"]["voc_V"], 0.020)
        self.app.save({**self.settings(), "target_pct": "12"})
        self.assertEqual(load_next_protocol(journal, protocol), frozen)
        (journal.root / "inputs/next-protocol.json").write_bytes(self.app.draft_file.read_bytes())
        with self.assertRaisesRegex(ValueError, "archived lock"):
            load_next_protocol(journal, protocol)

    def test_shows_saved_criticism_and_legacy_engine_read_only(self):
        folder = self.root / "evidence" / "archived"
        journal = Journal(folder)
        try:
            verdict = {"status": "REPRODUCTION_FAILED", "accepted_designs": [],
                       "message": "Recorded Voc miss < 0.015 V",
                       "reproduction": {"scaps": {"passed": False}}}
            journal.log("run_status", verdict)
        finally:
            journal.db.close()
        (folder / "result.json").write_text(json.dumps(verdict), encoding="utf-8")
        prior = (folder / "journal.sqlite3").read_bytes()
        page = render(self.app, "evidence/archived")
        self.assertIn("REPRODUCTION_FAILED", page)
        self.assertIn("SCAPS-1D (missed)", page)
        self.assertIn("Recorded Voc miss &lt; 0.015 V", page)
        self.assertIn("#1 · run_status", page)
        self.assertIn("Engine change and fresh reproduction", page)
        self.assertEqual(recorded_run(folder)[1], verdict)
        self.assertEqual((folder / "journal.sqlite3").read_bytes(), prior)
