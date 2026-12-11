"""AI gateway: one setting (config/models.yaml) picks the provider and model.

Everything in the workbench calls `complete()` and never talks to a provider directly.
To switch between hosted and local models, change `active` in config/models.yaml.

Profiles:
  gemini/<model>  -> Google Gemini API (needs GEMINI_API_KEY in .env or the environment)
  ollama/<model>  -> local Ollama server at `api_base` (no key needed)
"""
from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "models.yaml"
ENV_PATH = ROOT / ".env"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
TIMEOUT_S = 120


class GatewayError(RuntimeError):
    """Raised when the model cannot be reached or answers with an error."""


def _load_env() -> None:
    """Read .env (KEY=VALUE lines) into os.environ without overriding real variables."""
    if not ENV_PATH.exists():
        return
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def load_profile(path: Path = CONFIG_PATH) -> dict:
    """Return the active profile: {'provider', 'model', 'api_base'}."""
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    name = config["active"]
    profile = config["profiles"][name]
    provider, _, model = profile["model"].partition("/")
    if not model:
        raise GatewayError(f"models.yaml: '{name}' must look like 'provider/model'")
    return {"provider": provider, "model": model, "api_base": profile.get("api_base")}


def _post_json(url: str, body: dict, headers: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as res:
            return json.loads(res.read().decode("utf-8"))
    except OSError as exc:  # URLError and timeouts are OSError subclasses
        raise GatewayError(f"model unreachable: {exc}") from exc


def complete(prompt: str, system: str | None = None) -> str:
    """Send one prompt to the active model and return the text of its answer."""
    _load_env()
    profile = load_profile()

    if profile["provider"] == "gemini":
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise GatewayError("GEMINI_API_KEY is not set (add it to .env)")
        body: dict = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        out = _post_json(
            GEMINI_URL.format(model=profile["model"]),
            body,
            headers={"x-goog-api-key": key},
        )
        try:
            return out["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError) as exc:
            raise GatewayError(f"unexpected Gemini answer: {out}") from exc

    if profile["provider"] == "ollama":
        if not profile["api_base"]:
            raise GatewayError("models.yaml: ollama profiles need api_base")
        body = {"model": profile["model"], "prompt": prompt, "stream": False}
        if system:
            body["system"] = system
        out = _post_json(profile["api_base"].rstrip("/") + "/api/generate", body)
        return out.get("response", "")

    raise GatewayError(f"unknown provider: {profile['provider']}")
