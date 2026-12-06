"""Policies: who chooses the next action.

The loop does not care whether a language model, a script or an operator
decides. All three produce the same decision record, and the same executor,
ledger and benchmark handle what follows.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Protocol

from ..paths import PROMPT_DIR
from ..tools.base import Records
from ..tools.registry import TOOL_NAMES, tool_schemas

HISTORY_WINDOW = 8


def load_system_prompt() -> str:
    return (PROMPT_DIR / "system_prompt.md").read_text(encoding="utf-8")


class Policy(Protocol):
    label: str

    def decide(self, objective_text: str, brief: str, history: list[dict], records: Records) -> dict:
        """Return {'tool', 'args', 'rationale', ...}; set 'invalid' when no usable action was produced."""


ScriptStep = dict | Callable[[Records], dict]


class ScriptedPolicy:
    """Replays a fixed list of actions. Used for gates, tests, replays and operator stepping."""

    def __init__(self, steps: list[ScriptStep], label: str = "scripted"):
        self.steps = list(steps)
        self.label = label
        self._next = 0

    def decide(self, objective_text: str, brief: str, history: list[dict], records: Records) -> dict:
        if self._next >= len(self.steps):
            return {"tool": "halt_investigation", "rationale": "script exhausted",
                    "args": {"rationale": "The scripted action list is exhausted.", "category": "other"}}
        step = self.steps[self._next]
        self._next += 1
        action = step(records) if callable(step) else step
        args = dict(action.get("args") or {})
        return {"tool": action["tool"], "args": args, "rationale": args.get("rationale")}


class LLMPolicy:
    """A tool-calling chat model, the system prompt, and nothing else."""

    def __init__(self, model: Any, system_prompt: str | None = None, label: str | None = None):
        self.system_prompt = system_prompt or load_system_prompt()
        self.label = label or f"llm:{getattr(model, 'model', None) or getattr(model, 'model_name', None) or type(model).__name__}"
        schemas = tool_schemas()
        # One forced tool call per turn where the provider supports saying so; the loop enforces it regardless.
        for kwargs in ({"tool_choice": "any", "parallel_tool_calls": False}, {"tool_choice": "any"}, {}):
            try:
                self.model = model.bind_tools(schemas, **kwargs)
                break
            except (TypeError, ValueError, NotImplementedError):
                continue
        else:
            raise RuntimeError("this chat model does not support tool calling")

    def _messages(self, objective_text: str, brief: str, history: list[dict]) -> list:
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

        objective = "# Objective of this investigation\n" + objective_text
        if not history:
            return [SystemMessage(self.system_prompt), HumanMessage(objective + "\n\n" + brief)]
        messages: list = [SystemMessage(self.system_prompt), HumanMessage(objective)]
        for item in history[-HISTORY_WINDOW:]:
            messages.append(AIMessage(content="", tool_calls=[{"name": item["tool"], "args": item["args"], "id": item["call_id"]}]))
            messages.append(ToolMessage(content=item["result_text"], tool_call_id=item["call_id"]))
        messages.append(HumanMessage(brief))
        return messages

    def decide(self, objective_text: str, brief: str, history: list[dict], records: Records) -> dict:
        try:
            reply = self.model.invoke(self._messages(objective_text, brief, history))
        except Exception as exc:  # provider and transport errors differ per integration
            return {"tool": "__none__", "args": {}, "rationale": None, "invalid": f"model call failed: {type(exc).__name__}: {str(exc)[:200]}"}
        calls = list(getattr(reply, "tool_calls", None) or [])
        text = reply.content if isinstance(reply.content, str) else str(reply.content)
        if not calls:
            return {"tool": "__none__", "args": {}, "rationale": None, "model_text": text[:1000],
                    "invalid": "no tool call was made; every step must be exactly one tool call from: " + ", ".join(TOOL_NAMES)}
        first = calls[0]
        args = dict(first.get("args") or {})
        return {"tool": first["name"], "args": args, "rationale": args.get("rationale"),
                "model_text": text[:1000] or None, "tool_calls_emitted": len(calls)}


def session_briefing(command: str, run_dir: Any, label: str, objective_text: str, brief: str) -> str:
    """What `LLMPolicy` sends a model, as one document for a tool-calling agent session that steps the loop itself."""
    import json

    return "\n".join([
        "# pvagent agent session",
        f"Run directory: {run_dir}",
        f"Decision maker recorded in the ledger: {label}",
        "",
        "You are the decision maker of this investigation. The system prompt, tools, objective and state brief below are what",
        "the loop gives a language model. Take exactly one action at a time with",
        "",
        f"    {command} step --run {run_dir} --tool <tool name> --args '<JSON object of arguments>'",
        "",
        "Each call executes one tool for real, logs it, runs the benchmark and prints the next state brief. Read it before",
        "choosing the next action. The JSON goes in single quotes, so write it without apostrophes, or put it in a file and",
        "pass --args-file <path> instead of --args. Stop when the output says RUN ENDED.",
        "",
        "An output that ends with a line of the form [page 1 of 3. ...] continues on further pages: run the command that",
        "line names and read every page before you choose an action.",
        "",
        "# System prompt",
        load_system_prompt(),
        "",
        "# Tools (JSON schemas)",
        json.dumps(tool_schemas(), indent=1),
        "",
        "# Objective of this investigation",
        objective_text,
        "",
        brief,
    ])


def make_chat_model(model_name: str | None = None, temperature: float = 0.0) -> Any:
    """Chat model from a 'provider:model' string, e.g. 'anthropic:<model id>' or 'openai:<model id>'."""
    name = model_name or os.environ.get("PVAGENT_MODEL")
    if not name:
        raise RuntimeError(
            "no model configured: pass --model provider:model or set PVAGENT_MODEL, and provide that provider's API key "
            "(for example ANTHROPIC_API_KEY or OPENAI_API_KEY)"
        )
    from langchain.chat_models import init_chat_model

    return init_chat_model(name, temperature=temperature)
