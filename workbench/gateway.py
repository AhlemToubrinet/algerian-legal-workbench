"""AI gateway: one setting (config/models.yaml) picks the provider and model.

Every profile is an OpenAI-compatible chat endpoint, so the same client serves a hosted API
(ai-grid, Gemini…) and a local model (Ollama, vLLM, LM Studio). Switch with:
    active: local                 in config/models.yaml
    JO_LLM_PROFILE=local          environment variable
    python run.py --profile local tasks.json answers.json

`LLM.complete(system, prompt)` -> (answer, reasoning, info). The reasoning of thinking models
(<think>…</think>, or a separate reasoning field) is removed from the answer and returned apart.
"""
from __future__ import annotations

import getpass
import logging
import os
import re
import sys
import time
from pathlib import Path

log = logging.getLogger("workbench.gateway")
THINK_RX = re.compile(r"<think>.*?</think>", re.S)


# ---------------------------------------------------------------- configuration
def load_dotenv(path: Path) -> None:
    """KEY=VALUE lines of .env into the environment (existing variables win). No dependency needed."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


def load_profile(models_yaml: Path, name: str | None = None) -> tuple[str, dict]:
    """(profile name, settings) from config/models.yaml; `name` None = the `active` profile."""
    import yaml
    cfg = yaml.safe_load(models_yaml.read_text(encoding="utf-8")) if models_yaml.exists() else {}
    profiles = (cfg or {}).get("profiles", {})
    name = name or (cfg or {}).get("active")
    if name not in profiles:
        raise KeyError(f"LLM profile «{name}» not found in {models_yaml} (profiles: {', '.join(profiles)})")
    return name, dict(profiles[name] or {})


# ---------------------------------------------------------------- reasoning of thinking models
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


# ---------------------------------------------------------------- the client
class LLM:
    def __init__(self, settings):
        from openai import OpenAI
        self.cfg = settings
        if not settings.llm_base_url or not settings.llm_model:
            raise ValueError(f"profile «{settings.llm_profile}» needs base_url and model in config/models.yaml")
        env = settings.llm_api_key_env
        key = os.environ.get(env) if env else None
        local = any(h in settings.llm_base_url for h in ("localhost", "127.0.0.1", "0.0.0.0"))
        if not key and (local or not env):
            key = "local"                                      # local servers ignore the key
        if not key:
            if sys.stdin and sys.stdin.isatty():
                key = getpass.getpass(f"{env} (API key, not shown): ")
            else:
                raise RuntimeError(f"set {env} in the environment or in .env (see .env.example)")
        self.client = OpenAI(api_key=key, base_url=settings.llm_base_url, timeout=settings.llm_timeout, max_retries=2)

    @property
    def name(self) -> str:
        return f"{self.cfg.llm_profile}: {self.cfg.llm_model} @ {self.cfg.llm_base_url}"

    def models(self) -> list[str]:
        return sorted(m.id for m in self.client.models.list().data)

    def complete(self, system: str, prompt: str) -> tuple[str, str, dict]:
        cfg = self.cfg
        max_tokens = cfg.max_tokens
        last_err = None
        for attempt in range(cfg.llm_retries + 1):
            try:
                r = self.client.chat.completions.create(
                    model=cfg.llm_model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    temperature=cfg.temperature, top_p=cfg.top_p, max_tokens=max_tokens)
            except Exception as e:                             # network, rate limit, server error
                last_err = e
                log.warning("llm error (%s: %s), attempt %d", type(e).__name__, e, attempt + 1)
                time.sleep(5 * (attempt + 1))
                continue
            choice = r.choices[0]
            answer, reasoning = split_thinking(choice.message.content)
            extra = getattr(choice.message, "reasoning_content", None) or getattr(choice.message, "reasoning", None)
            if extra:
                reasoning = (str(extra) + "\n" + reasoning).strip()
            usage = getattr(r, "usage", None)
            info = {"profile": cfg.llm_profile, "model": cfg.llm_model, "finish_reason": choice.finish_reason,
                    "max_tokens": max_tokens, "prompt_tokens": getattr(usage, "prompt_tokens", None),
                    "completion_tokens": getattr(usage, "completion_tokens", None)}
            if (choice.finish_reason == "length" or not answer) and attempt < cfg.llm_retries:
                log.warning("answer cut or empty (finish_reason=%s, max_tokens=%d): retrying with twice the room",
                            choice.finish_reason, max_tokens)
                max_tokens *= 2
                continue
            if choice.finish_reason == "length":
                info["warning"] = "answer may be incomplete (token limit reached)"
            return answer, reasoning, info
        raise RuntimeError(f"LLM failed after {cfg.llm_retries + 1} attempts: {last_err}")
