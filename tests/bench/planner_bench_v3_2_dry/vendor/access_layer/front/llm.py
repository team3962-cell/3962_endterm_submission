"""OpenAI-compatible chat-completions HTTP client using Python standard library only.

Purpose:
    Provide `make_llm` returning a synchronous `LlmCall` callable that posts
    chat-completion requests to `{base_url}/chat/completions` with temperature 0.
    Enforces HTTPS for remote endpoints (HTTP allowed only for loopback hosts)
    and keeps `api_key` strictly in the `Authorization: Bearer` request header.

Inputs / Outputs:
    - LlmCall = Callable[[list[dict[str, str]]], str]
    - make_llm(base_url, model, api_key, timeout=60) -> LlmCall

Failure codes (ModuleError with module="front.llm"):
    - bad_llm_url: base_url is malformed, contains whitespace/userinfo/query, or lacks a host.
    - insecure_llm_url: base_url is not https:// on a non-loopback host.
    - bad_config: model, api_key, or timeout is invalid.
    - bad_messages: messages argument is not a non-empty list of role/content dicts.
    - redirect_refused: endpoint responded with a 3xx HTTP redirect.
    - http_error: endpoint returned a non-2xx HTTP status (details includes `status`, no headers).
    - timeout: request timed out.
    - request_failed: network/transport error.
    - bad_response: response body is not valid JSON or lacks choices[0].message.content.
"""
from __future__ import annotations

import contextvars
import http.client
import ipaddress
import json
import math
import socket
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from ..core import ModuleError

MOD = "front.llm"
LlmCall = Callable[[list[dict[str, str]]], str]

_LLM_OBSERVER: contextvars.ContextVar[Callable[..., None] | None] = contextvars.ContextVar(
    "front_llm_observer", default=None
)
_LLM_OBSERVER_SUPPRESSED: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "front_llm_observer_suppressed", default=False
)


@contextmanager
def observe_llm_calls(observer: Callable[..., None]) -> Iterator[None]:
    """Install a per-context observer notified on outbound LLM calls."""
    token = _LLM_OBSERVER.set(observer)
    try:
        yield
    finally:
        _LLM_OBSERVER.reset(token)


@contextmanager
def suppress_llm_observer() -> Iterator[None]:
    """Suppress implicit `make_llm` observer firing when an outer caller already recorded."""
    token = _LLM_OBSERVER_SUPPRESSED.set(True)
    try:
        yield
    finally:
        _LLM_OBSERVER_SUPPRESSED.reset(token)


def notify_llm_call(
    *,
    url: str | None,
    messages: list[dict[str, Any]],
    slot: str | None = None,
    purpose: str | None = None,
) -> None:
    """Notify any active LLM observer of a model call."""
    observer = _LLM_OBSERVER.get()
    if observer is not None:
        observer(url=url, messages=messages, slot=slot, purpose=purpose)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        if fp is not None:
            try:
                fp.close()
            except Exception:
                pass
        raise ModuleError(
            MOD,
            "redirect_refused",
            f"LLM endpoint returned HTTP {code} redirect",
            {"status": code},
        )


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _is_loopback(host: str) -> bool:
    low = host.rstrip(".").lower()
    if low == "localhost" or low.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(low).is_loopback
    except ValueError:
        return False


def _redact(text: str, secret: str | None) -> str:
    if secret:
        return text.replace(secret, "[REDACTED]")
    return text


def _validate_messages(messages: list[dict[str, str]]) -> None:
    if not isinstance(messages, list) or not messages:
        raise ModuleError(MOD, "bad_messages", "messages must be a non-empty list")
    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            raise ModuleError(MOD, "bad_messages", f"message at index {idx} must be a dict")
        role = msg.get("role")
        content = msg.get("content")
        if role not in ("system", "user", "assistant") or not isinstance(content, str):
            raise ModuleError(MOD, "bad_messages", f"message at index {idx} has invalid role or content")


