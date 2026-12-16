"""Exercise the lab boundary using recorded solver exports and synthetic provider replies."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import HTTPServer
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from bs4 import BeautifulSoup

from dashboard import Dashboard, Handler, render
from pvagent import __main__ as cli, agent
from pvagent.archivist import destination
from pvagent.journal import Journal
from pvagent.next_protocol import load_next_protocol
from pvagent.physics import LOCK, ROOT
from pvagent.references import extract, formulas
from pvagent.review import submit

P = json.loads(LOCK.read_bytes())
SCREEN = ROOT / "evidence/saygili-screening-20261214"
ABSTRACT = ("At one sun the cell had Voc = 696.081 mV, Jsc = 226.6390839 A/m², "
            "FF = 59.4003% and PCE = 9.3709%.")
DOI = "10.1234/test-device"


class TestLab(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.tmp / "runs/topic"
        (self.tmp / "protocol").mkdir()
        shutil.copyfile(LOCK, self.tmp / "protocol" / LOCK.name)
        (self.tmp / "PAPER.md").write_text("test")
        for key in ("LLM_API_URL", "LLM_MODEL_NAME", "LLM_API_KEY"):
            if key in os.environ:
                self.addCleanup(os.environ.__setitem__, key, os.environ.pop(key))
        self.app = Dashboard(self.tmp)
        self.app.planner.update(LLM_API_URL="https://api.ifm.ai/v1", LLM_MODEL_NAME="IFM/K2-Horizon-375B-A23B",
                                LLM_API_KEY="test-token")
        self.j = Journal(self.folder)
        self.addCleanup(self.j.db.close)
        self.inputs = cli.manifest()["inputs"]
        self.paper = {"title": "CsPbI3 resistance test <script>", "year": 2026, "externalIds": {"DOI": DOI},
                      "abstract": ABSTRACT}
        self.native = {
            "format": "pv-device-v1", "reference_doi": DOI, "title": self.paper["title"],
            "hill_formula": "CsI3Pb", "composition": "CsPbI3", "spectrum": "AM1.5G", "incident_W_m2": 1000,
            "series_resistances_ohm_cm2": [1.56], "device_bias_sign": -1,
            "project": json.loads((SCREEN / "calls/0035-helioloop_device/project.json").read_bytes()),
            "two_diode_SI": json.loads((ROOT / "example-study.json").read_bytes())["cases"][0]["two_diode_SI"],
        }

    def dashboard(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        server.app = self.app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/"

    def test_dashboard_http_topic_and_confirmation_are_distinct_actions(self):
        url = self.dashboard()
        page = BeautifulSoup(requests.get(url, timeout=5).text, "html.parser")
        token = page.select_one("form.search input[name=token]")["value"]
        post = {"token": token, "topic": "CsPbI3 series resistance", "action": "discover"}
        with patch("dashboard.subprocess.Popen") as start:
            response = requests.post(url, data=post, timeout=5, allow_redirects=False)
            self.assertEqual(response.status_code, 303)
            self.assertIn("discover", start.call_args.args[0])
            self.assertNotIn("run", start.call_args.args[0])
            self.assertFalse(self.app.draft_file.exists())
        self.app.process = None
        self.discover()
        page = BeautifulSoup(requests.get(url + "?run=runs/topic", timeout=5).text, "html.parser")
        review = page.select_one("button[value=confirm]").find_parent("form")
        self.assertTrue(review.select_one("input[name=approval]").has_attr("required"))
        self.assertFalse(review.select_one("input[name=approval]").has_attr("checked"))
        self.assertEqual(review.select_one("input[name=ticket]")["value"], self.form["ticket"])
        confirm = {**self.form, "token": token, "action": "confirm"}
        with patch("dashboard.subprocess.Popen") as start:
            self.assertEqual(requests.post(url, data=confirm, headers={"Origin": "https://other.invalid"},
                                           timeout=5).status_code, 403)
            self.assertEqual(requests.post(url, data={**confirm, "approval": ""}, timeout=5).status_code, 400)
            start.assert_not_called()
            self.assertEqual(requests.post(url, data=confirm, timeout=5, allow_redirects=False).status_code, 303)
            self.assertIn("run", start.call_args.args[0])
        self.assertEqual(self.j.latest()[1], "next_protocol_lock")

    def test_chat_submission_on_workspace_route_does_not_start_discovery(self):
        url = self.dashboard() + "?view=chat"
        self.app.planner = {"LLM_API_URL": "https://fixture.invalid/v1",
                            "LLM_MODEL_NAME": "lab-chat", "LLM_API_KEY": "fixture-only-key"}
        page = BeautifulSoup(requests.get(url, timeout=5).text, "html.parser")
        token = page.select_one("input[name=token]")["value"]
        reply = {"choices": [{"message": {"content": "Review the measured <Voc>."}}]}
        with patch("lab_chat.requests.post") as model, patch("dashboard.subprocess.Popen") as start:
            model.return_value.status_code = 200
            model.return_value.json.return_value = reply
            from http.client import HTTPConnection
            from urllib.parse import urlencode, urlsplit
            target = urlsplit(url)
            connection = HTTPConnection(target.hostname, target.port, timeout=5)
            self.addCleanup(connection.close)
            connection.request("POST", "/?view=chat", urlencode({
                "token": token, "view": "chat", "topic": "How do we compare the references?", "action": "chat",
            }), {"Content-Type": "application/x-www-form-urlencoded"})
            response = connection.getresponse()
            self.assertEqual(response.status, 303)
            self.assertIn("view=chat", response.getheader("Location"))
            response.read()
            start.assert_not_called()
        self.assertNotIn("fixture-only-key", self.app.conversation.read_text())
        self.assertIn("Review the measured &lt;Voc&gt;.", requests.get(url, timeout=5).text)

    def discover(self, *, native=True, topic="CsPbI3 series resistance"):
        datasets = [{"record": self.native, "source": "https://zenodo.org/records/123"}] if native else []
        empty = {"provider": "semantic_scholar", "papers": []}
        with patch("pvagent.agent.literature", return_value={**empty, "papers": [self.paper]}), \
                patch("pvagent.discovery.crossref", return_value={"provider": "crossref", "papers": []}), \
                patch("pvagent.discovery.datasets", return_value={"provider": "zenodo", "devices": datasets}), \
                patch("pvagent.agent.citations", return_value=empty) as cites, \
                patch("pvagent.agent.references", return_value=empty), \
                patch("pvagent.agent.web_search", side_effect=OSError("offline")), \
                patch("pvagent.agent.materials", return_value={"provider": "NOMAD", "entries": []}) as material:
            report = submit(self.j, topic, self.inputs)
        self.assertTrue(cites.called)
        self.assertTrue(material.called)
        self.assertEqual(len(list(self.j.records("discovery_error"))), 1)
        self.assertFalse(list(self.j.records("next_protocol_lock", "human_confirmation", "campaign", "tool_call")))
        self.assertFalse((self.folder / "result.json").exists())
        self.form = {"run": "runs/topic", "ticket": self.j.verify(), "approval": "yes", "choice": "0",
                     "target_pct": "10.02", **{k: str(v) for k, v in P["absolute_tolerances"].items()}}
        return report

    def test_unmatched_reference_has_metrics_but_no_saygili_fallback(self):
        report = self.discover(native=False)
        self.assertEqual(report["status"], "NEEDS_EVIDENCE")
        paper, = report["candidates"]
        self.assertEqual(paper["doi"], DOI)
        self.assertAlmostEqual(paper["published"]["jsc_mA_cm2"], P["published"]["jsc_mA_cm2"])
        self.assertEqual(paper["published"]["voc_V"], P["published"]["voc_V"])
        self.assertFalse(paper["runnable"])
        with self.assertRaisesRegex(ValueError, "matching validated inputs"):
            self.app.confirm(self.form)
        self.assertNotIn("Lock protocol", render(self.app, "runs/topic"))
        self.assertFalse(self.j.latest("next_protocol_lock")[0])

    def test_units_ambiguity_and_hill_order(self):
        metrics, spans, ambiguous = extract(ABSTRACT + " The other cell had PCE = 14%.")
        self.assertEqual(ambiguous, ["pce_pct"])
        self.assertNotIn("pce_pct", metrics)
        self.assertIn("mV", spans["voc_V"])
        self.assertEqual(list(formulas("CsPbI3 and MAPbI3")), ["CsI3Pb", "CH6I3NPb"])
        self.assertEqual(extract("FF 0.45, Voc 8, Jsc 30.2, PCE 10.5")[0], {})

    def test_supplement_invalidates_old_review_without_locking(self):
        self.discover(native=False)
        form = {**self.form, **self.native["two_diode_SI"], "spectrum": "AM1.5G",
                "project": json.dumps(self.native["project"]), "composition": "CsPbI3",
                "hill_formula": "CsI3Pb", "polarity": "-1", "variants": "1.56", "citation": "Test table 2"}
        with patch("dashboard.subprocess.Popen") as launch:
            self.app.review(form, adding=True)
            launch.assert_not_called()
            self.assertFalse(self.j.latest("next_protocol_lock")[0])
            self.assertEqual(self.j.latest()[2]["status"], "AWAITING_REVIEW")
            with self.assertRaisesRegex(ValueError, "Stale"):
                self.app.confirm(self.form)
            self.app.confirm({**self.form, "ticket": self.j.verify()})
            self.assertEqual(launch.call_count, 1)
        self.assertEqual(load_next_protocol(self.j, P)["source_doi"], DOI)

    def test_human_gate_precedes_any_lock_or_solver(self):
        self.discover()
        html = render(self.app, "runs/topic")
        self.assertIn("Lock protocol and start campaign", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)
        with patch("dashboard.subprocess.Popen") as launch, patch("pvagent.agent.run_tool") as worker:
            for edit in ({"approval": ""}, {"choice": "-1"}, {"ticket": "0"*64},
                         {"target_pct": "nan"}, {"target_pct": "9"}, {"voc_V": "0.02"}):
                with self.subTest(edit=edit), self.assertRaises(ValueError):
                    self.app.confirm({**self.form, **edit})
            with self.assertRaisesRegex(ValueError, "human-confirmed"):
                agent.run(self.j, P, Mock())
            for extra in ([], ["--next-protocol", str(LOCK)]):
                with patch.object(sys, "argv", ["pvagent", "run", "--run-dir", str(self.folder), *extra]), \
                        redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    cli.main()
            worker.assert_not_called()
            launch.assert_not_called()
            self.assertFalse(self.j.latest("next_protocol_lock")[0])
            self.app.confirm({**self.form, "voc_V": "0.014"})
            self.assertEqual(launch.call_count, 1)
            self.assertIn("run", launch.call_args.args[0])
        protocol = load_next_protocol(self.j, P)
        self.assertEqual(protocol["target"]["value"], 10.02)
        self.assertEqual(protocol["absolute_tolerances"]["voc_V"], 0.014)
        self.assertEqual(protocol["baseline_source_doi"], DOI)
        self.assertEqual(protocol["reference_id"], "reference")
        self.assertEqual(protocol["catalog"]["design-1"]["rs_ohm_cm2"], 1.56)
        with self.assertRaisesRegex(ValueError, "already confirmed"):
            self.app.confirm(self.form)
        (self.folder / "inputs/reviewed-project.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "approved data"):
            load_next_protocol(self.j, P)

    def recorded_solvers(self):
        events = [json.loads(line) for line in (SCREEN / "events.jsonl").read_text("utf-8").splitlines()]
        outputs = {(b["tool"], b["args"]["rs"]): b["output"] for e in events
                   if e["kind"] == "tool_result" and "rs" in (b := e["payload"])["args"]}

        def solver(engine):
            def replay(rs, protocol, folder, case):
                out = outputs[engine, rs].copy()
                for path in (SCREEN / out.pop("curve")).parent.iterdir():
                    if path.name != "solver.log":
                        shutil.copyfile(path, folder / path.name)
                return out
            return replay

        return solver

    def test_dashboard_review_to_automatic_archive_and_offline_replay(self):
        # Source metadata here is a synthetic fixture. Both solver outputs come from
        # recorded test curves, so this exercises orchestration without new research.
        self.discover(native=False)
        with patch("dashboard.subprocess.Popen"):
            self.app.review({**self.form, **self.native["two_diode_SI"],
                             "project": json.dumps(self.native["project"]), "composition": "CsPbI3",
                             "hill_formula": "CsI3Pb", "polarity": "-1", "variants": "1.56",
                             "citation": "Fixture, table 2", "spectrum": "AM1.5G"}, adding=True)
            self.app.confirm({**self.form, "ticket": self.j.verify()})
        solver = self.recorded_solvers()

        def choose(journal, choices, messages):
            return next(k for k, v in choices.items() if v["tool"] in {"materials", "solcore", "helioloop_device"})

        with patch.dict(os.environ, self.app.planner), patch("pvagent.planner.Planner.check_endpoint"), \
                patch("pvagent.planner.Planner.pick", side_effect=choose), \
                patch.object(sys, "argv", ["pvagent", "run", "--run-dir", str(self.folder)]), \
                patch("requests.request", side_effect=OSError("offline")), \
                patch("pvagent.agent.materials", return_value={"total": 0, "entries": []}), \
                patch("pvagent.agent.solcore_run", side_effect=solver("solcore")), \
                patch("pvagent.agent.device_run", side_effect=solver("helioloop_device")), \
                redirect_stdout(StringIO()):
            self.assertEqual(cli.main(), 0)
            head = self.j.verify()
            self.assertEqual(cli.main(), 0)
            self.assertEqual(self.j.verify(), head)
        self.assertEqual([r["agent"] for _, _, r in self.j.records("decision")], ["literature"] + ["simulation"]*4)
        self.assertEqual(len(list(self.j.records("critic"))), 4)
        self.assertEqual(self.j.latest("critic")[2]["accepted_designs"], ["design-1"])
        summary = (self.folder/"finding.md").read_text()
        self.assertIn("NOT YET", summary)
        self.assertIn(head, summary)
        self.assertIn("Download verified evidence ZIP", render(Dashboard(self.tmp), "runs/topic"))
        self.assertEqual(json.loads((self.folder / "archive.json").read_bytes())["journal_head"], head)
        bundle = self.tmp / "extracted"
        with zipfile.ZipFile(destination(self.folder)) as package:
            package.extractall(bundle)
        for name in ("source_searches", "references", "measurements", "curves"):
            self.assertTrue((bundle / f"evidence/tables/{name}.csv").exists())
        audit = subprocess.run([sys.executable, "-I", "-S", "verify_export.py"], cwd=bundle,
                               capture_output=True, text=True)
        self.assertEqual(audit.returncode, 0, audit.stderr)
        self.assertEqual(json.loads(audit.stdout)["journal_head"], head)
        link = self.dashboard() + "archive?run=runs/topic"
        self.assertEqual(requests.get(link, timeout=5).content, destination(self.folder).read_bytes())
        destination(self.folder).write_bytes(b"bad zip")
        self.assertEqual(requests.get(link, timeout=5).status_code, 404)

    def test_chat_mission_automatically_qualifies_simulates_and_exports(self):
        topic = f"Can CsPbI3 from DOI {DOI} reach 10.02% PCE?"
        url = self.dashboard()
        with patch("dashboard.subprocess.Popen") as worker:
            response = requests.post(url + "?view=chat", data={
                "action": "chat", "view": "chat", "token": self.app.token, "topic": topic,
            }, timeout=5, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertIn("view=chat", response.headers["Location"])
        args = worker.call_args.args[0]
        self.assertIn("mission", args)
        self.assertIn("--target-pce=10.02", args)
        self.app.process = None
        self.folder = self.app.run
        solver = self.recorded_solvers()
        literature = {"provider": "semantic_scholar", "papers": [self.paper]}
        dataset = {"provider": "zenodo", "devices": [{"record": self.native, "source": "fixture dataset"}]}
        argv = ["pvagent", "mission", "--run-dir", str(self.folder), "--topic", topic, "--target-pce", "10.02"]
        with patch.object(sys, "argv", argv), patch("requests.request", side_effect=OSError("offline")), \
                patch("pvagent.agent.literature", return_value=literature), \
                patch("pvagent.discovery.datasets", return_value=dataset), \
                patch("pvagent.agent.materials", return_value={"total": 0, "entries": []}), \
                patch("pvagent.agent.solcore_run", side_effect=solver("solcore")), \
                patch("pvagent.agent.device_run", side_effect=solver("helioloop_device")), \
                redirect_stdout(StringIO()):
            self.assertEqual(cli.main(), 0)
            self.assertEqual(cli.main(), 0)
        journal = Journal(self.folder)
        self.addCleanup(journal.db.close)
        self.assertFalse(journal.latest("human_confirmation")[0])
        self.assertTrue(journal.latest("agent_review")[0])
        self.assertEqual(journal.latest("run_status")[2]["status"], "TARGET_MET")
        self.assertTrue(destination(self.folder).is_file())
        self.assertEqual(load_next_protocol(journal, P)["target"]["value"], 10.02)
        path = self.folder.relative_to(self.tmp).as_posix()
        chat = requests.get(url + "?view=chat&run=" + path, timeout=5)
        self.assertIn("Live research progress", chat.text)
        self.assertIn("Verified simulated target met", chat.text)
        feed = requests.get(url + "mission-feed?run=" + path, timeout=5).json()
        self.assertEqual(feed["status"], "Target Met")
        self.assertTrue(feed["archive"])

    def test_autonomous_mission_does_not_substitute_an_unrelated_pinned_device(self):
        topic = "Test CsPbI3 from DOI 10.1234/other with target 10.02% PCE."
        literature = {"provider": "semantic_scholar", "papers": [self.paper]}
        dataset = {"provider": "zenodo", "devices": [{"record": self.native, "source": "fixture dataset"}]}
        argv = ["pvagent", "mission", "--run-dir", str(self.folder), "--topic", topic, "--target-pce", "10.02"]
        with patch.object(sys, "argv", argv), patch("requests.request", side_effect=OSError("offline")), \
                patch("pvagent.agent.literature", return_value=literature), \
                patch("pvagent.discovery.datasets", return_value=dataset) as datasets, \
                patch("pvagent.agent.materials", return_value={"total": 0, "entries": []}), \
                patch("pvagent.agent.solcore_run") as solve, redirect_stdout(StringIO()):
            self.assertEqual(cli.main(), 2)
            solve.assert_not_called()
            self.assertGreaterEqual(datasets.call_count, 2)
        self.assertEqual(self.j.latest("mission_status")[2]["status"], "EVIDENCE_GAP")
        self.assertFalse(self.j.latest("next_protocol_lock")[0])

    def test_native_misses_only_probe_measured_failures_and_never_archive(self):
        self.native["published"] = {**P["published"], "voc_V": 0.72,
                                    "pce_pct": 0.72 * P["published"]["jsc_mA_cm2"] * P["published"]["ff_pct"]/100}
        self.discover()
        with patch("dashboard.subprocess.Popen"):
            self.app.confirm(self.form)
        events = [json.loads(line) for line in (SCREEN / "events.jsonl").read_text().splitlines()]
        observed = next(e["payload"]["output"] for e in events
                        if e["kind"] == "tool_result" and e["payload"]["tool"] == "solcore")

        def baseline(rs, protocol, folder, case):
            shutil.copyfile(SCREEN / observed["curve"], folder / "curve.csv")
            return observed.copy()

        with patch.dict(os.environ, self.app.planner), patch("pvagent.planner.Planner.check_endpoint"), \
                patch("pvagent.planner.Planner.pick", side_effect=lambda j, options, messages: next(
                    k for k, v in options.items() if v["tool"] in {"materials", "solcore", "diagnose"})), \
                patch.object(sys, "argv", ["pvagent", "run", "--run-dir", str(self.folder)]), \
                patch("pvagent.agent.materials", return_value={"total": 0, "entries": []}), \
                patch("pvagent.agent.solcore_run", side_effect=baseline) as solve, \
                patch("pvagent.agent.device_run") as cross, patch("pvagent.archivist.archive") as export, \
                redirect_stdout(StringIO()):
            self.assertEqual(cli.main(), 2)
            self.assertEqual(cli.main(), 2)
            solve.assert_called_once()
            cross.assert_not_called()
            export.assert_not_called()
        checks = [row for _, _, row in self.j.records("diagnostic")]
        self.assertEqual({r["check"] for r in checks}, {"solcore.voc_V", "solcore.pce_pct"})
        self.assertEqual(self.j.latest("investigation")[2]["next_step"], "probe_reference")
        for check in checks:
            residual = check["observations"][0]
            self.assertEqual(residual["recomputed"], residual["observed"])
            self.assertGreater(abs(residual["delta"]), residual["limit"])
        self.assertFalse(any(r["restart_baseline"] for r in checks))
        self.assertEqual(self.j.latest()[2]["status"], "REPRODUCTION_FAILED")
        self.assertTrue(self.j.latest()[2]["human_review_required"])
        self.assertFalse(destination(self.folder).exists())
        self.assertTrue(cli.verify(self.j, load_next_protocol(self.j, P))["verified"])

    def test_independent_composition_project_is_reviewed_and_locked(self):
        alt = {**self.native, "hill_formula": "CsI3Sn", "composition": "CsSnI3", "citation": "fixture B"}
        self.native["designs"] = [alt]
        self.native["series_resistances_ohm_cm2"] = []
        self.discover()
        self.assertIn("fixture B", render(self.app,"runs/topic"))
        with patch("dashboard.subprocess.Popen"):
            self.app.confirm(self.form)
        protocol = load_next_protocol(self.j, P)
        self.assertEqual(protocol["catalog"]["alternative-1"]["hill_formula"],"CsI3Sn")
        (self.folder / "inputs/alternative-1.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"approved device"):
            load_next_protocol(self.j, P)
