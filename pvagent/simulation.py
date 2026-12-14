"""Simulation Lead. Solver outputs are observations, never verdicts."""
import contextlib

from . import agent
from .mailbox import ROUTES, perform


class SimulationLead:
    tools = ROUTES["simulation"]

    def step(self, journal, protocol):
        perform(journal, "simulation", protocol)

    @staticmethod
    def execute(journal, folder, action, protocol):
        tool, args = action["tool"], action["args"]
        case = protocol.get("catalog", {}).get(args.get("case"), {})
        with (folder / "solver.log").open("w", encoding="utf-8") as stream, \
                contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            if tool == "tandem_reference":
                output = agent.ideal_tandem(folder)
            elif tool == "solcore":
                output = agent.solcore_run(args["rs"], protocol, folder, case.get("two_diode_SI"))
            elif tool == "helioloop_device":
                output = agent.device_run(args["rs"], protocol, folder, case)
            else:
                raise ValueError("Unknown solver")
        output["curve"] = (folder / "curve.csv").relative_to(journal.root).as_posix()
        return output
