"""Terminal consumer. A receipt is separate to avoid hashing the archive into itself."""
import json

from .archive import archive
from .physics import digest


def destination(folder):
    return folder.parent / "archives" / (folder.name + ".zip")


class Archivist:
    def step(self, journal, protocol):
        from .__main__ import manifest
        _, kind, status = journal.latest()
        if (kind != "run_status" or status.get("handoff") != "archivist"
                or status["status"] != "TARGET_MET" or not status["accepted_designs"]):
            raise ValueError("No accepted handoff to the Archivist")
        head = journal.verify()
        if json.loads((journal.root / "result.json").read_bytes()) != status:
            raise ValueError("Summary file differs from the accepted handoff")
        path = destination(journal.root)
        receipt = journal.root / "archive.json"
        if receipt.exists():
            prior = json.loads(receipt.read_bytes())
            if head == prior["journal_head"] and digest(path) == prior["sha256"]:
                return
            raise ValueError("Archive receipt does not match this campaign")
        report = archive(journal.root, path, manifest()["inputs"])
        tmp = receipt.with_suffix(".tmp")
        tmp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        tmp.replace(receipt)
