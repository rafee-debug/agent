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
