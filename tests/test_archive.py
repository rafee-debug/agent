"""Exercise the public CLI, the packaged implementation and the independent audit."""
import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from pvagent.__main__ import manifest
from pvagent.agent import run
from pvagent.archive import archive
from pvagent.journal import DEVICE_REVISION, Journal
from pvagent.physics import DECK, LOCK, ROOT, digest
from pvagent.studies import load_study

SCREEN = ROOT / "evidence/saygili-screening-20261214"


def command(cwd, *args):
    return subprocess.run([sys.executable, "-B", *args], cwd=cwd, capture_output=True, text=True)


class TestCampaignArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.tmp / "run with spaces"
        self.bundle = self.tmp / "extracted"

    def export(self, source, output=None):
        args = ["-m", "pvagent", "archive", "--run-dir", str(source)]
        if output:
            args.extend(["--output", str(output)])
        process = command(ROOT, *args)
        self.assertEqual(process.returncode, 0, process.stderr)
        report = json.loads(process.stdout)
        path = output or source.with_name(source.name + ".zip")
        self.assertEqual(report["sha256"], digest(path))
        with zipfile.ZipFile(path) as package:
            self.assertIsNone(package.testzip())
            package.extractall(self.bundle)
        offline = command(self.tmp, "-I", "-S", str(self.bundle / "verify_export.py"))
        self.assertEqual(offline.returncode, 0, offline.stderr)
        self.assertEqual(json.loads(offline.stdout), {k: report[k] for k in
                         ("verified", "events", "journal_head", "solver_calls", "curve_samples", "accepted_designs")})
        self.assertTrue(report["verified"])
        return report

    def test_merged_run_regenerates_every_table_and_figure(self):
        if not shutil.which("git") or subprocess.run(
                ["git", "cat-file", "-e", DEVICE_REVISION], cwd=ROOT, capture_output=True).returncode:
            self.skipTest("Historical replay requires the original Git revision")
        report = self.export(SCREEN, self.tmp / "exports" / "campaign.zip")
        run_dir = self.bundle / "evidence"
        self.assertEqual(report["journal_head"], json.loads((SCREEN / "verification.json").read_bytes())["journal_head"])
        self.assertEqual(report["accepted_designs"], [1.56])
        self.assertEqual((report["events"], report["solver_calls"], report["curve_samples"]), (56, 5, 6045))
        for path in [SCREEN / "journal.sqlite3", SCREEN / "result.json", *SCREEN.glob("calls/*/*"), *SCREEN.glob("http/*")]:
            self.assertEqual(digest(path), digest(run_dir / path.relative_to(SCREEN)))
        # Compare the original columns even when a new table adds catalog identifiers.
        for table in (SCREEN / "tables").glob("*.csv"):
            with table.open(encoding="utf-8", newline="") as old, \
                    (run_dir / "tables" / table.name).open(encoding="utf-8", newline="") as new:
                original = csv.DictReader(old)
                fields = original.fieldnames

                def values(row):
                    return tuple(json.dumps(json.loads(row[k]), sort_keys=True) if k.endswith("_json")
                                 else row[k] for k in fields)
                self.assertCountEqual(map(values, original), map(values, csv.DictReader(new)), table.name)
        for path in (SCREEN / "figures").iterdir():
            self.assertGreater((run_dir / "figures" / path.name).stat().st_size, 1000)

    def catalog_run(self):
        # New journal, different event numbers, named cases and a different locked target.
        spec = json.loads((ROOT / "example-study.json").read_bytes())
        spec["target_pct"] = 10.04
        spec["cases"][1].update(id="candidate-a", rs_ohm_cm2=1.56)
        shutil.copyfile(DECK, self.tmp / DECK.name)
        for case in spec["cases"]:
            case["deck"] = DECK.name
        study = self.tmp / "study.json"
        study.write_text(json.dumps(spec), encoding="utf-8")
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

        planner = Mock(model="offline")
        planner.pick.side_effect = lambda j, menu, messages: next(
            k for k, a in menu.items() if a["tool"] in {"materials", "solcore", "helioloop_device"})
        journal = Journal(self.source)
        with closing(journal.db), patch("pvagent.agent.materials", return_value={"total": 0, "entries": []}), \
                patch("pvagent.agent.solcore_run", side_effect=solver("solcore")), \
                patch("pvagent.agent.device_run", side_effect=solver("helioloop_device")):
            protocol = load_study(journal, study, digest(study))
            journal.log("manifest", manifest())
            journal.log("campaign", {"protocol_hash": digest(LOCK), "study_sha256": digest(study)})
            result = run(journal, protocol, planner)
            self.assertEqual(result["accepted_designs"], ["candidate-a"])
            events = list(journal.events())
            self.assertEqual([r["agent"] for _, _, k, r, *_ in events if k == "decision"],
                             ["literature", "simulation", "simulation", "simulation", "simulation"])
            for index, (_, _, kind, row, *_) in enumerate(events[:-1]):
                if kind == "tool_result" and row["tool"] in {"solcore", "helioloop_device"}:
                    _, _, next_kind, verdict, *_ = events[index+1]
                    self.assertEqual((next_kind, verdict["agent"], verdict["call"]),
                                     ("critic", "critic", row["call"]))
            return journal.verify()

    def test_portable_catalog_and_rehashed_table_tamper(self):
        head = self.catalog_run()
        (self.source / "private.txt").write_text("unrelated")
        (self.source / "verify_export.py").write_text("raise RuntimeError()")
        before = {p: digest(p) for p in self.source.rglob("*") if p.is_file()}
        report = self.export(self.source)
        self.assertEqual(before, {p: digest(p) for p in self.source.rglob("*") if p.is_file()})
        self.assertFalse(list(self.bundle.rglob("private.txt")))
        self.assertEqual(report["journal_head"], head)
        self.assertEqual(report["accepted_designs"], ["candidate-a"])
        self.assertEqual(report["solver_calls"], 4)
        replay = command(self.bundle, "-m", "pvagent", "verify", "--run-dir", "evidence")
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(replay.stdout)["journal_head"], head)

        table = self.bundle / "evidence/tables/curves.csv"
        old = digest(table)
        lines = table.read_text().splitlines()
        lines[-1] = lines[-1].rsplit(",", 1)[0] + ",12345"
        table.write_text("\n".join(lines) + "\n")
        check = command(self.bundle, "-I", "-S", "verify_export.py")
        self.assertNotEqual(check.returncode, 0)
        self.assertIn("Checksum mismatch", check.stderr)
        sums = self.bundle / "SHA256SUMS"
        sums.write_text(sums.read_text().replace(old, digest(table)))
        check = command(self.bundle, "-I", "-S", "verify_export.py")
        self.assertNotEqual(check.returncode, 0)
        self.assertIn("Curve at call", check.stderr)

    def test_notebook_replays_accepted_catalog_and_reuses_only_matching_zip(self):
        from notebooks import runner

        head = self.catalog_run()
        output = self.source.with_name(self.source.name + ".zip")
        lines = []
        with patch.object(sys, "argv", ["runner.py", "run", "--run-dir", str(self.source)]), \
                patch("pvagent.__main__.main", side_effect=AssertionError("re-ran completed study")):
            self.assertEqual(runner.campaign(self.source, lines.append), 0)
            self.assertIn(f"Verified ZIP: {output}", lines)
            with zipfile.ZipFile(output) as package:
                package.extractall(self.bundle)
            audit = command(self.bundle, "-I", "-S", "verify_export.py")
            self.assertEqual(audit.returncode, 0, audit.stderr)
            self.assertEqual(json.loads(audit.stdout)["journal_head"], head)
            with patch("pvagent.archive.archive", side_effect=AssertionError("duplicate archive")):
                self.assertEqual(runner.campaign(self.source, lines.append), 0)
                output.write_bytes(b"tampered")
                with self.assertRaisesRegex(ValueError, "Existing ZIP"):
                    runner.campaign(self.source, lines.append)

    def test_reject_failed_or_corrupt_runs_and_preserve_existing_output(self):
        output = self.tmp / "campaign.zip"
        with self.assertRaisesRegex(ValueError, "TARGET_MET"):
            archive(ROOT / "evidence/device-baseline-20261210", output, {})
        self.assertFalse(output.exists())
        shutil.copytree(SCREEN, self.source)
        next(self.source.glob("calls/*/curve.csv")).write_text("broken")
        with self.assertRaisesRegex(ValueError, "Evidence verification failed"):
            archive(self.source, output, {})
        self.assertFalse(output.exists())
        output.write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "new output path"):
            archive(self.source, output, {})
        self.assertEqual(output.read_bytes(), b"keep")

    def test_accepted_journal_with_altered_decision_is_not_packaged(self):
        self.catalog_run()
        summary = self.source / "result.json"
        result = json.loads(summary.read_bytes())
        result["accepted_designs"] = ["different-case"]
        summary.write_text(json.dumps(result), encoding="utf-8")
        output = self.tmp / "invalid.zip"
        with self.assertRaisesRegex(ValueError, "Summary file differs"):
            archive(self.source, output, manifest()["inputs"])
        self.assertFalse(output.exists())
