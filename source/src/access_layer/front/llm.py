"""OpenAI-compatible chat-completions HTTP client using Python standard library only.

Purpose:
    Provide `make_llm` returning a synchronous `LlmCall` callable that posts
    chat-completion requests to `{base_url}/chat/completions` (temperature 0 by default).
    Enforces HTTPS for remote endpoints (HTTP allowed only for loopback hosts)
    and keeps `api_key` strictly in the `Authorization: Bearer` request header.

Inputs / Outputs:
    - LlmCall = Callable[[list[dict[str, str]]], str]
    - make_llm(base_url, model, api_key, timeout=60, temperature=0.0, sampling=None) -> LlmCall
      `temperature=None` leaves temperature out of the request (OpenAI, xAI and Anthropic reject 0 on
      newer models; see `default_temperature`). `sampling` adds llama.cpp-style fields
      (`top_p`, `max_tokens`, `repeat_penalty`), each validated.

Failure codes (ModuleError with module="front.llm"):
    - bad_llm_url: base_url is malformed, contains whitespace/userinfo/query, or lacks a host.
    - insecure_llm_url: base_url is not https:// on a non-loopback host.
    - bad_config: model, api_key, or timeout is invalid.
    - bad_messages: messages argument is not a non-empty list of role/content dicts.
    - redirect_refused: endpoint responded with a 3xx HTTP redirect.
    - http_error: endpoint returned a non-2xx HTTP status (details includes `status`, no headers).
    - timeout: request timed out (`timeout` limits the whole reply, not each socket wait; FL-154).
    - request_failed: network/transport error.
    - bad_response: response body is not valid JSON or lacks choices[0].message.content.
"""
from __future__ import annotations

import contextvars
import errno
import http.client
import ipaddress
import json
import math
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from ..core import ModuleError
from ..net import transport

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


_NO_REDIRECT_OPENER = transport.build_opener(_NoRedirectHandler(), purpose="cloud model")

_READ_CHUNK = 65536


def _response_socket(resp: Any) -> socket.socket | None:
    """The socket under an http.client response, or None (test fakes, unusual wrappers)."""
    raw = getattr(getattr(resp, "fp", None), "raw", None)
    sock = getattr(raw, "_sock", None)
    return sock if isinstance(sock, socket.socket) else None


def _read_before(resp: Any, deadline: float) -> bytes:
    """Read the whole reply, raising TimeoutError once `deadline` (time.monotonic()) has passed.

    `urlopen(timeout=...)` limits each socket wait, not the request: a server that keeps sending a
    byte now and then (keep-alive padding while a model thinks) never trips it (FL-154). Reading in
    pieces and shrinking the socket timeout to the time left makes `timeout_seconds` a limit on the
    whole reply.
    """
    read1 = getattr(resp, "read1", None)
    if not callable(read1):
        return resp.read()  # test fakes answer at once
    sock = _response_socket(resp)
    parts: list[bytes] = []
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("LLM reply took longer than the timeout")
        if sock is not None:
            try:
                sock.settimeout(left)
            except OSError:
                sock = None
        chunk = read1(_READ_CHUNK)
        if not chunk:
            return b"".join(parts)
        parts.append(chunk)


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


_API_KEY_REASON_CODES = frozenset({
    "api_key_invalid",
    "api_key_expired",
    "api_key_service_blocked",
    "invalid_api_key",
    "authentication_error",
})

_API_KEY_ERROR_RE = re.compile(
    r"(?:api[\s_-]*key\s+(?:not\s+valid|invalid|expired|revoked|disabled|was\s+reported)"
    r"|(?:invalid|incorrect|bad|expired|revoked|missing)\s+(?:x-)?api[\s_-]*key"
    r"|pass\s+a\s+valid\s+api[\s_-]*key"
    r"|api_key_invalid|api_key_expired)",
    re.IGNORECASE,
)


def _iter_error_fields(obj: Any, *, depth: int = 0) -> Iterator[tuple[str, str]]:
    if depth > 6:
        return
    if isinstance(obj, dict):
        for key, val in obj.items():
            if isinstance(val, str):
                yield (str(key).lower(), val)
            elif isinstance(val, (dict, list)):
                yield from _iter_error_fields(val, depth=depth + 1)
    elif isinstance(obj, list):
        for item in obj[:16]:
            yield from _iter_error_fields(item, depth=depth + 1)


def _is_api_key_error(status: int, raw_body: bytes) -> bool:
    """Return True when an HTTP 400/401/403 response indicates a rejected API key."""
    if status == 401:
        return True
    if status not in (400, 403) or not raw_body:
        return False
    text = raw_body[:16_384].decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if parsed is not None:
        for key, val in _iter_error_fields(parsed):
            if key in ("reason", "code", "type", "status") and val.strip().lower() in _API_KEY_REASON_CODES:
                return True
            if key in ("message", "error", "detail", "reason", "code", "type") and _API_KEY_ERROR_RE.search(val):
                return True
    return bool(_API_KEY_ERROR_RE.search(text))


