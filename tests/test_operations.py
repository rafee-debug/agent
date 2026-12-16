"""Cloud boundaries with a local HTTP server, recorded events and synthetic credentials."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

import requests

from dashboard import Dashboard, render
from gateway import serve
from operations import Meter, checkpoint, heartbeat_status, restore, resume
from pvagent.investigation import residuals
from pvagent.journal import Journal
from pvagent.lab import Evidence
from pvagent.physics import LOCK
from pvagent.planner import IFM_ENDPOINT, IFM_MODEL, InvalidReply, Planner


class Operations(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        (self.root/"protocol").mkdir()
        (self.root/"protocol"/LOCK.name).write_bytes(LOCK.read_bytes())
        (self.root/"PAPER.md").write_text("test")
        self.runs = self.root/"runs"
        self.store = self.root/"persistent"
        self.store.mkdir()
        self.folder = self.runs/"topic-1"
        self.j = Journal(self.folder)
        self.addCleanup(self.j.db.close)

    def test_credential_limits_and_failover_keep_request_identical(self):
        keys = ["test-credential-1", "test-credential-2"]
        planner = Planner(IFM_ENDPOINT, IFM_MODEL, keys[0], (keys[1],))
        for target in [("https://other.invalid", IFM_MODEL), (IFM_ENDPOINT, "different")]:
            with self.assertRaises(ValueError):
                Planner(*target, keys[0], (keys[1],))
        def response(status):
            r = requests.Response()
            r.status_code = status
            r._content = b'{"choices":[{"message":{"content":"{\\"action\\":\\"ready\\"}"}}]}'
            return r

        with patch("requests.request", side_effect=[response(429),response(200),response(200)]) as request:
            planner.check_endpoint(self.j)
            planner.check_endpoint(self.j)
            calls = request.call_args_list
            self.assertEqual([c.kwargs["headers"]["Authorization"] for c in calls],
                             ["Bearer " + keys[i] for i in (0,1,1)])
            self.assertEqual(calls[0].kwargs["json"], calls[1].kwargs["json"])
            self.assertEqual(self.j.latest("credential_unavailable")[2]["status"], 429)
        with patch("requests.request", return_value=response(401)) as request:
            with self.assertRaisesRegex(InvalidReply, "unavailable"):
                planner.pick(self.j, ["A1"], [])
            self.assertEqual(request.call_count, 1)
        self.j.verify()
        for file in self.folder.rglob("*"):
            if file.is_file():
                self.assertFalse(any(k.encode() in file.read_bytes() for k in keys))

    def test_key_management_and_no_disclosure(self):
        lab = Dashboard(self.root, tunnel_key="internal")
        for key in ("first-fixture-key", "second-fixture-key"):
            lab.change_keys({"new_key":key})
        self.assertEqual(len(lab.keys), 2)
        page = render(lab,"")
        self.assertNotIn("fixture-key", page)
        self.assertNotIn("settings-heading", page)
        self.assertNotIn("fixture-key", lab.mask("first-fixture-key and second-fixture-key"))
        lab.change_keys({"remove":"1"})
        self.assertEqual(lab.planner["LLM_API_KEY"], "second-fixture-key")
        with self.assertRaises(ValueError):
            lab.save({})
        with patch("dashboard.subprocess.Popen") as process:
            lab.discover("Does test resistance change efficiency?")
            self.assertFalse(any("fixture-key" in v for v in process.call_args.kwargs["env"].values()))

    def test_snapshot_and_recovery_stops_at_human_review(self):
        self.j.log("topic", {"question":"test"})
        self.j.log("protocol_proposal", {"status":"NEEDS_EVIDENCE"})
        (self.runs/".dashboard").mkdir()
        (self.runs/".dashboard/current.json").write_text(json.dumps(
            {"folder":"topic-1", "command":"run", "extra":[]}))
        checkpoint(self.runs, self.store)
        other = self.root/"restored"
        restore(other/"runs", self.store)
        restored = Journal(other/"runs/topic-1")
        self.addCleanup(restored.db.close)
        self.assertEqual(restored.verify(), self.j.verify())
        lab = Dashboard(other, tunnel_key="private")
        lab.keys = ["fixture"]
        with patch.object(lab,"start") as start:
            resume(lab)
            start.assert_not_called()
            restored.log("run_status", {"status":"BLOCKED"})
            resume(lab)
            start.assert_called_once_with(other/"runs/topic-1", "run")

    def test_status_and_observed_limits(self):
        (self.root/"cpu.max").write_text("200000 100000")
        (self.root/"memory.max").write_text(str(8*1024**3))
        (self.root/"cpu.stat").write_text("usage_usec 4500000")
        meter = Meter(self.root)
        app = Dashboard(self.root)
        with patch("operations.time.time",side_effect=[1,3]):
            meter.sample(app)
            (self.root/"cpu.stat").write_text("usage_usec 7500000")
            status = meter.sample(app)
        self.assertEqual(status["cpu_cores_used"], 1.5)
        self.assertEqual(status["cpu_limit_cores"], 2)
        self.assertEqual(status["memory_limit_bytes"], 8*1024**3)
        self.assertEqual(heartbeat_status({"status":status}, 120)["state"], "stale")

    def test_gateway_auth_origin_and_offline_state(self):
        password = "x"*32
        record = {"status":{"state":"stopped","observed_at": time.time()}, "token":"internal"}
        server = serve(0, {"worker":record}, password, "127.0.0.1")
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/"
        self.assertEqual(requests.get(url, timeout=3).status_code,401)
        auth = ("lab",password)
        response = requests.get(url+"status",auth=auth,timeout=3)
        self.assertEqual(response.json(), record["status"])
        self.assertEqual(response.headers["Referrer-Policy"], "same-origin")
        self.assertEqual(requests.post(url,auth=auth,timeout=3).status_code,403)
        record["status"]["state"]="running"
        record["url"]="https://tunnel.invalid"
        with patch("gateway.HTTPSConnection") as client:
            r = client.return_value.getresponse.return_value
            r.getheaders.return_value=[]
            r.getheader.return_value="text/plain"
            r.status=200
            r.read.return_value=b"ok"
            self.assertEqual(requests.get(url,auth=auth,timeout=3).text,"ok")
            headers = client.return_value.request.call_args.kwargs["headers"]
            self.assertEqual(headers["X-Lab-Tunnel"],"internal")
            self.assertNotIn("Authorization",headers)

    def test_measured_residuals_and_bounded_recovery(self):
        problem = residuals({"voc":700},{"voc":0.7},{"voc":0.015})
        self.assertEqual(problem[0]["possible_scale_factors"],[0.001])
        evidence = Evidence({**json.loads(LOCK.read_bytes()),"reviewed_topic":"test"})
        for i,step in enumerate(("retry_once", "exclude_failed_call")):
            evidence.apply("tool_error",dict(call=i, tool="materials",args={"formula":"Si"},error_type="Timeout"))
            self.assertEqual(evidence.followup["next_step"], step)
            with self.assertRaises(ValueError):
                evidence.apply("investigation", {"next_step":"accept"})
            evidence.apply("investigation",evidence.followup)
            self.assertEqual(bool(evidence.failed), bool(i))

    def test_literature_limits_and_comparable_observations(self):
        from pvagent.finding import finding
        protocol = {**json.loads(LOCK.read_bytes()), "reviewed_topic":"Test question"}
        self.j.log("human_confirmation", {})
        def transaction(kind, output, **fields):
            call = self.j.log("request", {})
            request = self.j.log("http_request", {})
            self.j.log("http_response", {"status":200, "request":request})
            self.j.log(kind, dict(call=call, output=output, **fields))
        transaction("discovery_result", dict(provider="crossref",
                    papers=[{"externalIds":{"DOI":protocol["source_doi"]}}]))
        transaction("tool_result", dict(provider="NOMAD", formula=protocol["hill_formula"]), tool="materials")
        result = dict(status="TARGET_MET", accepted_designs=[1.54],
                      measurements=[dict(rs=1.54, engine=engine, curve=f"{engine}.csv", pce_pct=10.06)
                                    for engine in ("solcore","helioloop_device")])
        for pct, expected in [("unknown","NOT YET"),("15%","No PCE within"),("10.1%","Possible PCE matches")]:
            transaction("comparison_result",dict(provider="crossref", papers=[{"title":"PCE = "+pct}]))
            self.j.log("run_status", result)
            report = finding(list(self.j.events()),protocol)
            self.assertIn(expected,report)
            self.assertIn("cannot establish priority", report)
            self.assertIn(self.j.verify(),report)
