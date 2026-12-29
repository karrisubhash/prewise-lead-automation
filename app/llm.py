"""Minimal client for any OpenAI-compatible chat endpoint (Groq, Gemini, OpenAI)."""
import json
import time

import httpx

from . import config


def available() -> bool:
    return bool(config.get("LLM_API_KEY"))


def chat_json(system: str, user: str, attempts: int = 3) -> dict:
    url = config.get("LLM_BASE_URL", "https://api.groq.com/openai/v1") + "/chat/completions"
    body = {
        "model": config.get("LLM_MODEL", "llama-3.3-70b-versatile"),
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    headers = {"Authorization": f"Bearer {config.get('LLM_API_KEY')}"}
    for attempt in range(attempts):
        try:
            r = httpx.post(url, json=body, headers=headers, timeout=20)
            r.raise_for_status()
            return json.loads(r.json()["choices"][0]["message"]["content"])
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            if attempt == attempts - 1:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")