_PROVIDER_MESSAGE_MAX = 300
_KEY_LIKE_RE = re.compile(r"\b(?:sk|pk|key)-[A-Za-z0-9_\-]{8,}")


def provider_error_message(raw_body: bytes, api_key: str | None) -> str | None:
    """The provider's own error text from a JSON error body, short and with any key removed.

    OpenRouter explains a 402 here ("... You requested up to N tokens, but can only afford M"),
    which the caller needs to tell a too-large reply limit from a key with no credit left.
    """
    if not raw_body:
        return None
    try:
        parsed = json.loads(raw_body[:16_384].decode("utf-8", errors="replace"))
    except ValueError:
        return None
    for key, val in _iter_error_fields(parsed):
        if key == "message" and val.strip():
            text = " ".join(_redact(val, api_key).split())
            text = _KEY_LIKE_RE.sub("[REDACTED]", text)
            return text[:_PROVIDER_MESSAGE_MAX] or None
    return None


_CONN_REFUSED_RE = re.compile(r"winerror\s+10061|econnrefused|connection refused", re.IGNORECASE)


def _is_connection_refused(err: Any) -> bool:
    """Return True when an exception or URLError reason indicates connection refused."""
    if isinstance(err, ConnectionRefusedError):
        return True
    err_no = getattr(err, "errno", None)
    if err_no in (errno.ECONNREFUSED, 10061):
        return True
    if getattr(err, "winerror", None) == 10061:
        return True
    if _CONN_REFUSED_RE.search(str(err)):
        return True
    reason = getattr(err, "reason", None)
    if reason is not None and reason is not err:
        return _is_connection_refused(reason)
    return False


def _local_server_hint(url: str) -> str:
    return (
        f"The local model server isn't running at {url}. "
        "Start llama-server (see README, step 1), or switch the planner to a cloud model in Settings."
    )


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


# Hosts whose newer models reject temperature 0 (or any value but the default).
_NO_TEMPERATURE_HOSTS = frozenset({"api.openai.com", "api.anthropic.com", "api.x.ai"})
# The same providers when reached through OpenRouter (OA chat), by model-id prefix.
_NO_TEMPERATURE_PREFIXES = ("openai/", "anthropic/", "x-ai/")

# Optional sampling fields: name -> (min, max, integer?).
SAMPLING_LIMITS: dict[str, tuple[float, float, bool]] = {
    "top_p": (0.0, 1.0, False),
    "max_tokens": (1, 131072, True),
    "repeat_penalty": (0.0, 2.0, False),
}
TEMPERATURE_LIMITS = (0.0, 2.0)
# Reply limit sent to a model server on this computer when the settings set no max_tokens. Without
# it llama.cpp writes until its context is full: a model stuck in a loop (seen with Gemma 4 thinking
# at temperature 0) then blocks the request until the timeout. Plans and reader answers are a few
# hundred tokens, so this leaves ample room. A max_tokens in the settings always wins.
LOCAL_DEFAULT_MAX_TOKENS = 4096


def default_temperature(base_url: str, model: str) -> float | None:
    """0 for determinism, or None (omit it) for providers whose newer models reject 0."""
    try:
        host = (urllib.parse.urlsplit(base_url.strip()).hostname or "").lower()
    except ValueError:
        host = ""
    if host in _NO_TEMPERATURE_HOSTS:
        return None
    if isinstance(model, str) and model.strip().lower().startswith(_NO_TEMPERATURE_PREFIXES):
        return None
    return 0.0


def check_temperature(value: Any) -> float:
    lo, hi = TEMPERATURE_LIMITS
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lo <= value <= hi:
        raise ModuleError(MOD, "bad_config", f"temperature must be a number from {lo:g} to {hi:g}")
    return float(value)


