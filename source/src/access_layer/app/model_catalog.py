"""List the models a provider offers right now, from its own endpoint. Standard library only.

Purpose:
    The settings page should not carry a hard-coded model list. This module asks each source:
    - OA chat: Open Anonymity's public ``/chat/model-tickets`` (every model OA sells keys for, with its
      ticket cost), labelled and dated from OpenRouter's public ``/api/v1/models`` when that answers.
    - Gemini: ``GET /v1beta/models`` (header ``x-goog-api-key``), models that support generateContent.
    - OpenAI, xAI: ``GET /v1/models`` (``Authorization: Bearer``).
    - Anthropic: ``GET /v1/models`` (``x-api-key`` and ``anthropic-version``).
    Only current text chat models are listed (no image, audio, video, embedding or deprecated
    models; see _is_listed), newest first. OA chat entries carry their vendor
    (the OpenRouter prefix: google, anthropic, openai, x-ai, ...) so the page can group them.

Security:
    Only the fixed provider hosts below are contacted, so a page cannot send a key elsewhere. Keys go
    only in request headers, never in URLs, logs or error messages.

Failure codes:
    - ModuleError("app.model_catalog", "bad_provider" | "missing_api_key" | "models_unavailable", ...)
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Callable, Optional

from ..core import ModuleError
from ..front.llm import _is_api_key_error
from ..net import transport
from ..webfetch.fetch import DEFAULT_USER_AGENT
from .model_directory import DEPRECATED, effort_levels

MODULE = "app.model_catalog"
MAX_MODELS = 1000
_ID_RE = re.compile(r"^[A-Za-z0-9~][A-Za-z0-9._:/@~+-]{0,199}$")
# The same generic browser User-Agent as every page fetch: never the app's name (C14, FIX61).
_USER_AGENT = DEFAULT_USER_AGENT

OA_MODEL_TICKETS_URL = "https://org.openanonymity.ai/chat/model-tickets"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"

# provider -> fixed models endpoint and how it authenticates.
PROVIDER_ENDPOINTS: dict[str, dict[str, str]] = {
    "gemini": {"url": "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000", "auth": "goog"},
    "openai": {"url": "https://api.openai.com/v1/models", "auth": "bearer"},
    "xai": {"url": "https://api.x.ai/v1/models", "auth": "bearer"},
    "anthropic": {"url": "https://api.anthropic.com/v1/models?limit=1000", "auth": "anthropic"},
}

# Host of a configured base_url -> provider, so a saved option can list its provider's models.
PROVIDER_HOSTS = {
    "generativelanguage.googleapis.com": "gemini",
    "api.openai.com": "openai",
    "api.x.ai": "xai",
    "api.anthropic.com": "anthropic",
}

# Models that are not text chat models (image, video, audio, speech, music, embedding, moderation,
# agent-only, coding-only). The planner needs a chat model, so these are never listed.
_NOT_CHAT = re.compile(
    r"(image|imagen|imagine|nano-banana|dall-e|sora|veo|genie|lyria|gemini-omni|embed|tts|audio|realtime|"
    r"transcribe|whisper|voice|speech|-live|live-|translate|moderation|deep-research|antigravity|robotics|"
    r"computer-use|search-preview|codex|cyber|rosalind|decision|aqa|chat-latest)"
)


def _is_listed(provider: str, model_id: str) -> bool:
    """A current text chat model: not a non-chat model, not a batch variant, not deprecated."""
    low = model_id.lower()
    if low.endswith(":batch") or _NOT_CHAT.search(low):
        return False
    return model_id not in DEPRECATED.get(provider, frozenset())


HttpFn = Callable[[str, dict[str, str], float], tuple[int, Any]]


def _err(code: str, message: str) -> ModuleError:
    return ModuleError(MODULE, code, message)


def _http_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
    req = urllib.request.Request(url, method="GET")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", _USER_AGENT)
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with transport.urlopen(req, timeout=timeout, purpose="model list") as resp:
            status, raw = resp.status, resp.read(8_000_000)
    except ModuleError:
        raise
    except urllib.error.HTTPError as exc:
        status = exc.code
        try:
            raw = exc.read(16_384) or b""
        except Exception:
            raw = b""
        try:
            exc.close()
        except Exception:
            pass
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # The reason only; never the request (it may carry a key in a header).
        raise _err("models_unavailable", f"could not reach the model list ({type(exc).__name__})") from None
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None


def _version_key(model_id: str) -> tuple[float, ...]:
    nums = re.findall(r"\d+(?:\.\d+)?", model_id.split("/")[-1])
    return tuple(float(n) for n in nums[:3]) or (0.0,)


def _sorted(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Newest first (created date, else the version number in the id).
    return sorted(
        models,
        key=lambda m: (-(m.get("created") or 0), tuple(-v for v in _version_key(m["id"])), m["id"]),
    )


def _clean_id(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if s.startswith("models/"):
        s = s[len("models/"):]
    return s if _ID_RE.fullmatch(s) else None


def _created(raw: Any) -> Optional[int]:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int) and raw > 0:
        return raw
    if isinstance(raw, str):
        try:
            return int(datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return None
    return None


def _label(raw: Any) -> Optional[str]:
    return raw.strip()[:120] if isinstance(raw, str) and raw.strip() else None


def list_provider_models(provider: str, api_key: Optional[str], *, http: HttpFn = _http_get, timeout: float = 15.0) -> list[dict[str, Any]]:
    """Every model ``provider`` offers to this key: [{id, label, created}], newest first."""
    ep = PROVIDER_ENDPOINTS.get(provider)
    if ep is None:
        raise _err("bad_provider", f"provider must be one of {sorted(PROVIDER_ENDPOINTS)}")
    if not api_key:
        raise _err("missing_api_key", "Paste the API key first; the provider lists its models only to a key.")
    headers = {
        "bearer": {"Authorization": f"Bearer {api_key}"},
        "goog": {"x-goog-api-key": api_key},
        "anthropic": {"x-api-key": api_key, "anthropic-version": "2023-06-01"},
    }[ep["auth"]]
    status, data = http(ep["url"], headers, timeout)
    if status in (401, 403) or (
        status == 400
        and data is not None
        and _is_api_key_error(status, json.dumps(data).encode("utf-8"))
    ):
        raise _err("models_unavailable", "The provider refused the API key.")
    if status != 200 or not isinstance(data, dict):
        raise _err("models_unavailable", f"The provider's model list answered HTTP {status}.")
    items = data.get("models") if provider == "gemini" else data.get("data")
    if not isinstance(items, list):
        raise _err("models_unavailable", "The provider's model list has an unexpected shape.")
    out: dict[str, dict[str, Any]] = {}
    for item in items[: MAX_MODELS * 2]:
        if not isinstance(item, dict):
            continue
        mid = _clean_id(item.get("id") if provider != "gemini" else item.get("name"))
        if mid is None or mid in out or not _is_listed(provider, mid):
            continue
        out[mid] = {
            "id": mid,
            "label": _label(item.get("display_name") or item.get("displayName")),
            "created": _created(item.get("created") if provider != "anthropic" else item.get("created_at")),
            "efforts": effort_levels(provider, mid),
        }
    return _sorted(list(out.values()))[:MAX_MODELS]


# OpenRouter vendor -> provider, to drop models the provider's docs mark deprecated.
_OA_VENDOR_PROVIDER = {"google": "gemini", "openai": "openai", "x-ai": "xai", "anthropic": "anthropic"}


def list_oa_models(*, http: HttpFn = _http_get, timeout: float = 15.0) -> list[dict[str, Any]]:
    """Every model Open Anonymity sells keys for: [{id, vendor, label, created, tickets}], newest first."""
    status, data = http(OA_MODEL_TICKETS_URL, {}, timeout)
    if status != 200 or not isinstance(data, dict):
        raise _err("models_unavailable", f"Open Anonymity's model list answered HTTP {status}.")
    meta: dict[str, dict[str, Any]] = {}
    try:  # Names and dates only; the list still works without them.
        st, orl = http(OPENROUTER_MODELS_URL, {}, timeout)
        if st == 200 and isinstance(orl, dict) and isinstance(orl.get("data"), list):
            for m in orl["data"]:
                if isinstance(m, dict) and isinstance(m.get("id"), str):
                    meta[m["id"]] = m
    except ModuleError:
        pass
    out = []
    for raw_id, cost in data.items():
        mid = _clean_id(raw_id)
        if mid is None or isinstance(cost, bool) or not isinstance(cost, int) or cost < 1:
            continue
        vendor = mid.lstrip("~").split("/")[0] if "/" in mid else "other"
        native = mid.split("/", 1)[-1]
        provider = _OA_VENDOR_PROVIDER.get(vendor, "")
        if provider == "anthropic":
            native = native.replace(".", "-")
        if not _is_listed(provider, native):
            continue
        m = meta.get(mid, {})
        out.append(
            {
                "id": mid,
                "vendor": vendor,
                "label": _label(m.get("name")),
                "created": _created(m.get("created")),
                "tickets": cost,
            }
        )
    return _sorted(out)[:MAX_MODELS]
