"""Research Lead. Only source adapters may produce research observations."""
from . import agent
from .mailbox import perform, receive


class ResearchLead:
    def step(self, journal, protocol):
        action = receive(journal, "research")
        if action["tool"] == "discover":
            from .discovery import discover
            discover(journal)
        elif action["tool"] == "index_device":
            from .discovery import index_device
            index_device(journal)
        else:
            perform(journal, "research", protocol)

    @staticmethod
    def execute(journal, folder, action, protocol):
        tools = {"materials": agent.materials, "web": agent.web_search, "literature": agent.literature,
                 "citations": agent.citations, "references": agent.references}
        return tools[action["tool"]](journal.http, **action["args"])
