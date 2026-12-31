"""Minimal client for any OpenAI-compatible chat endpoint (Groq, Gemini, OpenAI)."""
import json
import time

import httpx

from . import config

# Running token count, read by the evaluation harness to estimate cost.
usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}


def available() -> bool:
    return bool(config.get("LLM_API_KEY"))


def model_name() -> str:
    return config.get("LLM_MODEL", "llama-3.3-70b-versatile") if available() else "rules"


def chat_json(system: str, user: str, attempts: int = 3) -> dict:
    url = config.get("LLM_BASE_URL", "https://api.groq.com/openai/v1") + "/chat/completions"
    body = {
        "model": model_name(),
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    headers = {"Authorization": f"Bearer {config.get('LLM_API_KEY')}"}
    for attempt in range(attempts):
        try:
            r = httpx.post(url, json=body, headers=headers, timeout=20)
            r.raise_for_status()
            data = r.json()
            usage["calls"] += 1
            for key in ("prompt_tokens", "completion_tokens"):
                usage[key] += (data.get("usage") or {}).get(key, 0)
            return json.loads(data["choices"][0]["message"]["content"])
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            if attempt == attempts - 1:
                raise
            time.sleep(2 ** (attempt + 1))
    raise RuntimeError("unreachable")
