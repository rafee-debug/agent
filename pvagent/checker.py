"""Diagnostics runs one fixed check per request, without a model or retries."""
from . import agent
from .mailbox import projection, receive


class Diagnostics:
    def step(self, journal, protocol):
        action = receive(journal, "diagnostics")
        results, checks, verdict = projection(journal, protocol)
        if (not agent.reproduction_failure(verdict["reproduction"])
                or action not in agent.diagnostic_candidates(checks)):
            raise ValueError("Inadmissible baseline diagnostic")
        finding = agent.diagnose(action["args"]["check"], journal.root, protocol, results)
        journal.log("diagnostic", finding)
