"""Configuration and schema-constrained transport for the action picker."""
from collections.abc import Mapping
from dataclasses import dataclass, field
import json
import os
from urllib.parse import urlsplit


IFM_ENDPOINT = "https://api.ifm.ai/v1"
IFM_ATTEMPTS = 3


class InvalidReply(ValueError):
    """Safe to report without persisting provider text in progress or errors."""


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidReply("duplicate JSON keys")
    return result


def parse_action(response, ids):
    try:
        data = response.json()
    except ValueError as exc:
        raise InvalidReply("malformed response JSON") from exc
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise InvalidReply("expected one completion")
    choice = choices[0]
    reason = choice.get("finish_reason")
    if reason == "length":
        raise InvalidReply("finish_reason=length")
    if reason not in (None, "stop"):
        raise InvalidReply("unexpected finish_reason")
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if content is None or (isinstance(content, str) and not content.strip()):
        raise InvalidReply("empty content")
    if not isinstance(content, str):
        raise InvalidReply("non-text content")
    try:
        decision = json.loads(content, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise InvalidReply("malformed action JSON") from exc
    if (not isinstance(decision, dict) or set(decision) != {"action"}
            or not isinstance(decision["action"], str)):
        raise InvalidReply("invalid action schema")
    if decision["action"] not in ids:
        raise InvalidReply("out-of-menu action ID")
    return decision["action"]


def ifm_messages(choices, context="", *, attempt=1):
    """Use the original IDs and descriptions even when dropping context on retry."""
    def describe(action):
        if isinstance(action, str):
            return action
        tool, args = action["tool"], action.get("args", {})
        if tool == "tandem_reference":
            return "ideal tandem reference"
        if "rs" in args:
            case = " " + args["case"] if "case" in args else ""
            return f"{tool}{case} Rs={args['rs']:g}"
        return " ".join([tool, *map(str, args.values())])

    menu = ({key: describe(value) for key, value in choices.items()}
            if isinstance(choices, Mapping) else list(choices))
    instruction = 'Pick one ID. Return only {"action":"<ID>"} with <ID> replaced. No explanation.'
    if attempt == 2:
        instruction = 'Choose one ID. JSON only: {"action":"<ID>"}'
    elif attempt == 3:
        instruction = 'Output one JSON object with "action" set to one listed ID.'
    return [{"role": "system", "content": instruction},
            {"role": "user", "content": context + json.dumps(menu, separators=(",", ":"))}]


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
        ids = list(choices)
        schema = {"type": "object", "properties": {"action": {"type": "string", "enum": ids}},
                  "required": ["action"], "additionalProperties": False}
        body = {"model": self.model, "temperature": 0, "seed": 73, "max_tokens": 40,
                "messages": messages, "response_format": {"type": "json_schema", "json_schema":
                {"name": "next_pv_action", "strict": True, "schema": schema}}}
        ifm = self.endpoint == IFM_ENDPOINT
        if ifm:
            body.update(max_tokens=4096, chat_template_kwargs={"reasoning_effort": "low"})
        errors = []
        attempts = IFM_ATTEMPTS if ifm else 1
        for attempt in range(1, attempts + 1):
            if attempt > 1:
                body = {**body, "messages": ifm_messages(choices, attempt=attempt)}
            response = journal.http("POST", self.endpoint+"/chat/completions", json=body,
                                    headers={"Authorization": "Bearer "+self.api_key},
                                    timeout=180 if ifm else 90)
            try:
                return parse_action(response, ids)
            except InvalidReply as exc:
                if not ifm:
                    raise
                errors.append(str(exc))
                journal.log("planner_rejection", {"attempt": attempt, "cause": str(exc)})
        raise InvalidReply(f"IFM exhausted {len(errors)} attempts: " + "; ".join(errors))

    def check_endpoint(self, journal):
        try:
            choices = {"ready": "startup check"}
            messages = (ifm_messages(choices) if self.endpoint == IFM_ENDPOINT else
                        [{"role": "user", "content": "Startup check. Select ready."}])
            self.pick(journal, choices, messages)
        except Exception as exc:
            raise ValueError(f"Planner startup check failed for {self.model} at {self.endpoint}: {exc}") from exc
