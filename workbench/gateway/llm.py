"""Chat models: acall(name, system, user, schema) -> validated Pydantic object.

Providers are OpenAI-compatible endpoints chosen by a profile in config/models.yaml
(see config.py). The gateway adds: validation against a schema with up to three attempts,
transport retries, content-addressed caching, a concurrency limit and usage counters.

    from workbench.gateway import acall, Plan, TextAnswer
    plan = await acall("plan", SYSTEM, prompt, Plan)          # JSON, validated
    out = await acall("answer", SYSTEM, prompt, TextAnswer)   # free text
    out.answer, out.reasoning, out.info

`schema=TextAnswer` skips JSON validation: the reply is taken as text. The reasoning of thinking
models (<think>…</think>, or a reasoning field) is removed from the answer and returned apart.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

from pydantic import BaseModel, ValidationError

from . import cache, config, usage
from .errors import ProviderError, SchemaValidationError

log = logging.getLogger("gateway.llm")

MAX_SCHEMA_ATTEMPTS = 3       # outputs that do not match the schema are asked again, this many times in total
MAX_TRANSPORT_ATTEMPTS = 3    # network / rate-limit / truncated-answer retries inside one attempt
THINK_RX = re.compile(r"<think>.*?</think>", re.S)
FENCE_RX = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0")


class TextAnswer(BaseModel):
    """A free-text reply, with the model's reasoning and the call's details."""
    answer: str
    reasoning: str = ""
    info: dict[str, Any] = {}


class Plan(BaseModel):
    """The planner's reply for a document or a brief: legal questions to look up."""
    queries: list[str] = []
    language: str | None = None
    summary: str | None = None


# ---------------------------------------------------------------- text helpers
def split_thinking(text: str | None) -> tuple[str, str]:
    """«<think> reasoning </think> answer» -> (answer, reasoning). Some servers drop the opening tag."""
    text = text or ""
    thoughts = re.findall(r"<think>(.*?)</think>", text, re.S)
    answer = THINK_RX.sub("", text)
    if "</think>" in answer:
        before, answer = answer.rsplit("</think>", 1)
        thoughts.append(before)
    if "<think>" in answer and "</think>" not in answer:      # cut in the middle of the reasoning
        answer, rest = answer.split("<think>", 1)
        thoughts.append(rest)
    return answer.strip(), "\n".join(t.strip() for t in thoughts if t.strip())


def extract_json(text: str) -> Any:
    """The JSON object in a reply: inside a markdown fence, or between the first { and the last }."""
    m = FENCE_RX.search(text or "")
    body = m.group(1) if m else (text or "")
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the reply")
    return json.loads(body[start:end + 1])


# ---------------------------------------------------------------- concurrency
_semaphores: dict[int, tuple[asyncio.AbstractEventLoop, asyncio.Semaphore]] = {}


def _semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    entry = _semaphores.get(id(loop))
    if entry is None or entry[0] is not loop:       # the entry keeps its loop alive, so the id cannot be reused
        entry = (loop, asyncio.Semaphore(config.concurrency()))
        _semaphores[id(loop)] = entry
    return entry[1]


# ---------------------------------------------------------------- provider
def _client(p: config.Profile):
    from openai import AsyncOpenAI

    key = os.environ.get(p.api_key_env) if p.api_key_env else None
    local = any(h in p.base_url for h in LOCAL_HOSTS)
    if not key and (local or not p.api_key_env):
        key = "local"                                 # local servers ignore the key
    if not key:
        raise ProviderError(f"set {p.api_key_env} in the environment or in .env (see .env.example)")
    return AsyncOpenAI(api_key=key, base_url=p.base_url, timeout=config.task_timeout(), max_retries=0)


