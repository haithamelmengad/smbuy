"""Thin, swappable LLM wrapper.

The rest of the codebase talks to the LLM only through this module, so the
provider or model can be changed in one place. Default provider is OpenAI;
the model name is read from an env var and is never hardcoded to a version.

Two entry points:
- complete_json(): a plain JSON-returning call (used by ranking).
- complete_schema(): a schema-enforced structured-output call (used by
  extraction) that guarantees the response parses into the given Pydantic model.
"""

from __future__ import annotations

import json
import os
from typing import Type, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL_ENV = "SMB_PE_MATCHER_MODEL"
FALLBACK_MODEL = "gpt-4o-mini"


def get_model_name() -> str:
    """Resolve the model name from the environment, with a safe fallback."""
    return os.environ.get(DEFAULT_MODEL_ENV, FALLBACK_MODEL)


def _client():
    """Construct the OpenAI client lazily so import never requires a key."""
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Export it before running the tool."
        )
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise RuntimeError(
            "The 'openai' package is required. Install requirements.txt."
        ) from exc
    return OpenAI(api_key=api_key)


def complete_schema(
    system_prompt: str,
    user_prompt: str,
    schema_model: Type[T],
    temperature: float = 0.0,
) -> T:
    """Run a schema-enforced structured-output call and return a parsed model.

    Uses the OpenAI structured-outputs API so the response is guaranteed to
    conform to ``schema_model``. Falls back to JSON-mode + validation if the
    SDK is older and lacks ``.parse``.
    """
    client = _client()
    model = get_model_name()
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    parse_api = getattr(getattr(client, "beta", None), "chat", None)
    if parse_api is not None:
        completion = client.beta.chat.completions.parse(
            model=model,
            messages=messages,
            response_format=schema_model,
            temperature=temperature,
        )
        parsed = completion.choices[0].message.parsed
        if parsed is not None:
            return parsed

    # Fallback: JSON mode, then validate ourselves.
    completion = client.chat.completions.create(
        model=model,
        messages=messages,
        response_format={"type": "json_object"},
        temperature=temperature,
    )
    raw = completion.choices[0].message.content or "{}"
    return schema_model.model_validate_json(raw)


def complete_json(
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.0,
) -> dict:
    """Run a JSON-mode call and return the parsed dict."""
    client = _client()
    model = get_model_name()
    completion = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
        temperature=temperature,
    )
    raw = completion.choices[0].message.content or "{}"
    return json.loads(raw)
