"""Optional OpenAI-compatible LLM adapter (only used when LLM_API_KEY is set)."""
from __future__ import annotations

import json

import httpx

from .. import config
from .prompt import build_system_prompt, user_prompt

_SYSTEM = build_system_prompt()


def available() -> bool:
    return bool(config.LLM_API_KEY)


async def compile_with_llm(text: str, lint_errors: list[str] | None = None) -> dict | None:
    if not available():
        return None
    payload = {
        "model": config.LLM_MODEL,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": user_prompt(text, lint_errors)},
        ],
    }
    headers = {"Authorization": f"Bearer {config.LLM_API_KEY}"}
    try:
        async with httpx.AsyncClient(timeout=config.LLM_TIMEOUT_S) as client:
            response = await client.post(f"{config.LLM_BASE_URL.rstrip('/')}/chat/completions",
                                         json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
            content = data["choices"][0]["message"]["content"]
            return _parse_json(content)
    except Exception:
        return None


def _parse_json(content: str) -> dict | None:
    content = content.strip()
    if content.startswith("```"):
        content = content.strip("`")
        if content.lower().startswith("json"):
            content = content[4:]
    try:
        result = json.loads(content)
        return result if isinstance(result, dict) else None
    except Exception:
        start, end = content.find("{"), content.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(content[start:end + 1])
            except Exception:
                return None
    return None
