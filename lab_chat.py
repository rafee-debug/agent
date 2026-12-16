"""Bounded, tool-free discussion using the operator's configured model."""

import json

import requests

from pvagent.planner import IFM_ENDPOINT, Planner


MAX_MESSAGE = 2000
HISTORY_LIMIT = 60
CHAT_PROMPT = (
    "You are the HelioLoop solar-cell research assistant. Help frame testable questions, interpret "
    "the supplied run summary, and explain photovoltaic methods. Distinguish measured data from "
    "simulated results and hypotheses. Cite only references supplied in this conversation and "
    "acknowledge missing evidence. You have no tools and cannot start, approve, or claim a research "
    "run. Direct the operator to submit a question with a target PCE to start research. Reply in the "
    "operator's language unless asked otherwise."
)


def history(path):
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def complete(planner_config, question, turns, context):
    question = question.strip()
    if not 3 <= len(question) <= MAX_MESSAGE:
        raise ValueError(f"Enter a chat message of 3 to {MAX_MESSAGE} characters.")
    if any(key and key in question for key in (planner_config.get("LLM_API_KEY"), *json.loads(
            planner_config.get("IFM_API_KEYS", "[]")))):
        raise ValueError("Enter API keys in Settings.")
    planner = Planner.from_env(planner_config)
    messages = [{"role": "system", "content": CHAT_PROMPT},
                {"role": "user", "content": "Current lab summary: " + context}]
    messages.extend(turns[-10:])
    messages.append({"role": "user", "content": question})
    body = {"model": planner.model, "messages": messages, "max_tokens": 1600, "temperature": 0.2}
    if planner.endpoint == IFM_ENDPOINT:
        body["chat_template_kwargs"] = {"reasoning_effort": "low"}
    try:
        response = requests.post(planner.endpoint + "/chat/completions", json=body,
                                 headers={"Authorization": "Bearer " + planner.api_key},
                                 timeout=(4, 24), allow_redirects=False)
        if response.status_code != 200:
            raise ValueError(f"Chat provider returned HTTP {response.status_code}. Check Settings and try again.")
        payload = response.json()
        reply = payload["choices"][0]["message"]["content"]
    except requests.RequestException as exc:
        raise ValueError("The chat model did not complete the request. Try again from Chat Space.") from exc
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("The chat model returned an unreadable reply.") from exc
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError("The chat model returned an empty reply.")
    return [*turns, {"role": "user", "content": question},
            {"role": "assistant", "content": reply.strip()[:6000]}][-HISTORY_LIMIT:]
