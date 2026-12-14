"""Configuration and schema-constrained transport for the action picker."""
from dataclasses import dataclass, field
import json
import os
from urllib.parse import urlsplit


class FixedPicker:
    """For reviewed topics without a configured endpoint. Choose only offered actions."""
    model = "deterministic-menu"
    endpoint = None

    def check_endpoint(self, journal):
        pass

    def pick(self, journal, choices, messages):
        order = ("diagnose", "helioloop_device", "solcore", "materials", "literature", "web", "tandem_reference")
        return min(choices, key=lambda option: order.index(choices[option]["tool"]))


def api_endpoint(url_text):
    url = urlsplit(url_text)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or url.query or url.fragment):
        raise ValueError("LLM_API_URL must be an HTTP(S) API URL without credentials, query or fragment")
    return url_text.rstrip("/").removesuffix("/chat/completions")


@dataclass(frozen=True)
class Planner:
    endpoint: str
    model: str
    api_key: str = field(repr=False)

    @classmethod
    def from_env(cls, config=None):
        names = ("LLM_API_URL", "LLM_MODEL_NAME", "LLM_API_KEY")
        settings = os.environ if config is None else config
        values = [settings.get(name, "").strip() for name in names]
        missing = [name for name, value in zip(names, values) if not value]
        if missing:
            raise ValueError("Missing required planner configuration: " + ", ".join(missing))
        endpoint, model, api_key = values
        return cls(api_endpoint(endpoint), model, api_key)

    def pick(self, journal, choices, messages):
        schema = {"type": "object", "properties": {"action": {"type": "string", "enum": list(choices)}},
                  "required": ["action"], "additionalProperties": False}
        body = {"model": self.model, "temperature": 0, "seed": 73, "max_tokens": 40,
                "messages": messages, "response_format": {"type": "json_schema", "json_schema":
                {"name": "next_pv_action", "strict": True, "schema": schema}}}
        response = journal.http("POST", self.endpoint+"/chat/completions", json=body,
                                headers={"Authorization": "Bearer "+self.api_key}, timeout=90).json()
        decision = json.loads(response["choices"][0]["message"]["content"])
        if (not isinstance(decision, dict) or set(decision) != {"action"}
                or not isinstance(decision["action"], str) or decision["action"] not in choices):
            raise ValueError("Planner returned an action outside the supplied schema")
        return decision["action"]

    def check_endpoint(self, journal):
        try:
            self.pick(journal, ["ready"], [{"role": "user", "content": "Startup check. Select ready."}])
        except Exception as exc:
            raise ValueError(f"Planner startup check failed for {self.model} at {self.endpoint}: {exc}") from exc
