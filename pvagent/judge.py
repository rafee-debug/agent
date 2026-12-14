"""Critic role around the unchanged numerical decision functions."""
from .critic import result_summary
from .mailbox import ENGINES, projection, receive


class Critic:
    def step(self, journal, protocol):
        action = receive(journal, "critic")
        n, _, row = journal.latest("tool_result")
        if (n != action["args"]["result_event"] or row["tool"] not in ENGINES
                or n <= journal.latest("critic", "diagnostic")[0]):
            raise ValueError("Critic requires a new solver result")
        results, _, _ = projection(journal, protocol)
        journal.log("critic", {"call": row["call"], **result_summary(results, protocol)})
        print(f"  Efficiency {row['output']['metrics']['pce_pct']:.4f}%", flush=True)