async def _chat(p: config.Profile, messages: list[dict]) -> tuple[str, str, dict]:
    """One reply from the provider: (answer, reasoning, info). Retries transport errors and truncated replies."""
    client = _client(p)
    max_tokens = p.max_tokens
    last_err: Exception | None = None
    try:
        for attempt in range(MAX_TRANSPORT_ATTEMPTS):
            try:
                r = await client.chat.completions.create(
                    model=p.model, messages=messages, temperature=p.temperature,
                    top_p=p.top_p, max_tokens=max_tokens)
            except Exception as e:                    # network, rate limit, server error
                last_err = e
                usage.bump("llm_errors")
                log.warning("llm error (%s: %s), attempt %d", type(e).__name__, e, attempt + 1)
                await asyncio.sleep(5 * (attempt + 1))
                continue
            choice = r.choices[0]
            answer, reasoning = split_thinking(choice.message.content)
            extra = getattr(choice.message, "reasoning_content", None) or getattr(choice.message, "reasoning", None)
            if extra:
                reasoning = (str(extra) + "\n" + reasoning).strip()
            u = getattr(r, "usage", None)
            info = {"profile": p.name, "model": p.model, "finish_reason": choice.finish_reason,
                    "max_tokens": max_tokens, "prompt_tokens": getattr(u, "prompt_tokens", None),
                    "completion_tokens": getattr(u, "completion_tokens", None)}
            if (choice.finish_reason == "length" or not answer) and attempt < MAX_TRANSPORT_ATTEMPTS - 1:
                log.warning("answer cut or empty (finish_reason=%s): retrying with twice the room", choice.finish_reason)
                max_tokens *= 2
                continue
            if choice.finish_reason == "length":
                info["warning"] = "answer may be incomplete (token limit reached)"
            usage.bump("llm_calls")
            usage.bump("prompt_tokens", info["prompt_tokens"] or 0)
            usage.bump("completion_tokens", info["completion_tokens"] or 0)
            return answer, reasoning, info
    finally:
        await client.close()
    raise ProviderError(f"LLM failed after {MAX_TRANSPORT_ATTEMPTS} attempts: {last_err}")


def _mock(name: str, schema: type[BaseModel]) -> BaseModel:
    """Offline stand-in for tests: a text reply says so, a schema gets its defaults."""
    if schema is TextAnswer:
        return TextAnswer(answer=f"[mock:{name}] no model is configured",
                          info={"profile": config.MOCK, "model": config.MOCK, "finish_reason": "stop"})
    try:
        return schema.model_validate({})
    except ValidationError as e:
        raise SchemaValidationError(f"mock output for {name} does not match {schema.__name__}: {e}") from e


async def _run(p: config.Profile, name: str, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
    if p.name == config.MOCK:
        return _mock(name, schema)
    messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if schema is TextAnswer:
        answer, reasoning, info = await _chat(p, messages)
        return TextAnswer(answer=answer, reasoning=reasoning, info=info)
    err: Exception | None = None
    for _ in range(MAX_SCHEMA_ATTEMPTS):
        reply, _, _ = await _chat(p, messages)
        try:
            return schema.model_validate(extract_json(reply))
        except (ValueError, ValidationError) as e:    # json errors are ValueError subclasses
            err = e
            usage.bump("schema_retries")
            messages = messages + [
                {"role": "assistant", "content": reply},
                {"role": "user", "content": f"Your reply was not valid: {e}. Reply again with only the JSON "
                                            f"object that matches the required schema."},
            ]
    raise SchemaValidationError(f"{name}: no valid {schema.__name__} after {MAX_SCHEMA_ATTEMPTS} attempts: {err}")


# ---------------------------------------------------------------- public API
async def acall(name: str, system: str, user: str, schema: type[BaseModel], model: str | None = None) -> BaseModel:
    """Ask the configured model. `name` names the step (plan, answer, check…) and picks MODEL_FAST for the cheap ones.
    `model` overrides the profile. The result is a validated `schema` instance, from the cache when possible."""
    p = config.profile(model) if model else config.profile_for_step(name)
    k = cache.key(p.name, p.base_url, p.model, name, schema.__name__, system, user)
    hit = cache.get("llm", k)
    if hit is not None:
        usage.bump("llm_cached")
        return schema.model_validate_json(hit)
    async with _semaphore():
        out = await _run(p, name, system, user, schema)
    cache.put("llm", k, out.model_dump_json())
    return out


def describe() -> str:
    """The model in use, for logs: profile, model id, endpoint."""
    p = config.profile()
    return f"{p.name}: {p.model} @ {p.base_url or '(mock, no network)'}"


def list_models() -> list[str]:
    """Model ids the active endpoint offers (sync: used by the health check)."""
    from openai import OpenAI

    p = config.profile()
    if p.name == config.MOCK:
        return [config.MOCK]
    key = os.environ.get(p.api_key_env) if p.api_key_env else "local"
    client = OpenAI(api_key=key or "local", base_url=p.base_url, timeout=30, max_retries=0)
    return sorted(m.id for m in client.models.list().data)