def check_sampling(sampling: dict[str, Any] | None) -> dict[str, float | int]:
    """Validate optional sampling fields; unknown names are refused."""
    if sampling is None:
        return {}
    if not isinstance(sampling, dict):
        raise ModuleError(MOD, "bad_config", "sampling must be an object")
    out: dict[str, float | int] = {}
    for name, value in sampling.items():
        if value is None:
            continue
        if name not in SAMPLING_LIMITS:
            raise ModuleError(MOD, "bad_config", f"unknown sampling field {name!r}")
        lo, hi, integer = SAMPLING_LIMITS[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ModuleError(MOD, "bad_config", f"{name} must be a number")
        if integer and (not float(value).is_integer()):
            raise ModuleError(MOD, "bad_config", f"{name} must be a whole number")
        if not lo <= value <= hi:
            raise ModuleError(MOD, "bad_config", f"{name} must be from {lo:g} to {hi:g}")
        out[name] = int(value) if integer else float(value)
    return out


REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def check_reasoning_effort(value: Any) -> str | None:
    """None, or one of REASONING_EFFORTS (the values the OpenAI chat format defines)."""
    if value is None:
        return None
    if not isinstance(value, str) or value not in REASONING_EFFORTS:
        raise ModuleError(MOD, "bad_reasoning_effort", f"reasoning_effort must be one of {list(REASONING_EFFORTS)}")
    return value


def make_llm(
    base_url: str,
    model: str,
    api_key: str | None,
    timeout: float = 60,
    temperature: float | None = 0.0,
    sampling: dict[str, Any] | None = None,
    reasoning_effort: str | None = None,
) -> LlmCall:
    """Build a chat-completions callable without performing any network request.

    reasoning_effort, when set, is sent as the OpenAI-format ``reasoning_effort`` field (OpenAI,
    Gemini and xAI read it; see app/model_directory.effort_levels for the values per model).
    """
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
    temp = None if temperature is None else check_temperature(temperature)
    extra = check_sampling(sampling)
    effort = check_reasoning_effort(reasoning_effort)
    is_local = _is_loopback(host)
    reply_limit = extra.get("max_tokens")
    default_limit: dict[str, int] = {}
    if is_local and reply_limit is None:
        default_limit = {"max_tokens": LOCAL_DEFAULT_MAX_TOKENS}
        reply_limit = LOCAL_DEFAULT_MAX_TOKENS

    def call(messages: list[dict[str, str]]) -> str:
        _validate_messages(messages)
        if not _LLM_OBSERVER_SUPPRESSED.get():
            notify_llm_call(url=trimmed, messages=[dict(m) for m in messages])
        body: dict[str, Any] = {"model": model_name, "messages": messages}
        if temp is not None:
            body["temperature"] = temp
        body.update(default_limit)
        body.update(extra)
        if effort is not None:
            body["reasoning_effort"] = effort
        payload = json.dumps(body).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")

        deadline = time.monotonic() + timeout_s
        try:
            with _NO_REDIRECT_OPENER.open(req, timeout=timeout_s) as resp:
                status = getattr(resp, "status", 200)
                raw_bytes = _read_before(resp, deadline)
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                raw_err = exc.read(16_384) or b""
            except Exception:
                raw_err = b""
            try:
                exc.close()
            except Exception:
                pass
            if _is_api_key_error(status, raw_err):
                raise ModuleError(
                    MOD,
                    "http_error",
                    f"The AI provider rejected the API key (HTTP {status}). Check or replace your key in Settings -> AI Model Engine.",
                    {"status": status, "key_rejected": True},
                ) from None
            if _is_loopback(host):
                # The model server on this computer (llama.cpp): say so, so the page and the planner can
                # give local advice (a 400 there usually means the request is longer than its context).
                raise ModuleError(
                    MOD,
                    "http_error",
                    f"Local model server returned HTTP {status}",
                    {"status": status, "local": True},
                ) from None
            remote_details: dict[str, Any] = {"status": status}
            provider_msg = provider_error_message(raw_err, api_key)
            if provider_msg:
                remote_details["provider_message"] = provider_msg
            raise ModuleError(
                MOD,
                "http_error",
                f"LLM endpoint returned HTTP {status}",
                remote_details,
            ) from None
        except (TimeoutError, socket.timeout):
            # "local": the model runs on this computer, so the page can offer the cloud model instead.
            raise ModuleError(MOD, "timeout", "LLM request timed out", {"local": _is_loopback(host)}) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise ModuleError(MOD, "timeout", "LLM request timed out", {"local": _is_loopback(host)}) from None
            if _is_loopback(host) and _is_connection_refused(exc.reason):
                raise ModuleError(
                    MOD,
                    "request_failed",
                    _local_server_hint(trimmed),
                    {"local": True, "url": trimmed, "connection_refused": True},
                ) from None
            reason = _redact(str(exc.reason), api_key)
            raise ModuleError(MOD, "request_failed", f"LLM request failed: {reason}") from None
        except (OSError, http.client.HTTPException) as exc:
            if _is_loopback(host) and _is_connection_refused(exc):
                raise ModuleError(
                    MOD,
                    "request_failed",
                    _local_server_hint(trimmed),
                    {"local": True, "url": trimmed, "connection_refused": True},
                ) from None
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
        if is_local and choices[0].get("finish_reason") == "length":
            # The reply was cut at its limit: the model on this computer kept writing without
            # finishing (usually stuck repeating). Say so instead of passing on a half-written plan.
            raise ModuleError(
                MOD,
                "output_limit",
                f"The model on this computer stopped at its {reply_limit}-token reply limit without finishing",
                {"local": True, "max_tokens": reply_limit},
            )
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
    call.temperature = temp  # type: ignore[attr-defined]
    call.sampling = dict(extra)  # type: ignore[attr-defined]
    return call
