"""Serial dispatcher. Each role consumes committed messages and returns no work product."""
from copy import deepcopy

from .archivist import Archivist
from .checker import Diagnostics
from .director import Director
from .judge import Critic
from .research import ResearchLead
from .simulation import SimulationLead


def cooperate(journal, protocol=None, planner=None):
    if protocol is not None and journal.latest("topic")[0]:
        from .next_protocol import load_next_protocol
        from .studies import load_study
        if (not journal.latest("human_confirmation")[0] or not journal.latest("next_protocol_lock")[0]
                or load_next_protocol(journal, load_study(journal)) != protocol):
            raise ValueError("Campaign requires the exact human-confirmed protocol")
    director = Director(planner)
    workers = {"research": ResearchLead(), "simulation": SimulationLead(),
               "critic": Critic(), "diagnostics": Diagnostics(), "archivist": Archivist()}
    while True:
        director.step(journal, deepcopy(protocol))
        _, kind, body = journal.latest()
        if kind == "run_status":
            if body.get("handoff") == "archivist":
                workers["archivist"].step(journal, None)
            return body
        if kind != "role_request":
            raise ValueError("Director must commit a request or a terminal status")
        workers[body["recipient"]].step(journal, deepcopy(protocol))
        if protocol is None:
            _, kind, body = journal.latest()
            if kind != "protocol_proposal":
                raise ValueError("Missing review proposal")
            return body