def make_llm(
    base_url: str,
    model: str,
    api_key: str | None,
    timeout: float = 60,
) -> LlmCall:
    """Build a chat-completions callable without performing any network request."""
    if not isinstance(base_url, str) or not base_url.strip():
        raise ModuleError(MOD, "bad_llm_url", "base_url must be a non-empty string")
    trimmed = base_url.strip()
    if any(ch.isspace() or ord(ch) < 0x20 for ch in trimmed):
        raise ModuleError(MOD, "bad_llm_url", "base_url must not contain whitespace or control characters")
    try:
        parsed = urllib.parse.urlsplit(trimmed)
        _ = parsed.port
    except ValueError as exc:
        raise ModuleError(MOD, "bad_llm_url", f"malformed base_url: {exc}") from exc

    scheme = parsed.scheme.lower()
    host = parsed.hostname
    if not host:
        raise ModuleError(MOD, "bad_llm_url", "base_url must include a host")
    if parsed.username is not None or parsed.password is not None:
        raise ModuleError(MOD, "bad_llm_url", "base_url must not contain userinfo")
    if parsed.query or parsed.fragment:
        raise ModuleError(MOD, "bad_llm_url", "base_url must not contain query or fragment")
    if scheme != "https":
        if scheme != "http" or not _is_loopback(host):
            raise ModuleError(
                MOD,
                "insecure_llm_url",
                "base_url must use https:// unless the host is loopback",
                {"scheme": scheme, "host": host},
            )

    if not isinstance(model, str) or not model.strip():
        raise ModuleError(MOD, "bad_config", "model must be a non-empty string")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ModuleError(MOD, "bad_config", "timeout must be a positive finite number")
    if api_key is not None:
        if not isinstance(api_key, str) or any(ch in api_key for ch in ("\r", "\n", "\x00")):
            raise ModuleError(MOD, "bad_config", "api_key is invalid")

    endpoint = trimmed.rstrip("/") + "/chat/completions"
    model_name = model.strip()
    timeout_s = float(timeout)

    def call(messages: list[dict[str, str]]) -> str:
        _validate_messages(messages)
        if not _LLM_OBSERVER_SUPPRESSED.get():
            notify_llm_call(url=trimmed, messages=[dict(m) for m in messages])
        payload = json.dumps(
            {"model": model_name, "messages": messages, "temperature": 0}
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")

        try:
            with _NO_REDIRECT_OPENER.open(req, timeout=timeout_s) as resp:
                status = getattr(resp, "status", 200)
                raw_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                exc.close()
            except Exception:
                pass
            raise ModuleError(
                MOD,
                "http_error",
                f"LLM endpoint returned HTTP {status}",
                {"status": status},
            ) from None
        except (TimeoutError, socket.timeout):
            raise ModuleError(MOD, "timeout", "LLM request timed out") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise ModuleError(MOD, "timeout", "LLM request timed out") from None
            reason = _redact(str(exc.reason), api_key)
            raise ModuleError(MOD, "request_failed", f"LLM request failed: {reason}") from None
        except (OSError, http.client.HTTPException) as exc:
            msg = _redact(str(exc), api_key)
            raise ModuleError(MOD, "request_failed", f"LLM request failed: {msg}") from None

        try:
            body_text = raw_bytes.decode("utf-8")
            data = json.loads(body_text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModuleError(
                MOD,
                "bad_response",
                f"LLM returned malformed JSON: {_redact(str(exc), api_key)}",
                {"status": status},
            ) from None

        if not isinstance(data, dict):
            raise ModuleError(MOD, "bad_response", "LLM response JSON must be an object", {"status": status})
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ModuleError(MOD, "bad_response", "LLM response missing choices[0]", {"status": status})
        message = choices[0].get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise ModuleError(
                MOD,
                "bad_response",
                "LLM response missing choices[0].message.content",
                {"status": status},
            )
        return message["content"]

    call.base_url = trimmed  # type: ignore[attr-defined]
    return call
