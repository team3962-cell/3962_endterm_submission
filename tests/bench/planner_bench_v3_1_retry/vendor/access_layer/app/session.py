"""Interactive app session loop, settings loader, and bridge-backed callbacks.

Purpose:
    Load and validate app_settings.json (reusing access_layer.runner's RPC,
    address-book, and policy loaders), enforce API-key environment variable
    rules without leaking secrets, and run an infinite prompt-by-prompt loop
    bridging user prompts, planner turns, DAG checks, and wallet approvals
    entirely on the browser page.

Inputs / Outputs:
    - load_settings(path) -> AppSettings
    - AppSession(bridge=..., tagger=..., planner=..., llm=..., rpc=...,
      address_book=..., policy=...) -> run_once() / run_forever()

Failure codes (ModuleError with module="app"):
    - bad_settings: missing, unreadable, malformed, or schema-invalid settings JSON.
    - key_in_settings_file: an API key or secret field was placed inside settings JSON.
    - missing_api_key: non-loopback LLM base_url without a populated API key env var.
    - bad_attachment_encoding: text attachment failed strict UTF-8 decoding.
    - pdf_rejected: application/pdf attachment was rejected by the visibility filter (encrypted, too large, or unreadable PDF).
    - pdf_too_many_pages: application/pdf attachment exceeded the 30-page limit.
    - pdf_unreadable: application/pdf attachment raised an unexpected error while extracting visible text.
    - pdf_no_visible_text: application/pdf attachment had no visible text after filtering.
    - unsupported_attachment_type: attachment MIME type is not supported by default_doc_text.
    - rpc_chain_mismatch: wallet chain_id does not match selected RPC eth_chainId.
    - rpc_unreachable: selected RPC did not answer eth_chainId.
    - bad_prompt: prompt failed validation (e.g. invalid reader, rpc, model, or cloud_model field).
    - cloud_reader_unavailable: prompt requested cloud reader without cloud_llm configured.
    - clarification_timeout: user did not answer a clarification question in time.
    - bad_clarification: clarification answer was empty, over 500 characters, or contained paste marks/wrapper tags.
    - still_unclear: request remained ambiguous after two clarification questions.
    - search_name_declined: user declined or did not answer a websearch contact-name consent prompt.
    - stopped: user abandoned the active run via stop message.
    - wallet_changed: wallet account or chain_id changed during an active run.
    - run_cancelled: run cancelled without a detailed error record.
    - internal_error: unexpected non-ModuleError exception during a run.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import inspect
import json
import logging
import math
import os
from pathlib import Path
import re
from typing import Any, Callable, Optional, Sequence
import unicodedata
from urllib.parse import urlsplit
import uuid

from .. import screening
from ..core import HttpRpcClient, ModuleError, PolicyConfig, RpcClient, SignRequest, ToolContext, default_token_list
from ..core.abi import check_address
from ..core.tokens import chain_name, format_amount
from ..dag import Node, RunReport, check_dag, parse_call, run_dag
from ..front import (
    Attachment,
    build_clarification_question,
    make_extractor,
    make_llm,
    observe_llm_calls,
    strip_request_chars,
    suppress_llm_observer,
)
from ..policy import AutoApprover, check_plan_against_request
from ..runner import (
    check_rpc_chain_id,
    load_address_book_file,
    load_policy_file,
    validate_local_rpc_url,
)
from ..tools import PERMIT_DEADLINE_SECONDS
from ..tools.base import UNISWAP_V2_ROUTER, default_spenders_for_chain
from ..visibility import PdfRejected, PdfTooManyPages, pdf_visible_text
from ..webfetch import SEARCH_PROVIDERS, make_fetcher
from .egress import EgressRecorder
from .helios import HeliosManager, HeliosSettings

MOD = "app"
log = logging.getLogger("access_layer.app")

_UNSET: Any = object()
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_REQUIRED_SETTINGS_KEYS = frozenset({"address_book", "policy"})
_OPTIONAL_SETTINGS_KEYS = frozenset(
    {
        "rpc",
        "rpc_options",
        "rpc_default",
        "llm",
        "cloud_llm",
        "model_options",
        "model_default",
        "exchange_options",
        "exchange_default",
        "cloud_threshold",
        "cloud_planner_ask",
        "allow_remote_extractor",
        "injection_classifier",
        "helios",
        "ask_before_every_signing",
    }
)
_SETTINGS_KEYS = _REQUIRED_SETTINGS_KEYS | _OPTIONAL_SETTINGS_KEYS
_LLM_KEYS = frozenset({"base_url", "model", "api_key_env", "timeout_seconds"})
_RPC_OPTION_KEYS = frozenset({"id", "label", "url", "chain_id", "kind", "api_key_env", "_note"})
_EXCHANGE_OPTION_KEYS = frozenset({"id", "label", "router", "chain_id", "verified", "_note"})
_HELIOS_KEYS = frozenset({"binary", "consensus_rpc", "checkpoint", "port", "sync_timeout_seconds", "_note"})
_MODEL_OPTION_KEYS = frozenset({"id", "label", "kind", "base_url", "model", "api_key_env", "timeout_seconds"})
_TEXT_DOC_MIMES = frozenset({"text/plain", "text/markdown", "text/csv"})
_EXTRACTOR_TOOLS = frozenset({"websearch", "doc_search"})
MAX_CLARIFICATION_ROUNDS = 2
MAX_CLARIFICATION_ANSWER_CHARS = 500
_FORBIDDEN_CLARIFICATION_TOKENS: tuple[str, ...] = (
    "<paste>",
    "</paste>",
    "<user>",
    "</user>",
    "<registry>",
    "</registry>",
    "<choice>",
    "</choice>",
    "[clarification",
    "[attached:",
    "the assistant asked:",
    "the user answered:",
)
_CLARIFICATION_PASTE_MARK_RE = re.compile(r"<\s*/?\s*paste\b", re.IGNORECASE)
_FORBIDDEN_KEY_NAMES = frozenset(
    {
        "api_key",
        "apikey",
        "key",
        "secret",
        "secret_key",
        "openai_api_key",
        "llm_api_key",
        "token",
        "access_token",
        "auth_token",
        "password",
    }
)
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SIGN_TOOLS = frozenset({"send", "swap", "swap_and_send", "approve", "permit"})
ALLOWED_PROTECTIONS_OFF = frozenset({"static_checks", "policy_verify", "plan_request_check"})


def _err(code: str, message: str, **details: Any) -> ModuleError:
    return ModuleError(MOD, code, message, details)


def _validate_policy_deadline(policy: PolicyConfig) -> None:
    if policy.max_permit_deadline_seconds < PERMIT_DEADLINE_SECONDS:
        raise _err(
            "bad_settings",
            (
                f"policy.max_permit_deadline_seconds ({policy.max_permit_deadline_seconds}) "
                f"must be >= PERMIT_DEADLINE_SECONDS ({PERMIT_DEADLINE_SECONDS})"
            ),
            max_permit_deadline_seconds=policy.max_permit_deadline_seconds,
            permit_deadline_seconds=PERMIT_DEADLINE_SECONDS,
        )


def _scrub(text: str, secrets: tuple[str, ...]) -> str:
    out = text
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _is_loopback_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return host in _LOOPBACK_HOSTS


def _scan_for_secret_keys(obj: Any) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.strip().lower() in _FORBIDDEN_KEY_NAMES:
                raise _err(
                    "key_in_settings_file",
                    f"forbidden secret key {k!r} found in settings file; use api_key_env instead",
                    field=k,
                )
            _scan_for_secret_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            _scan_for_secret_keys(item)


def _resolve_rel_path(settings_dir: Path, raw: str) -> Path:
    p = Path(raw)
    if p.is_absolute():
        return p
    rel_to_settings = settings_dir / p
    if rel_to_settings.exists():
        return rel_to_settings
    if p.exists():
        return p
    return rel_to_settings


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format_amount(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


_STRIP_DOC_CHARS: dict[int, None] = {
    cp: None
    for cp in (
        *(c for c in range(0x0000, 0x0020) if c not in (0x0009, 0x000A, 0x000D)),
        0x007F,
        *range(0x0080, 0x00A0),
        0x00AD,
        *range(0x200B, 0x200E),
        *range(0x202A, 0x202F),
        0x2060,
        *range(0x2066, 0x206A),
        0xFEFF,
    )
}


def _strip_doc_chars(text: str) -> str:
    if not text:
        return text
    stripped = text.translate(_STRIP_DOC_CHARS)
    return "".join(
        ch for ch in stripped
        if ch in ("\t", "\n", "\r") or unicodedata.category(ch) not in ("Cf", "Cc")
    )


class _PdfVisibleText(str):
    """String carrying PDF finding counts and flags without altering (bytes, mime) -> str."""

    hidden_count: int
    unresolved_count: int
    flags: tuple[str, ...]

    def __new__(
        cls,
        text: str,
        *,
        hidden_count: int = 0,
        unresolved_count: int = 0,
        flags: tuple[str, ...] = (),
    ) -> _PdfVisibleText:
        obj = super().__new__(cls, text)
        obj.hidden_count = hidden_count
        obj.unresolved_count = unresolved_count
        obj.flags = flags
        return obj


def default_doc_text(data: bytes, mime: str) -> str:
    """Default app-side document text decoder for plain-text and PDF attachments."""
    if not isinstance(data, (bytes, bytearray)):
        raise _err("bad_attachment_encoding", "attachment payload must be bytes")
    base_mime = mime.split(";", 1)[0].strip().lower()
    if base_mime in _TEXT_DOC_MIMES:
        try:
            decoded = bytes(data).decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise _err("bad_attachment_encoding", "attachment text is not valid UTF-8") from exc
        return _strip_doc_chars(decoded)
    if base_mime == "application/pdf":
        try:
            pdf_res = pdf_visible_text(bytes(data))
        except PdfTooManyPages as exc:
            raise _err(
                "pdf_too_many_pages",
                f"PDF document exceeds the {exc.max_pages}-page limit",
                pages=exc.pages,
                max_pages=exc.max_pages,
            ) from exc
        except PdfRejected as exc:
            reason = str(exc) or "rejected"
            raise _err("pdf_rejected", "PDF document was rejected", reason=reason) from exc
        except Exception as exc:  # noqa: BLE001
            raise _err(
                "pdf_unreadable",
                "PDF document could not be read",
                exception=type(exc).__name__,
            ) from exc
        if pdf_res.hidden_count or pdf_res.unresolved_count or pdf_res.flags:
            log.warning(
                "PDF visibility findings: hidden=%d unresolved=%d flags=%s",
                pdf_res.hidden_count,
                pdf_res.unresolved_count,
                ",".join(pdf_res.flags) if pdf_res.flags else "none",
            )
        cleaned = _strip_doc_chars(pdf_res.text)
        if not cleaned.strip():
            raise _err("pdf_no_visible_text", "PDF document contains no visible text")
        return _PdfVisibleText(
            cleaned,
            hidden_count=pdf_res.hidden_count,
            unresolved_count=pdf_res.unresolved_count,
            flags=pdf_res.flags,
        )
    raise _err("unsupported_attachment_type", f"unsupported attachment type: {base_mime or 'unknown'}")


@dataclass(frozen=True)
class RpcOption:
    """Validated RPC node option."""

    id: str
    label: str
    url: str
    chain_id: Optional[int] = None
    kind: str = "local"
    api_key_env: Optional[str] = None
    api_key: Optional[str] = field(default=None, repr=False)

    def effective_url(self) -> str:
        """Return the RPC URL with any configured API key appended."""
        if not self.api_key:
            return self.url
        if "{api_key}" in self.url:
            return self.url.replace("{api_key}", self.api_key)
        if self.url.endswith("="):
            return f"{self.url}{self.api_key}"
        return f"{self.url.rstrip('/')}/{self.api_key}"


@dataclass(frozen=True)
class ExchangeOption:
    """Validated exchange router option."""

    id: str
    label: str
    router: str
    chain_id: Optional[int] = None
    verified: bool = True


@dataclass(frozen=True)
class ModelOption:
    """Validated model option (excluding the secret key from repr)."""

    id: str
    label: str
    kind: str
    base_url: str
    model: str
    api_key_env: Optional[str] = None
    timeout_seconds: float = 180
    api_key: Optional[str] = field(default=None, repr=False)

    def to_llm_settings(self) -> LlmSettings:
        return LlmSettings(
            base_url=self.base_url,
            model=self.model,
            api_key_env=self.api_key_env,
            timeout_seconds=self.timeout_seconds,
        )


@dataclass(frozen=True)
class LlmSettings:
    """Validated LLM endpoint settings (excluding the secret key itself)."""

    base_url: str
    model: str
    api_key_env: Optional[str] = None
    timeout_seconds: float = 180


def _validate_address_book_no_duplicates(address_book: dict[str, str]) -> None:
    if not isinstance(address_book, dict):
        raise _err("bad_settings", "address_book must be a dict")
    seen: set[str] = set()
    for raw_name in address_book:
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise _err("bad_settings", f"address_book key must be a non-empty string, got {raw_name!r}")
        label = raw_name.strip()
        low = label.lower()
        if low in seen:
            raise _err(
                "bad_settings",
                f"duplicate case-insensitive address_book contact {label!r}",
                name=label,
            )
        seen.add(low)


@dataclass(frozen=True)
class AppSettings:
    """Validated application settings loaded from app_settings.json."""

    rpc: str
    address_book: dict[str, str]
    policy: PolicyConfig
    llm: LlmSettings
    api_key: Optional[str] = field(default=None, repr=False)
    cloud_llm: Optional[LlmSettings] = None
    cloud_api_key: Optional[str] = field(default=None, repr=False)
    cloud_threshold: int = 10
    cloud_planner_ask: bool = True
    allow_remote_extractor: bool = False
    injection_classifier: Optional[str] = None
    rpc_options: tuple[RpcOption, ...] = ()
    rpc_default: str = "default"
    model_options: tuple[ModelOption, ...] = ()
    model_default: str = "local"
    cloud_model_default: Optional[str] = None
    exchange_options: tuple[ExchangeOption, ...] = ()
    exchange_default: str = "uniswap_v2"
    helios: Optional[HeliosSettings] = None
    ask_before_every_signing: bool = False
    all_secrets: tuple[str, ...] = field(default=(), repr=False)

    def __repr__(self) -> str:
        key_state = "<set>" if self.api_key else "<unset>"
        cloud_key_state = "<set>" if self.cloud_api_key else "<unset>"
        safe_rpc = _scrub(self.rpc, self.all_secrets)
        return (
            f"AppSettings(rpc={safe_rpc!r}, address_book_count={len(self.address_book)}, "
            f"llm={self.llm!r}, api_key={key_state}, cloud_llm={self.cloud_llm!r}, "
            f"cloud_api_key={cloud_key_state}, cloud_threshold={self.cloud_threshold}, "
            f"cloud_planner_ask={self.cloud_planner_ask}, "
            f"allow_remote_extractor={self.allow_remote_extractor}, "
            f"injection_classifier={self.injection_classifier!r}, "
            f"rpc_default={self.rpc_default!r}, model_default={self.model_default!r})"
        )


def _parse_llm_entry(llm_raw: Any, field_name: str) -> tuple[LlmSettings, Optional[str]]:
    if not isinstance(llm_raw, dict):
        raise _err("bad_settings", f"{field_name} settings must be a JSON object")
    llm_extra = set(llm_raw) - _LLM_KEYS
    if llm_extra:
        raise _err("bad_settings", f"unknown {field_name} fields: {sorted(llm_extra)}", unknown_fields=sorted(llm_extra))

    base_url = llm_raw.get("base_url")
    model = llm_raw.get("model")
    if not isinstance(base_url, str) or not base_url.strip():
        raise _err("bad_settings", f"{field_name}.base_url must be a non-empty string")
    if not isinstance(model, str) or not model.strip():
        raise _err("bad_settings", f"{field_name}.model must be a non-empty string")

    raw_env = llm_raw.get("api_key_env")
    env_name: Optional[str] = None
    if raw_env is not None:
        if not isinstance(raw_env, str):
            raise _err("bad_settings", f"{field_name}.api_key_env must be a string")
        stripped_env = raw_env.strip()
        if stripped_env:
            if not _ENV_NAME_RE.fullmatch(stripped_env):
                raise _err(
                    "key_in_settings_file",
                    f"{field_name}.api_key_env must be an environment variable name, not a secret key",
                )
            env_name = stripped_env

    api_key: Optional[str] = None
    if env_name is not None:
        val = os.environ.get(env_name, "").strip()
        api_key = val or None

    if not _is_loopback_url(base_url) and api_key is None:
        raise _err(
            "missing_api_key",
            f"API key environment variable {env_name or '<unset>'!r} is not set for non-loopback {field_name} URL",
            api_key_env=env_name or "",
        )

    default_timeout = 180 if field_name == "llm" else 60
    timeout_seconds: float = default_timeout
    if "timeout_seconds" in llm_raw:
        raw_timeout = llm_raw.get("timeout_seconds")
        if (
            isinstance(raw_timeout, bool)
            or not isinstance(raw_timeout, (int, float))
            or not math.isfinite(raw_timeout)
            or raw_timeout < 5
            or raw_timeout > 900
        ):
            raise _err(
                "bad_settings",
                f"{field_name}.timeout_seconds must be a number from 5 to 900",
            )
        timeout_seconds = raw_timeout

    return (
        LlmSettings(
            base_url=base_url.strip(),
            model=model.strip(),
            api_key_env=env_name,
            timeout_seconds=timeout_seconds,
        ),
        api_key,
    )


def _validate_https_url(url: Any, field_name: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise _err("bad_settings", f"{field_name} must be a non-empty https:// URL")
    cleaned = url.strip()
    try:
        parsed = urlsplit(cleaned)
    except ValueError as exc:
        raise _err("bad_settings", f"{field_name} is not a valid URL") from exc
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise _err("bad_settings", f"{field_name} must use https://", url=cleaned)
    return cleaned


def _parse_rpc_options(raw_list: Any, raw_default: Any, has_default: bool) -> tuple[tuple[RpcOption, ...], str]:
    if not isinstance(raw_list, list) or not raw_list:
        raise _err("bad_settings", "rpc_options must be a non-empty list")
    options: list[RpcOption] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            raise _err("bad_settings", f"rpc_options[{idx}] must be a JSON object")
        extra = set(item) - _RPC_OPTION_KEYS
        if extra:
            raise _err("bad_settings", f"unknown rpc_options[{idx}] fields: {sorted(extra)}", unknown_fields=sorted(extra))
        oid = item.get("id")
        label = item.get("label")
        url = item.get("url")
        if not isinstance(oid, str) or not oid.strip():
            raise _err("bad_settings", f"rpc_options[{idx}].id must be a non-empty string")
        if not isinstance(label, str) or not label.strip():
            raise _err("bad_settings", f"rpc_options[{idx}].label must be a non-empty string")
        oid_clean = oid.strip()
        if oid_clean in seen_ids:
            raise _err("bad_settings", f"duplicate rpc_options id {oid_clean!r}", id=oid_clean)
        seen_ids.add(oid_clean)

        raw_kind = item.get("kind", "local")
        if not isinstance(raw_kind, str) or raw_kind not in ("local", "remote"):
            raise _err("bad_settings", f"rpc_options[{idx}].kind must be 'local' or 'remote'")

        raw_chain_id = item.get("chain_id")
        chain_id: Optional[int] = None
        if raw_chain_id is not None:
            if isinstance(raw_chain_id, bool) or not isinstance(raw_chain_id, int) or raw_chain_id <= 0:
                raise _err("bad_settings", f"rpc_options[{idx}].chain_id must be a positive integer")
            chain_id = raw_chain_id
        elif raw_kind == "remote":
            raise _err("bad_settings", f"rpc_options[{idx}].chain_id is required for remote entries")

        raw_env = item.get("api_key_env")
        env_name: Optional[str] = None
        api_key: Optional[str] = None
        if raw_env is not None:
            if raw_kind == "local":
                raise _err("bad_settings", f"rpc_options[{idx}].api_key_env is only valid for remote entries")
            if not isinstance(raw_env, str):
                raise _err("bad_settings", f"rpc_options[{idx}].api_key_env must be a string")
            stripped_env = raw_env.strip()
            if stripped_env:
                if not _ENV_NAME_RE.fullmatch(stripped_env):
                    raise _err(
                        "key_in_settings_file",
                        f"rpc_options[{idx}].api_key_env must be an environment variable name, not a secret key",
                    )
                env_name = stripped_env
                val = os.environ.get(env_name, "").strip()
                if not val:
                    raise _err(
                        "missing_api_key",
                        f"API key environment variable {env_name!r} is not set for rpc_options[{idx}]",
                        api_key_env=env_name,
                    )
                api_key = val

        if raw_kind == "local":
            checked_url = validate_local_rpc_url(url)
        else:
            checked_url = _validate_https_url(url, f"rpc_options[{idx}].url")

        options.append(
            RpcOption(
                id=oid_clean,
                label=label.strip(),
                url=checked_url,
                chain_id=chain_id,
                kind=raw_kind,
                api_key_env=env_name,
                api_key=api_key,
            )
        )

    if has_default:
        if not isinstance(raw_default, str) or not raw_default.strip():
            raise _err("bad_settings", "rpc_default must be a non-empty string")
        default_id = raw_default.strip()
        if default_id not in seen_ids:
            raise _err("bad_settings", f"rpc_default {default_id!r} does not match any id in rpc_options", rpc_default=default_id)
    else:
        default_id = options[0].id
    return tuple(options), default_id


def _exchange_matches_chain(opt_chain_id: Optional[int], run_chain_id: int) -> bool:
    if opt_chain_id is None or opt_chain_id == run_chain_id:
        return True
    # Chain 31337 (Anvil) is a mainnet fork, so mainnet (1) deployments apply.
    return opt_chain_id == 1 and run_chain_id == 31337


def _parse_exchange_options(
    raw_list: Any,
    raw_default: Any,
    has_default: bool,
) -> tuple[tuple[ExchangeOption, ...], str]:
    if not isinstance(raw_list, list) or len(raw_list) == 0:
        raise _err("bad_settings", "exchange_options must be a non-empty list")
    options: list[ExchangeOption] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            raise _err("bad_settings", f"exchange_options[{idx}] must be a JSON object")
        extra = set(item) - _EXCHANGE_OPTION_KEYS
        if extra:
            raise _err(
                "bad_settings",
                f"unknown exchange_options[{idx}] fields: {sorted(extra)}",
                unknown_fields=sorted(extra),
            )
        oid = item.get("id")
        label = item.get("label")
        router = item.get("router")
        chain_id = item.get("chain_id")
        if not isinstance(oid, str) or not oid.strip():
            raise _err("bad_settings", f"exchange_options[{idx}].id must be a non-empty string")
        if not isinstance(label, str) or not label.strip():
            raise _err("bad_settings", f"exchange_options[{idx}].label must be a non-empty string")
        oid_clean = oid.strip()
        if oid_clean in seen_ids:
            raise _err("bad_settings", f"duplicate exchange_options id {oid_clean!r}", id=oid_clean)
        seen_ids.add(oid_clean)
        try:
            checked_router = check_address(router, f"exchange_options[{idx}].router")
        except ModuleError as exc:
            raise _err("bad_settings", exc.message) from exc
        if isinstance(chain_id, bool) or not isinstance(chain_id, int) or chain_id <= 0:
            raise _err("bad_settings", f"exchange_options[{idx}].chain_id must be a positive integer")
        verified = item.get("verified", True)
        if not isinstance(verified, bool):
            raise _err("bad_settings", f"exchange_options[{idx}].verified must be a boolean")
        options.append(
            ExchangeOption(
                id=oid_clean,
                label=label.strip(),
                router=checked_router,
                chain_id=chain_id,
                verified=verified,
            )
        )

    if has_default:
        if not isinstance(raw_default, str) or not raw_default.strip():
            raise _err("bad_settings", "exchange_default must be a non-empty string")
        default_id = raw_default.strip()
        if default_id not in seen_ids:
            raise _err(
                "bad_settings",
                f"exchange_default {default_id!r} does not match any id in exchange_options",
                exchange_default=default_id,
            )
    else:
        default_id = options[0].id
    return tuple(options), default_id


def _parse_helios_settings(raw: Any) -> HeliosSettings:
    if not isinstance(raw, dict):
        raise _err("bad_settings", "helios settings must be a JSON object")
    extra = set(raw) - _HELIOS_KEYS
    if extra:
        raise _err("bad_settings", f"unknown helios fields: {sorted(extra)}", unknown_fields=sorted(extra))

    binary = raw.get("binary", "helios")
    if not isinstance(binary, str) or not binary.strip():
        raise _err("bad_settings", "helios.binary must be a non-empty string")

    raw_consensus = raw.get("consensus_rpc", {})
    if not isinstance(raw_consensus, dict):
        raise _err("bad_settings", "helios.consensus_rpc must be a JSON object mapping chain_id to https:// URL")
    consensus_rpc: dict[int, str] = {}
    for k, v in raw_consensus.items():
        try:
            cid = int(str(k).strip())
        except ValueError as exc:
            raise _err("bad_settings", f"helios.consensus_rpc key {k!r} must be a chain_id integer") from exc
        if cid <= 0:
            raise _err("bad_settings", f"helios.consensus_rpc key {k!r} must be a positive integer")
        consensus_rpc[cid] = _validate_https_url(v, f"helios.consensus_rpc[{k!r}]")

    raw_checkpoint = raw.get("checkpoint", {})
    if not isinstance(raw_checkpoint, dict):
        raise _err("bad_settings", "helios.checkpoint must be a JSON object")
    checkpoint: dict[int, Optional[str]] = {}
    for k, v in raw_checkpoint.items():
        try:
            cid = int(str(k).strip())
        except ValueError as exc:
            raise _err("bad_settings", f"helios.checkpoint key {k!r} must be a chain_id integer") from exc
        if cid <= 0:
            raise _err("bad_settings", f"helios.checkpoint key {k!r} must be a positive integer")
        if v is not None:
            if not isinstance(v, str) or not v.strip():
                raise _err("bad_settings", f"helios.checkpoint[{k!r}] must be null or a non-empty string")
            checkpoint[cid] = v.strip()
        else:
            checkpoint[cid] = None

    port = raw.get("port", 8547)
    if isinstance(port, bool) or not isinstance(port, int) or port < 1 or port > 65535:
        raise _err("bad_settings", "helios.port must be an integer between 1 and 65535")

    sync_timeout = raw.get("sync_timeout_seconds", 120)
    if (
        isinstance(sync_timeout, bool)
        or not isinstance(sync_timeout, (int, float))
        or not math.isfinite(sync_timeout)
        or sync_timeout <= 0
        or sync_timeout > 900
    ):
        raise _err("bad_settings", "helios.sync_timeout_seconds must be a number in (0, 900]")

    return HeliosSettings(
        binary=binary.strip(),
        consensus_rpc=consensus_rpc,
        checkpoint=checkpoint,
        port=port,
        sync_timeout_seconds=float(sync_timeout),
    )


def _parse_model_options(
    raw_list: Any,
    raw_default: Any,
    has_default: bool,
) -> tuple[tuple[ModelOption, ...], str, Optional[str]]:
    if not isinstance(raw_list, list) or not raw_list:
        raise _err("bad_settings", "model_options must be a non-empty list")
    options: list[ModelOption] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            raise _err("bad_settings", f"model_options[{idx}] must be a JSON object")
        extra = set(item) - _MODEL_OPTION_KEYS
        if extra:
            raise _err("bad_settings", f"unknown model_options[{idx}] fields: {sorted(extra)}", unknown_fields=sorted(extra))
        oid = item.get("id")
        label = item.get("label")
        kind = item.get("kind")
        if not isinstance(oid, str) or not oid.strip():
            raise _err("bad_settings", f"model_options[{idx}].id must be a non-empty string")
        if not isinstance(label, str) or not label.strip():
            raise _err("bad_settings", f"model_options[{idx}].label must be a non-empty string")
        if not isinstance(kind, str) or kind not in ("local", "cloud"):
            raise _err("bad_settings", f"model_options[{idx}].kind must be 'local' or 'cloud'")
        oid_clean = oid.strip()
        if oid_clean in seen_ids:
            raise _err("bad_settings", f"duplicate model_options id {oid_clean!r}", id=oid_clean)
        seen_ids.add(oid_clean)

        llm_sub = {k: v for k, v in item.items() if k in _LLM_KEYS}
        field_name = "llm" if kind == "local" else "cloud_llm"
        llm_cfg, api_key = _parse_llm_entry(llm_sub, f"model_options[{idx}]" if field_name == "llm" else "cloud_llm")
        options.append(
            ModelOption(
                id=oid_clean,
                label=label.strip(),
                kind=kind,
                base_url=llm_cfg.base_url,
                model=llm_cfg.model,
                api_key_env=llm_cfg.api_key_env,
                timeout_seconds=llm_cfg.timeout_seconds,
                api_key=api_key,
            )
        )

    local_opts = [o for o in options if o.kind == "local"]
    cloud_opts = [o for o in options if o.kind == "cloud"]
    if not local_opts:
        raise _err("bad_settings", "model_options must include at least one 'local' option")

    by_id = {o.id: o for o in options}
    if has_default:
        if not isinstance(raw_default, str) or not raw_default.strip():
            raise _err("bad_settings", "model_default must be a non-empty string")
        default_id = raw_default.strip()
        if default_id not in by_id:
            raise _err("bad_settings", f"model_default {default_id!r} does not match any id in model_options", model_default=default_id)
    else:
        default_id = local_opts[0].id

    local_default = default_id if by_id[default_id].kind == "local" else local_opts[0].id
    if cloud_opts:
        cloud_default: Optional[str] = default_id if by_id[default_id].kind == "cloud" else cloud_opts[0].id
    else:
        cloud_default = None
    return tuple(options), local_default, cloud_default


def load_settings(path: str | Path) -> AppSettings:
    """Load and validate app_settings.json, reading any API key strictly from os.environ."""
    p = Path(path)
    try:
        raw_text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise _err("bad_settings", f"cannot read settings file {p}: {exc}", file=str(p)) from exc
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise _err("bad_settings", f"invalid JSON in settings file {p}: {exc}", file=str(p)) from exc
    if not isinstance(data, dict):
        raise _err("bad_settings", f"settings file {p} must contain a JSON object", file=str(p))

    _scan_for_secret_keys(data)

    extra = set(data) - _SETTINGS_KEYS
    if extra:
        raise _err("bad_settings", f"unknown settings fields: {sorted(extra)}", unknown_fields=sorted(extra))
    missing = _REQUIRED_SETTINGS_KEYS - set(data)
    if missing:
        raise _err("bad_settings", f"missing required settings fields: {sorted(missing)}", missing=sorted(missing))

    if "rpc" in data and "rpc_options" in data:
        raise _err("bad_settings", "settings cannot specify both 'rpc' and 'rpc_options'")
    if "rpc_options" in data:
        rpc_options, rpc_default = _parse_rpc_options(
            data["rpc_options"],
            data.get("rpc_default"),
            "rpc_default" in data,
        )
        rpc_url = next(o.url for o in rpc_options if o.id == rpc_default)
    elif "rpc" in data:
        if "rpc_default" in data:
            raise _err("bad_settings", "rpc_default requires rpc_options")
        rpc_url = validate_local_rpc_url(data["rpc"])
        rpc_options = (RpcOption(id="default", label="Local RPC", url=rpc_url),)
        rpc_default = "default"
    else:
        raise _err("bad_settings", "missing required settings fields: ['rpc']")

    if "exchange_options" in data:
        exchange_options, exchange_default = _parse_exchange_options(
            data["exchange_options"],
            data.get("exchange_default"),
            "exchange_default" in data,
        )
    else:
        if "exchange_default" in data:
            raise _err("bad_settings", "exchange_default requires exchange_options")
        exchange_options = (
            ExchangeOption(
                id="uniswap_v2",
                label="Uniswap V2",
                router=UNISWAP_V2_ROUTER,
                chain_id=None,
            ),
        )
        exchange_default = "uniswap_v2"

    ab_raw = data["address_book"]
    pol_raw = data["policy"]
    if not isinstance(ab_raw, str) or not ab_raw.strip():
        raise _err("bad_settings", "address_book must be a non-empty path string")
    if not isinstance(pol_raw, str) or not pol_raw.strip():
        raise _err("bad_settings", "policy must be a non-empty path string")

    settings_dir = p.resolve().parent
    try:
        address_book = load_address_book_file(_resolve_rel_path(settings_dir, ab_raw))
    except ModuleError as exc:
        if (
            exc.module == "runner"
            and exc.code == "bad_input_file"
            and exc.message.startswith("duplicate case-insensitive contact ")
        ):
            raise _err("bad_settings", exc.message, **exc.details) from exc
        raise
    _validate_address_book_no_duplicates(address_book)
    policy = load_policy_file(_resolve_rel_path(settings_dir, pol_raw))
    _validate_policy_deadline(policy)

    if "model_options" in data and ("llm" in data or "cloud_llm" in data):
        raise _err("bad_settings", "settings cannot specify both 'model_options' and 'llm'/'cloud_llm'")
    if "model_options" in data:
        model_options, model_default, cloud_model_default = _parse_model_options(
            data["model_options"],
            data.get("model_default"),
            "model_default" in data,
        )
        by_id = {o.id: o for o in model_options}
        local_opt = by_id[model_default]
        llm_settings = local_opt.to_llm_settings()
        api_key = local_opt.api_key
        if cloud_model_default is not None:
            cloud_opt = by_id[cloud_model_default]
            cloud_llm_settings: Optional[LlmSettings] = cloud_opt.to_llm_settings()
            cloud_api_key: Optional[str] = cloud_opt.api_key
        else:
            cloud_llm_settings = None
            cloud_api_key = None
    elif "llm" in data:
        if "model_default" in data:
            raise _err("bad_settings", "model_default requires model_options")
        llm_settings, api_key = _parse_llm_entry(data["llm"], "llm")
        cloud_llm_settings = None
        cloud_api_key = None
        if "cloud_llm" in data and data["cloud_llm"] is not None:
            cloud_llm_settings, cloud_api_key = _parse_llm_entry(data["cloud_llm"], "cloud_llm")
        opts_list = [
            ModelOption(
                id="local",
                label="Local model",
                kind="local",
                base_url=llm_settings.base_url,
                model=llm_settings.model,
                api_key_env=llm_settings.api_key_env,
                timeout_seconds=llm_settings.timeout_seconds,
                api_key=api_key,
            )
        ]
        cloud_model_default = None
        if cloud_llm_settings is not None:
            opts_list.append(
                ModelOption(
                    id="cloud",
                    label="Cloud model",
                    kind="cloud",
                    base_url=cloud_llm_settings.base_url,
                    model=cloud_llm_settings.model,
                    api_key_env=cloud_llm_settings.api_key_env,
                    timeout_seconds=cloud_llm_settings.timeout_seconds,
                    api_key=cloud_api_key,
                )
            )
            cloud_model_default = "cloud"
        model_options = tuple(opts_list)
        model_default = "local"
    else:
        raise _err("bad_settings", "missing required settings fields: ['llm']")

    all_secrets = tuple(
        dict.fromkeys(
            [opt.api_key for opt in model_options if opt.api_key]
            + [opt.api_key for opt in rpc_options if opt.api_key]
        )
    )

    helios_settings: Optional[HeliosSettings] = None
    if "helios" in data and data["helios"] is not None:
        helios_settings = _parse_helios_settings(data["helios"])

    cloud_threshold = 10
    if "cloud_threshold" in data:
        raw_thresh = data["cloud_threshold"]
        if isinstance(raw_thresh, bool) or not isinstance(raw_thresh, int) or raw_thresh < 1:
            raise _err("bad_settings", "cloud_threshold must be an integer >= 1")
        cloud_threshold = raw_thresh

    cloud_planner_ask = True
    if "cloud_planner_ask" in data:
        raw_ask = data["cloud_planner_ask"]
        if not isinstance(raw_ask, bool):
            raise _err("bad_settings", "cloud_planner_ask must be a boolean")
        cloud_planner_ask = raw_ask

    allow_remote_extractor = False
    if "allow_remote_extractor" in data:
        raw_allow = data["allow_remote_extractor"]
        if not isinstance(raw_allow, bool):
            raise _err("bad_settings", "allow_remote_extractor must be a boolean")
        allow_remote_extractor = raw_allow

    ask_before_every_signing = False
    if "ask_before_every_signing" in data:
        raw_ask_every = data["ask_before_every_signing"]
        if not isinstance(raw_ask_every, bool):
            raise _err("bad_settings", "ask_before_every_signing must be a boolean")
        ask_before_every_signing = raw_ask_every

    injection_classifier: Optional[str] = None
    if "injection_classifier" in data and data["injection_classifier"] is not None:
        raw_cls = data["injection_classifier"]
        if not isinstance(raw_cls, str) or not raw_cls.strip():
            raise _err("bad_settings", "injection_classifier must be a non-empty path string when set")
        injection_classifier = str(_resolve_rel_path(settings_dir, raw_cls.strip()))

    return AppSettings(
        rpc=rpc_url,
        address_book=address_book,
        policy=policy,
        llm=llm_settings,
        api_key=api_key,
        cloud_llm=cloud_llm_settings,
        cloud_api_key=cloud_api_key,
        cloud_threshold=cloud_threshold,
        cloud_planner_ask=cloud_planner_ask,
        allow_remote_extractor=allow_remote_extractor,
        injection_classifier=injection_classifier,
        rpc_options=rpc_options,
        rpc_default=rpc_default,
        model_options=model_options,
        model_default=model_default,
        cloud_model_default=cloud_model_default,
        exchange_options=exchange_options,
        exchange_default=exchange_default,
        helios=helios_settings,
        ask_before_every_signing=ask_before_every_signing,
        all_secrets=all_secrets,
    )


def _node_tools(nodes: list[Node]) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in nodes:
        try:
            out[node.id] = parse_call(node.call).tool
        except ModuleError:
            out[node.id] = node.type
    return out


def _map_errors_by_step(report: RunReport) -> dict[str, dict[str, Any]]:
    by_step: dict[str, dict[str, Any]] = {}
    unassigned: list[dict[str, Any]] = []
    for err in report.errors:
        details = err.get("details")
        nid = details.get("node_id") if isinstance(details, dict) else None
        if isinstance(nid, str) and nid:
            by_step[nid] = err
        else:
            unassigned.append(err)
    if unassigned:
        failed_steps = [
            sid for sid in report.order if report.status.get(sid) in ("failed", "denied") and sid not in by_step
        ]
        for err, sid in zip(unassigned, failed_steps):
            by_step[sid] = err
    return by_step


def _call_tagger(
    tagger: Callable[..., Any],
    text: str,
    address_book: dict[str, str],
    attachments: list[Attachment],
    *,
    injection_classifier: Any = None,
) -> Any:
    try:
        sig = inspect.signature(tagger)
    except (TypeError, ValueError):
        return tagger(text, address_book, attachments)
    params = list(sig.parameters.values())
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    kwargs: dict[str, Any] = {}
    if has_varkw or "injection_classifier" in sig.parameters:
        kwargs["injection_classifier"] = injection_classifier
    if "attachments" in sig.parameters or has_varargs or len(params) >= 3:
        return tagger(text, address_book, attachments, **kwargs)
    return tagger(text, address_book, **kwargs)


def _call_planner(
    planner: Callable[..., Any],
    tagged: Any,
    address_book: dict[str, str],
    llm: Any,
    choose: Callable[[str, list[str]], Optional[str]],
    *,
    cloud_llm: Any,
    threshold: int,
    confirm_cloud: Optional[Callable[[str], bool]] = None,
) -> Any:
    try:
        sig = inspect.signature(planner)
    except (TypeError, ValueError):
        return planner(
            tagged,
            address_book,
            llm,
            choose,
            cloud_llm=cloud_llm,
            threshold=threshold,
            confirm_cloud=confirm_cloud,
        )
    params = sig.parameters
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, Any] = {}
    if has_varkw or "cloud_llm" in params:
        kwargs["cloud_llm"] = cloud_llm
    if has_varkw or "threshold" in params:
        kwargs["threshold"] = threshold
    if has_varkw or "confirm_cloud" in params:
        kwargs["confirm_cloud"] = confirm_cloud
    return planner(tagged, address_book, llm, choose, **kwargs)


def _default_search() -> Optional[Callable[[str], str]]:
    provider = SEARCH_PROVIDERS.get("duckduckgo")
    if provider is None:
        return None
    return provider.search


def _search_endpoint_url(search_fn: Any) -> str:
    endpoint = getattr(search_fn, "endpoint", None)
    if isinstance(endpoint, str) and endpoint.strip():
        return endpoint.strip()
    owner = getattr(search_fn, "__self__", None)
    owner_endpoint = getattr(owner, "endpoint", None)
    if isinstance(owner_endpoint, str) and owner_endpoint.strip():
        return owner_endpoint.strip()
    provider = SEARCH_PROVIDERS.get("duckduckgo")
    if provider is not None and isinstance(getattr(provider, "endpoint", None), str):
        return provider.endpoint
    return "https://html.duckduckgo.com/html/"


class _RecordedLlm:
    """Equality-preserving LLM wrapper that records reader egress once per call."""

    def __init__(
        self,
        inner: Any,
        *,
        recorder: EgressRecorder,
        url: str | None,
        is_local: bool,
        get_purpose: Callable[[], str],
    ) -> None:
        self._inner = inner
        self._recorder = recorder
        self._url = getattr(inner, "base_url", None) or url
        self._is_local = is_local
        self._get_purpose = get_purpose

    def __call__(self, messages: list[dict[str, str]]) -> str:
        self._recorder.record_model(
            url=self._url,
            is_local=self._is_local,
            purpose=self._get_purpose(),
            messages=messages,
        )
        with suppress_llm_observer():
            return self._inner(messages)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _RecordedLlm):
            return self._inner == other._inner
        return self._inner == other


class _RecordedRpc:
    """Delegates RpcClient calls while recording non-loopback JSON-RPC egress."""

    def __init__(self, inner: RpcClient, *, url: str | None, recorder: EgressRecorder) -> None:
        self._inner = inner
        self._url = getattr(inner, "url", None) or url
        self._recorder = recorder

    def call(self, method: str, params: list[Any]) -> Any:
        self._recorder.record_rpc(url=self._url, method=method)
        return self._inner.call(method, params)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _node_output_sources(nodes: Sequence[Node], entries: Sequence[Any] = ()) -> dict[str, str]:
    sources: dict[str, str] = {}
    for node in nodes:
        if node.type != "tool":
            continue
        try:
            pc = parse_call(node.call)
        except ModuleError:
            continue
        if pc.tool == "websearch":
            sources[node.id] = "web"
        elif pc.tool == "doc_search":
            sources[node.id] = "document"
    return sources


def _format_node_output(sid: str, tool_name: Optional[str], report: RunReport) -> Any:
    raw_out = _json_safe(report.outputs.get(sid))
    if (
        tool_name == "get_permit2_allowance"
        and report.output_meta.get(sid, {}).get("expired") is True
    ):
        return f"{raw_out} (expired)"
    return raw_out


_REDACTED_DETAIL_CODES = frozenset({"insufficient_balance", "insufficient_allowance"})
_TX_FAILURE_CODES = frozenset(
    {"tx_reverted", "tx_stuck_nonce_gap", "tx_pending", "tx_not_found", "tx_failed", "wallet_no_answer"}
)


_NAME_PH_RE = re.compile(r"<name_(\d+)>")


def _search_name_placeholders(
    nodes: Sequence[Node],
    entries: Sequence[Any],
    address_book: dict[str, str],
) -> tuple[list[tuple[str, str]], frozenset[str]]:
    """Return distinct (contact_name, typed_word) pairs and websearch node ids with embedded <name_k>."""
    entries_by_ph = {
        e.placeholder: e for e in entries if isinstance(getattr(e, "placeholder", None), str)
    }
    book_by_lower = {
        k.strip().lower(): k.strip() for k in address_book if isinstance(k, str) and k.strip()
    }
    seen_names: dict[str, tuple[str, str]] = {}
    node_ids: set[str] = set()
    for n in nodes:
        if n.type != "tool":
            continue
        try:
            pc = parse_call(n.call)
        except ModuleError:
            continue
        if pc.tool != "websearch" or not pc.args:
            continue
        src_arg = pc.args[0]
        if src_arg.kind != "string":
            continue
        for m in _NAME_PH_RE.finditer(src_arg.raw):
            entry = entries_by_ph.get(m.group(0))
            if entry is None or not isinstance(entry.value, str) or not entry.value.strip():
                continue
            typed_word = entry.value
            contact_name = book_by_lower.get(typed_word.strip().lower(), typed_word.strip())
            key = contact_name.lower()
            if key not in seen_names:
                seen_names[key] = (contact_name, typed_word)
            node_ids.add(n.id)
    return list(seen_names.values()), frozenset(node_ids)


class AppSession:
    """Runs the interactive prompt -> plan -> check -> execute loop over the bridge."""

    def __init__(
        self,
        *,
        bridge: Any,
        tagger: Callable[..., Any],
        planner: Callable[..., Any],
        llm: Any,
        rpc: RpcClient,
        address_book: dict[str, str],
        policy: PolicyConfig,
        cloud_llm: Any = None,
        cloud_threshold: int = 10,
        cloud_planner_ask: bool = True,
        allow_remote_extractor: bool = False,
        llm_is_local: bool = False,
        llm_url: Optional[str] = None,
        cloud_llm_url: Optional[str] = None,
        rpc_url: Optional[str] = None,
        doc_text: Optional[Callable[[bytes, str], str]] = None,
        extractor_factory: Optional[Callable[[Any], Any]] = None,
        fetch_url: Any = _UNSET,
        search: Any = _UNSET,
        connect_timeout: float = 300.0,
        run_id_factory: Optional[Callable[[], str]] = None,
        write_line: Optional[Callable[[str], None]] = None,
        secret_values: tuple[str, ...] = (),
        injection_classifier: Any = None,
        protections_off: frozenset[str] = frozenset(),
        rpc_options: Optional[Sequence[RpcOption]] = None,
        rpc_default: Optional[str] = None,
        rpc_clients: Optional[dict[str, RpcClient]] = None,
        model_options: Optional[Sequence[ModelOption]] = None,
        model_default: Optional[str] = None,
        cloud_model_default: Optional[str] = None,
        llm_clients: Optional[dict[str, Any]] = None,
        exchange_options: Optional[Sequence[ExchangeOption]] = None,
        exchange_default: Optional[str] = None,
        helios: Optional[HeliosSettings] = None,
        helios_manager: Optional[HeliosManager] = None,
        helios_rpc_client: Optional[RpcClient] = None,
        ask_before_every_signing: bool = False,
    ) -> None:
        if isinstance(protections_off, (str, bytes)) or not isinstance(protections_off, (set, frozenset)):
            raise _err("bad_protections_off", "protections_off must be a frozenset of switch names")
        unknown_protections = set(protections_off) - ALLOWED_PROTECTIONS_OFF
        if unknown_protections:
            raise _err(
                "bad_protections_off",
                f"unknown protections_off switch(es): {sorted(unknown_protections)}",
                unknown=sorted(unknown_protections),
            )
        if isinstance(cloud_threshold, bool) or not isinstance(cloud_threshold, int) or cloud_threshold < 1:
            raise _err("bad_settings", "cloud_threshold must be an integer >= 1")
        _validate_address_book_no_duplicates(address_book)
        _validate_policy_deadline(policy)
        screening.install_log_redaction_filter()
        screening.configure_vocab(address_book.keys())
        self.bridge = bridge
        self.tagger = tagger
        self.planner = planner
        self.llm = llm
        self.rpc = rpc
        self.address_book = dict(address_book)
        self.policy = policy
        self.cloud_llm = cloud_llm
        self.cloud_threshold = cloud_threshold
        self.cloud_planner_ask = bool(cloud_planner_ask)
        self.allow_remote_extractor = bool(allow_remote_extractor)
        self.ask_before_every_signing = bool(ask_before_every_signing)
        self._llm_is_local = bool(llm_is_local)
        self._llm_url = llm_url or getattr(llm, "base_url", None)
        self._cloud_llm_url = cloud_llm_url or getattr(cloud_llm, "base_url", None)
        self._rpc_url = rpc_url or getattr(rpc, "url", None)
        self._doc_text = doc_text if doc_text is not None else default_doc_text
        self._extractor_factory = extractor_factory if extractor_factory is not None else make_extractor
        self._fetch_url = make_fetcher() if fetch_url is _UNSET else fetch_url
        self._search = _default_search() if search is _UNSET else search
        self.connect_timeout = connect_timeout
        self._run_id_factory = run_id_factory or (lambda: f"run-{uuid.uuid4().hex[:12]}")
        self._write = write_line or print
        self._secret_values = tuple(s for s in secret_values if s)
        self._auto_approver = AutoApprover(policy)
        self._protections_off: frozenset[str] = frozenset(protections_off)
        for sw in sorted(self._protections_off):
            log.warning("Protection switch off at start-up: protection_off:%s", sw)
        if injection_classifier is None or isinstance(injection_classifier, (str, Path)):
            self._injection_classifier, self._injection_classifier_active = screening.make_injection_classifier(
                None if injection_classifier is None else str(injection_classifier)
            )
        else:
            self._injection_classifier = injection_classifier
            self._injection_classifier_active = True

        # Provider option lists (RPC and models)
        if rpc_options is not None and len(rpc_options) > 0:
            self._rpc_options: tuple[RpcOption, ...] = tuple(rpc_options)
            self._rpc_default: str = rpc_default or self._rpc_options[0].id
        else:
            self._rpc_options = (
                RpcOption(
                    id="default",
                    label="Local RPC",
                    url=self._rpc_url or "http://127.0.0.1:8545",
                ),
            )
            self._rpc_default = "default"
        self._rpc_by_id: dict[str, RpcOption] = {opt.id: opt for opt in self._rpc_options}
        self._rpc_clients: dict[str, RpcClient] = {self._rpc_default: rpc}
        if rpc_clients:
            self._rpc_clients.update(rpc_clients)
        self._helios_settings: Optional[HeliosSettings] = helios
        self._helios: HeliosManager = helios_manager or HeliosManager()
        self._helios_rpc_client: Optional[RpcClient] = helios_rpc_client
        self._helios_rpc_clients: dict[str, RpcClient] = {}

        self._has_explicit_model_options = model_options is not None and len(model_options) > 0
        if self._has_explicit_model_options:
            assert model_options is not None
            self._model_options: tuple[ModelOption, ...] = tuple(model_options)
            local_opts = [o for o in self._model_options if o.kind == "local"]
            cloud_opts = [o for o in self._model_options if o.kind == "cloud"]
            self._model_default: str = model_default or (local_opts[0].id if local_opts else self._model_options[0].id)
            self._cloud_model_default: Optional[str] = (
                cloud_model_default if cloud_model_default is not None else (cloud_opts[0].id if cloud_opts else None)
            )
        else:
            default_opts: list[ModelOption] = [
                ModelOption(
                    id="local",
                    label="Local model",
                    kind="local",
                    base_url=self._llm_url or "http://127.0.0.1:8080/v1",
                    model="local-model",
                )
            ]
            if self.cloud_llm is not None:
                default_opts.append(
                    ModelOption(
                        id="cloud",
                        label="Cloud model",
                        kind="cloud",
                        base_url=self._cloud_llm_url or "https://generativelanguage.googleapis.com/v1beta/openai",
                        model="cloud-model",
                    )
                )
            self._model_options = tuple(default_opts)
            self._model_default = "local"
            self._cloud_model_default = "cloud" if self.cloud_llm is not None else None
        self._model_by_id: dict[str, ModelOption] = {opt.id: opt for opt in self._model_options}
        self._llm_clients: dict[str, Any] = {self._model_default: llm}
        if self._cloud_model_default is not None and self.cloud_llm is not None:
            self._llm_clients[self._cloud_model_default] = self.cloud_llm
        if llm_clients:
            self._llm_clients.update(llm_clients)

        if exchange_options is not None and len(exchange_options) > 0:
            self._exchange_options: tuple[ExchangeOption, ...] = tuple(exchange_options)
            self._exchange_default: str = exchange_default or self._exchange_options[0].id
        else:
            self._exchange_options = (
                ExchangeOption(
                    id="uniswap_v2",
                    label="Uniswap V2",
                    router=UNISWAP_V2_ROUTER,
                    chain_id=None,
                ),
            )
            self._exchange_default = "uniswap_v2"
        self._exchange_by_id: dict[str, ExchangeOption] = {opt.id: opt for opt in self._exchange_options}

        if hasattr(self.bridge, "set_cloud_reader_available"):
            self.bridge.set_cloud_reader_available(self._cloud_model_default is not None)
        if hasattr(self.bridge, "set_ask_before_every_signing"):
            self.bridge.set_ask_before_every_signing(self.ask_before_every_signing)
        if hasattr(self.bridge, "set_provider_options"):
            self.bridge.set_provider_options(
                rpc_options=[
                    {"id": o.id, "label": o.label, "kind": o.kind, "chain_id": o.chain_id}
                    for o in self._rpc_options
                ],
                rpc_default=self._rpc_default,
                model_options=[{"id": o.id, "label": o.label, "kind": o.kind} for o in self._model_options],
                model_default=self._model_default,
                cloud_model_default=self._cloud_model_default,
                exchange_options=[
                    {"id": o.id, "label": o.label, "chain_id": o.chain_id}
                    for o in self._exchange_options
                ],
                exchange_default=self._exchange_default,
            )

    def _get_rpc_client(self, opt: RpcOption) -> RpcClient:
        client = self._rpc_clients.get(opt.id)
        if client is None:
            client = HttpRpcClient(opt.effective_url())
            self._rpc_clients[opt.id] = client
        return client

    def _get_helios_rpc_client(self, url: str) -> RpcClient:
        if self._helios_rpc_client is not None:
            return self._helios_rpc_client
        client = self._helios_rpc_clients.get(url)
        if client is None:
            client = HttpRpcClient(url)
            self._helios_rpc_clients[url] = client
        return client

    def _get_llm_client(self, opt: ModelOption) -> Any:
        client = self._llm_clients.get(opt.id)
        if client is None:
            client = make_llm(
                opt.base_url,
                opt.model,
                opt.api_key,
                timeout=opt.timeout_seconds,
            )
            self._llm_clients[opt.id] = client
        return client

    def start(self) -> str:
        """Verify local RPC, start the bridge, print the page URL, and wait for hello."""
        for sw in sorted(self._protections_off):
            log.warning("Protection switch off at start-up: protection_off:%s", sw)
            self._write(f"WARNING: protection_off:{sw}")
        rpc_chain_id = check_rpc_chain_id(self.rpc)
        self.bridge.start()
        url = self.bridge.page_url()
        self._write(f"Open wallet bridge page: {url}")
        self._write(f"Waiting up to {self.connect_timeout:g}s for wallet hello (RPC chain_id={rpc_chain_id})...")
        account = self.bridge.wait_connected(timeout=self.connect_timeout)
        self._write(f"Wallet connected: {account} (chain_id={self.bridge.chain_id})")
        return account

    def stop(self) -> None:
        self._helios.stop()
        self.bridge.stop()

    def _check_cancelled(self, run_id: str) -> None:
        reason = self.bridge.cancel_reason(run_id)
        if reason is not None:
            code, message = reason
            raise _err(code, message, run_id=run_id)

    def _log_transcript(self, run_id: str, transcript: Any) -> None:
        if not isinstance(transcript, list):
            return
        log.info("Run %s planner transcript (%d messages):", run_id, len(transcript))
        for idx, msg in enumerate(transcript, 1):
            if isinstance(msg, dict):
                role = str(msg.get("role", "?"))
                content = _scrub(str(msg.get("content", "")), self._secret_values)
                log.info("  [%s #%d %s] %s", run_id, idx, role, content)
            else:
                log.info("  [%s #%d] %s", run_id, idx, _scrub(str(msg), self._secret_values))

    def _emit_report_nodes(
        self,
        run_id: str,
        report: RunReport,
        *,
        node_sources: Optional[dict[str, str]] = None,
        tool_by_id: Optional[dict[str, str]] = None,
    ) -> None:
        errors_by_step = _map_errors_by_step(report)
        ordered = list(report.order) + [sid for sid in report.status if sid not in report.order]
        for sid in ordered:
            status = report.status.get(sid, "unknown")
            err = errors_by_step.get(sid)
            if err is not None:
                detail: dict[str, Any] = {
                    "id": sid,
                    "status": status,
                    "error": _scrub(f"{err['module']}.{err['code']}: {err['message']}", self._secret_values),
                }
            elif status == "stray":
                detail = {"id": sid, "status": status, "output": None}
            else:
                tname = tool_by_id.get(sid) if tool_by_id is not None else None
                detail = {
                    "id": sid,
                    "status": status,
                    "output": _format_node_output(sid, tname, report),
                }
                if node_sources and sid in node_sources:
                    detail["source"] = node_sources[sid]
            self.bridge.send_status(run_id, "running", detail)

    def _protection_off_warnings(self) -> list[str]:
        return [f"protection_off:{name}" for name in sorted(self._protections_off)]

    def _build_done_detail(
        self,
        run_id: str,
        nodes: list[Node],
        report: RunReport,
        *,
        node_sources: Optional[dict[str, str]] = None,
        recorder: Optional[EgressRecorder] = None,
    ) -> dict[str, Any]:
        tool_by_id = _node_tools(nodes)
        sources = _node_output_sources(nodes) if node_sources is None else node_sources
        errors_by_step = _map_errors_by_step(report)
        rows: list[dict[str, Any]] = []
        for sid, status in report.status.items():
            if sid.endswith(".reset"):
                tname = "approve (reset allowance to zero)"
            elif sid.endswith(".approve"):
                tname = "approve"
            else:
                tname = tool_by_id.get(sid, "?")
            err = errors_by_step.get(sid)
            row: dict[str, Any] = {
                "id": sid,
                "tool": tname,
                "status": status,
                "auto_approved": sid in report.auto_approved,
            }
            if sid in report.summaries and not report.preview:
                is_auto = sid in report.auto_approved
                row["approval"] = (
                    "sent without a click (under limit)" if is_auto else "approved by you"
                )
                if recorder is not None:
                    recorder.record_signing_step(step_id=sid, tool=tname, auto_approved=is_auto)
            if err is not None:
                row["error"] = _scrub(f"{err['module']}.{err['code']}: {err['message']}", self._secret_values)
            elif sid in report.outputs:
                row["output"] = _format_node_output(sid, tname, report)
                if sid in sources:
                    row["source"] = sources[sid]
            rows.append(row)
        out: dict[str, Any] = {"run_id": run_id, "rows": rows}
        if report.preview:
            out["preview"] = True
            if report.preview_totals:
                out["preview_totals"] = list(report.preview_totals)
        if recorder is not None:
            out["egress"] = recorder.to_dict()
            if recorder.exchange_label:
                out["exchange_label"] = recorder.exchange_label
            if recorder.rpc_verified is not None:
                out["rpc_verified"] = recorder.rpc_verified
        prot_warnings = self._protection_off_warnings()
        if prot_warnings:
            out["warnings"] = prot_warnings
        return out

    def _log_egress_summary(self, run_id: str, phase: str, recorder: EgressRecorder) -> None:
        summary = recorder.log_summary()
        log.info(
            "Run %s %s egress: records=%d local_model_calls=%d hosts=%s",
            run_id,
            phase,
            summary["record_count"],
            summary["local_model_calls"],
            summary["hosts"],
        )

    def run_once(self, timeout: Optional[float] = None) -> str:
        """Wait for one prompt from the page and execute it end-to-end."""
        prompt = self.bridge.next_prompt(timeout=timeout)
        run_id = self._run_id_factory()
        recorder = EgressRecorder(secrets=self._secret_values)
        self.bridge.begin_run(run_id, account=prompt.account, chain_id=prompt.chain_id)
        try:
            self._execute_prompt(run_id, prompt, recorder=recorder)
        except ModuleError as exc:
            reason = self.bridge.cancel_reason(run_id)
            if reason is not None:
                code, msg = reason
                detail = {"module": MOD, "code": code, "message": _scrub(msg, self._secret_values)}
            else:
                if exc.code == "plan_failed":
                    log.warning(
                        "Run %s failed (%s.%s): raw_message=%s details=%s",
                        run_id,
                        exc.module,
                        exc.code,
                        _scrub(exc.message, self._secret_values),
                        _scrub(str(exc.details), self._secret_values),
                    )
                    wire_message = "The model could not plan this request. Try rephrasing it."
                else:
                    if (exc.code in _REDACTED_DETAIL_CODES or exc.code in _TX_FAILURE_CODES) and exc.details:
                        log.warning(
                            "Run %s failed (%s.%s): details=%s",
                            run_id,
                            exc.module,
                            exc.code,
                            _scrub(str(exc.details), self._secret_values),
                        )
                    wire_message = _scrub(exc.message, self._secret_values)
                detail: dict[str, Any] = {
                    "module": exc.module,
                    "code": exc.code,
                    "message": wire_message,
                }
                if isinstance(exc.details, dict):
                    tx_hash = exc.details.get("hash") or exc.details.get("tx_hash")
                    if isinstance(tx_hash, str) and tx_hash.strip():
                        detail["hash"] = _scrub(tx_hash.strip(), self._secret_values)
            if recorder.has_activity():
                detail["egress"] = recorder.to_dict()
                self._log_egress_summary(run_id, "error", recorder)
            prot_warnings = self._protection_off_warnings()
            if prot_warnings:
                detail["warnings"] = prot_warnings
            self.bridge.send_status(run_id, "error", detail)
        except Exception as exc:  # noqa: BLE001
            reason = self.bridge.cancel_reason(run_id)
            if reason is not None:
                code, msg = reason
                detail = {"module": MOD, "code": code, "message": _scrub(msg, self._secret_values)}
            else:
                detail = {
                    "module": MOD,
                    "code": "internal_error",
                    "message": _scrub(str(exc), self._secret_values),
                }
            if recorder.has_activity():
                detail["egress"] = recorder.to_dict()
                self._log_egress_summary(run_id, "error", recorder)
            prot_warnings = self._protection_off_warnings()
            if prot_warnings:
                detail["warnings"] = prot_warnings
            self.bridge.send_status(run_id, "error", detail)
        finally:
            try:
                self.bridge.forget_run(run_id)
            finally:
                self.bridge.end_run(run_id)
        return run_id

    def _execute_prompt(
        self,
        run_id: str,
        prompt: Any,
        *,
        recorder: Optional[EgressRecorder] = None,
    ) -> None:
        if recorder is None:
            recorder = EgressRecorder(secrets=self._secret_values)
        self._check_cancelled(run_id)

        raw_rpc_id = getattr(prompt, "rpc", None)
        if raw_rpc_id is None:
            rpc_id = self._rpc_default
        elif not isinstance(raw_rpc_id, str) or not raw_rpc_id.strip() or raw_rpc_id.strip() not in self._rpc_by_id:
            raise _err("bad_prompt", f"unknown or invalid rpc option: {raw_rpc_id!r}")
        else:
            rpc_id = raw_rpc_id.strip()
        selected_rpc_opt = self._rpc_by_id[rpc_id]

        raw_rpc_verify = getattr(prompt, "rpc_verify", None)
        if raw_rpc_verify is not None and not isinstance(raw_rpc_verify, bool):
            raise _err("bad_prompt", "prompt rpc_verify must be a boolean")

        if selected_rpc_opt.chain_id is not None and prompt.chain_id != selected_rpc_opt.chain_id:
            raise _err(
                "rpc_chain_mismatch",
                (
                    f"Wallet chain_id {prompt.chain_id} does not match selected RPC "
                    f"({selected_rpc_opt.label}) chain_id {selected_rpc_opt.chain_id}. "
                    "Switch networks or choose another RPC node."
                ),
                wallet_chain_id=prompt.chain_id,
                rpc_chain_id=selected_rpc_opt.chain_id,
                rpc=selected_rpc_opt.id,
            )

        rpc_verified: Optional[bool] = None
        rpc_card_line: Optional[str] = None
        if selected_rpc_opt.kind == "remote":
            verify_with_helios = True if raw_rpc_verify is None else raw_rpc_verify
            if verify_with_helios:
                helios_url = self._helios.ensure_running(
                    selected_rpc_opt.effective_url(),
                    prompt.chain_id,
                    self._helios_settings,
                    secrets=self._secret_values,
                )
                selected_rpc_client = self._get_helios_rpc_client(helios_url)
                rpc_verified = True
                rpc_card_line = f"Chain data verified by Helios (source: {selected_rpc_opt.label})"
                if self._helios_settings is not None:
                    recorder.record_consensus_rpc(url=self._helios_settings.consensus_rpc.get(prompt.chain_id))
            else:
                selected_rpc_client = self._get_rpc_client(selected_rpc_opt)
                rpc_verified = False
                rpc_card_line = f"Chain data from {selected_rpc_opt.label}, not verified"
        else:
            selected_rpc_client = self._get_rpc_client(selected_rpc_opt)
        recorder.rpc_verified = rpc_verified

        raw_model_id = getattr(prompt, "model", None)
        if raw_model_id is None:
            model_id = self._model_default
        elif (
            not isinstance(raw_model_id, str)
            or not raw_model_id.strip()
            or raw_model_id.strip() not in self._model_by_id
            or self._model_by_id[raw_model_id.strip()].kind != "local"
        ):
            raise _err("bad_prompt", f"unknown or invalid model option: {raw_model_id!r}")
        else:
            model_id = raw_model_id.strip()
        selected_local_opt = self._model_by_id[model_id]
        selected_local_llm = self._get_llm_client(selected_local_opt)
        selected_local_url = selected_local_opt.base_url if self._has_explicit_model_options else self._llm_url
        selected_local_is_local = (
            _is_loopback_url(selected_local_opt.base_url)
            if self._has_explicit_model_options
            else self._llm_is_local
        )

        raw_cloud_id = getattr(prompt, "cloud_model", None)
        if raw_cloud_id is None:
            cloud_id = self._cloud_model_default
        elif (
            not isinstance(raw_cloud_id, str)
            or not raw_cloud_id.strip()
            or raw_cloud_id.strip() not in self._model_by_id
            or self._model_by_id[raw_cloud_id.strip()].kind != "cloud"
        ):
            raise _err("bad_prompt", f"unknown or invalid cloud_model option: {raw_cloud_id!r}")
        else:
            cloud_id = raw_cloud_id.strip()
        selected_cloud_opt = self._model_by_id[cloud_id] if cloud_id is not None else None
        selected_cloud_llm = self._get_llm_client(selected_cloud_opt) if selected_cloud_opt is not None else None
        selected_cloud_url = (
            selected_cloud_opt.base_url
            if selected_cloud_opt is not None and self._has_explicit_model_options
            else self._cloud_llm_url
        )

        recorder.rpc_label = selected_rpc_opt.label
        recorder.model_label = selected_local_opt.label
        recorder.cloud_model_label = selected_cloud_opt.label if selected_cloud_opt is not None else None

        raw_exchange_id = getattr(prompt, "exchange", None)
        if raw_exchange_id is None:
            default_opt = self._exchange_by_id[self._exchange_default]
            if _exchange_matches_chain(default_opt.chain_id, prompt.chain_id):
                selected_exchange_opt: Optional[ExchangeOption] = default_opt
            else:
                selected_exchange_opt = next(
                    (o for o in self._exchange_options if _exchange_matches_chain(o.chain_id, prompt.chain_id)),
                    None,
                )
        elif (
            not isinstance(raw_exchange_id, str)
            or not raw_exchange_id.strip()
            or raw_exchange_id.strip() not in self._exchange_by_id
        ):
            raise _err("bad_prompt", f"unknown or invalid exchange option: {raw_exchange_id!r}")
        else:
            selected_exchange_opt = self._exchange_by_id[raw_exchange_id.strip()]
            if not _exchange_matches_chain(selected_exchange_opt.chain_id, prompt.chain_id):
                raise _err(
                    "exchange_not_on_chain",
                    (
                        f"Exchange {selected_exchange_opt.label!r} is not deployed on "
                        f"{chain_name(prompt.chain_id)} (chain {prompt.chain_id})."
                    ),
                    exchange=selected_exchange_opt.id,
                    chain_id=prompt.chain_id,
                )
        recorder.exchange_label = selected_exchange_opt.label if selected_exchange_opt is not None else None

        rpc = _RecordedRpc(selected_rpc_client, url=selected_rpc_opt.url, recorder=recorder)
        account = check_address(prompt.account, "wallet account")
        try:
            rpc_chain_id = check_rpc_chain_id(rpc)
        except ModuleError as exc:
            if exc.code == "rpc_unreachable":
                raise _err(
                    "rpc_unreachable",
                    (
                        f"Selected RPC ({selected_rpc_opt.label}) did not answer. "
                        "Choose another RPC node from the list or check that it is running."
                    ),
                    rpc=selected_rpc_opt.id,
                ) from exc
            raise
        if prompt.chain_id != rpc_chain_id:
            raise _err(
                "rpc_chain_mismatch",
                (
                    f"Wallet chain_id {prompt.chain_id} does not match selected RPC "
                    f"({selected_rpc_opt.label}) chain_id {rpc_chain_id}. "
                    "Switch networks or choose another RPC node."
                ),
                wallet_chain_id=prompt.chain_id,
                rpc_chain_id=rpc_chain_id,
                rpc=selected_rpc_opt.id,
            )
        reader = getattr(prompt, "reader", "local")
        if not isinstance(reader, str) or reader not in ("local", "cloud"):
            raise _err("bad_prompt", "prompt reader must be 'local' or 'cloud'")
        if reader == "cloud" and selected_cloud_llm is None:
            raise _err(
                "cloud_reader_unavailable",
                "cloud reader requested, but cloud_llm is not configured",
            )
        raw_preview = getattr(prompt, "preview", False)
        if not isinstance(raw_preview, bool):
            raise _err("bad_prompt", "prompt preview must be a boolean")
        preview_run = bool(raw_preview)

        raw_ask_before_every = getattr(prompt, "ask_before_every", None)
        if raw_ask_before_every is not None and not isinstance(raw_ask_before_every, bool):
            raise _err("bad_prompt", "prompt ask_before_every must be a boolean")
        ask_before_every_run = (
            self.ask_before_every_signing
            if raw_ask_before_every is None
            else bool(raw_ask_before_every)
        )

        raw_attachments = list(getattr(prompt, "attachments", ()) or ())
        front_attachments: list[Attachment] = []
        doc_warnings: list[str] = []
        for att in raw_attachments:
            if isinstance(att, Attachment):
                if att.kind != "doc":
                    raise _err("bad_prompt", "unsupported attachment kind")
                front_attachments.append(Attachment(kind="doc", text=_strip_doc_chars(att.text), mime=att.mime))
            else:
                kind = getattr(att, "kind", None)
                if kind == "doc":
                    raw_data = getattr(att, "data", None)
                    mime = getattr(att, "mime", None)
                    if not isinstance(raw_data, (bytes, bytearray)) or not isinstance(mime, str):
                        raise _err("bad_prompt", "doc attachment requires bytes and mime")
                    try:
                        extracted = self._doc_text(bytes(raw_data), mime)
                    except ModuleError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        raise _err("bad_attachment_encoding", "attachment text extraction failed") from exc
                    if not isinstance(extracted, str):
                        raise _err("bad_attachment_encoding", "doc_text must return a string")
                    if getattr(extracted, "hidden_count", 0) > 0 and "hidden_text_ignored" not in doc_warnings:
                        doc_warnings.append("hidden_text_ignored")
                    if getattr(extracted, "unresolved_count", 0) > 0 and "unclear_text_ignored" not in doc_warnings:
                        doc_warnings.append("unclear_text_ignored")
                    front_attachments.append(
                        Attachment(kind="doc", text=_strip_doc_chars(extracted), mime=mime)
                    )
                else:
                    raise _err("bad_prompt", "unsupported attachment kind")

        for code in doc_warnings:
            log.warning("Run %s warning: %s", run_id, code)
        warned_remote_extractor = False
        tagging_detail: dict[str, Any] = {}
        run_warnings = list(doc_warnings)
        if not self._injection_classifier_active and "injection_classifier_off" not in run_warnings:
            log.warning("Run %s warning: injection_classifier_off", run_id)
            run_warnings.append("injection_classifier_off")
        if reader == "cloud":
            if "reader_cloud" not in run_warnings:
                log.warning("Run %s warning: reader_cloud", run_id)
                run_warnings.append("reader_cloud")
        elif raw_attachments and not selected_local_is_local and not self.allow_remote_extractor:
            warned_remote_extractor = True
            log.warning("Run %s warning: extractor_not_local", run_id)
            run_warnings.append("extractor_not_local")
        for pw in self._protection_off_warnings():
            if pw not in run_warnings:
                log.warning("Run %s warning: %s", run_id, pw)
                run_warnings.append(pw)
        emitted_warnings: set[str] = set(run_warnings)
        if run_warnings:
            tagging_detail["warnings"] = run_warnings
        def _run_tagging_stage(request_text: str, initial_detail: dict[str, Any]) -> Any:
            self.bridge.send_status(run_id, "tagging", initial_detail)
            tagged_res = _call_tagger(
                self.tagger,
                request_text,
                self.address_book,
                front_attachments,
                injection_classifier=self._injection_classifier,
            )
            self._check_cancelled(run_id)
            new_tag_warnings: list[str] = []
            for raw_w in getattr(tagged_res, "warnings", None) or ():
                w = str(raw_w)
                if w and w not in emitted_warnings:
                    emitted_warnings.add(w)
                    new_tag_warnings.append(w)
                    log.warning("Run %s warning: %s", run_id, w)
            manifest = [str(item) for item in (getattr(tagged_res, "manifest", None) or ())]
            manifest_detail: dict[str, Any] = {"manifest": manifest}
            if new_tag_warnings:
                manifest_detail["warnings"] = new_tag_warnings
            self.bridge.send_status(run_id, "tagging", manifest_detail)
            return tagged_res

        def _plan_choose(question: str, options: list[str]) -> Optional[str]:
            self._check_cancelled(run_id)
            ans = self.bridge.ask_question(run_id, question, options)
            self._check_cancelled(run_id)
            return ans

        cloud_approved_for_run = False

        def _confirm_cloud(reason: str) -> bool:
            nonlocal cloud_approved_for_run
            self._check_cancelled(run_id)
            if cloud_approved_for_run:
                return True
            why = (
                "This request is too complex for the model on this computer"
                if reason == "complex"
                else "The model on this computer could not plan this request"
            )
            q_text = (
                "Use the cloud model for this request?\n\n"
                f"{why}.\n"
                "What will be sent: your request with addresses, amounts and names replaced by "
                "placeholders, and one line per attached document giving counts only; no document text."
            )
            ans = self.bridge.ask_question(run_id, q_text, ["Approve", "Deny"])
            self._check_cancelled(run_id)
            if ans == "Approve":
                cloud_approved_for_run = True
                return True
            return False

        def _on_planner_llm_call(
            *,
            url: str | None,
            messages: list[dict[str, Any]],
            slot: str | None = None,
            purpose: str | None = None,
        ) -> None:
            if slot == "cloud":
                is_local: bool | None = False
                resolved_url = url or selected_cloud_url
                label = selected_cloud_opt.label if selected_cloud_opt is not None else None
            elif slot == "local":
                is_local = selected_local_is_local
                resolved_url = url or selected_local_url
                label = selected_local_opt.label
            else:
                is_local = None
                resolved_url = url
                label = None
            recorder.record_model(
                url=resolved_url,
                is_local=is_local,
                purpose=purpose or "planning",
                messages=messages,
                label=label,
            )

        tagged = _run_tagging_stage(prompt.text, tagging_detail)
        clarification_lines: list[str] = []
        user_clarifications: list[str] = []
        round_num = 0

        while True:
            planning_start_detail: dict[str, Any] = (
                {"clarification_round": round_num} if round_num in (1, 2) else {}
            )
            self.bridge.send_status(run_id, "planning", planning_start_detail)
            try:
                with observe_llm_calls(_on_planner_llm_call):
                    plan_res = _call_planner(
                        self.planner,
                        tagged,
                        self.address_book,
                        selected_local_llm,
                        _plan_choose,
                        cloud_llm=selected_cloud_llm,
                        threshold=self.cloud_threshold,
                        confirm_cloud=_confirm_cloud if self.cloud_planner_ask else None,
                    )
                if getattr(plan_res, "preview", False) is True:
                    preview_run = True
                break
            except ModuleError as exc:
                is_ambiguous = (
                    exc.module in ("front.planner", "front")
                    and exc.code == "planner_error"
                    and isinstance(exc.details, dict)
                    and exc.details.get("error") == "ambiguous_prompt"
                )
                if not is_ambiguous:
                    raise
                missing_raw = exc.details.get("missing", "")
                current_entries = list(getattr(tagged, "entries", None) or ())
                question_text = build_clarification_question(missing_raw, current_entries)
                if round_num >= MAX_CLARIFICATION_ROUNDS:
                    prefix = "I need one more detail: "
                    if question_text is not None and question_text.startswith(prefix):
                        rendered_missing = question_text[len(prefix) :]
                        unclear_msg = f"Still unclear after two questions. Last thing missing: {rendered_missing}"
                    else:
                        unclear_msg = "Still unclear after two questions."
                    raise ModuleError(
                        exc.module,
                        "still_unclear",
                        unclear_msg,
                        exc.details,
                    ) from None
                if question_text is None:
                    raise
                next_round = round_num + 1
                log.info("Run %s clarification round %d asked", run_id, next_round)
                self._check_cancelled(run_id)
                ask_text_fn = getattr(self.bridge, "ask_text", None)
                if callable(ask_text_fn):
                    raw_ans = ask_text_fn(run_id, question_text)
                else:
                    raw_ans = self.bridge.ask_question(run_id, question_text, ["Cancel request"])
                self._check_cancelled(run_id)
                if raw_ans is None:
                    raise _err(
                        "clarification_timeout",
                        "You did not answer the question in time. Nothing was done.",
                    ) from None
                if raw_ans == "" or raw_ans == "Cancel request":
                    raise
                if not isinstance(raw_ans, str):
                    raise _err(
                        "bad_clarification",
                        "Clarification answer must be a string.",
                    ) from None
                cleaned_ans = strip_request_chars(raw_ans)
                trimmed_ans = cleaned_ans.strip()
                if (
                    not trimmed_ans
                    or len(trimmed_ans) > MAX_CLARIFICATION_ANSWER_CHARS
                    or len(raw_ans.strip()) > MAX_CLARIFICATION_ANSWER_CHARS
                ):
                    raise _err(
                        "bad_clarification",
                        f"Clarification answer must be between 1 and {MAX_CLARIFICATION_ANSWER_CHARS} characters.",
                    ) from None
                lower_ans = trimmed_ans.lower()
                if (
                    any(tok in lower_ans for tok in _FORBIDDEN_CLARIFICATION_TOKENS)
                    or _CLARIFICATION_PASTE_MARK_RE.search(trimmed_ans) is not None
                ):
                    raise _err(
                        "bad_clarification",
                        "Clarification answer must not contain paste marks or wrapper tags.",
                    ) from None
                sec_res = screening.screen_secrets(trimmed_ans, source="user")
                inj_res = screening.screen_injection(
                    sec_res.clean_text,
                    source="user",
                    classifier=self._injection_classifier,
                )
                if inj_res.suspicious_removed and "suspicious_text_removed" not in emitted_warnings:
                    emitted_warnings.add("suspicious_text_removed")
                    log.warning("Run %s warning: suspicious_text_removed", run_id)
                if not inj_res.clean_text.strip():
                    raise _err(
                        "bad_clarification",
                        "Clarification answer was empty after screening.",
                    ) from None
                log.info("Run %s clarification round %d answered", run_id, next_round)
                safe_q = re.sub(r"[\r\n]+", " ", question_text).replace('"', "'")
                safe_a = re.sub(r"[\r\n]+", " ", trimmed_ans).replace('"', "'")
                user_clarifications.append(inj_res.clean_text.strip())
                clarification_lines.append(
                    f'[clarification {next_round}] The assistant asked: "{safe_q}" The user answered: "{safe_a}"'
                )
                combined_text = "\n".join([prompt.text, *clarification_lines])
                round_num = next_round
                tagged = _run_tagging_stage(combined_text, {})

        self._log_transcript(run_id, getattr(plan_res, "transcript", []))
        self._check_cancelled(run_id)

        dag_nodes = [
            {"id": n.id, "type": n.type, "call": n.call, "parents": list(n.parents)}
            for n in plan_res.nodes
        ]
        planning_done_detail: dict[str, Any] = {
            "nodes": dag_nodes,
            "model": getattr(plan_res, "used", "local"),
            "complexity": getattr(plan_res, "complexity", 0),
        }
        if round_num in (1, 2):
            planning_done_detail["clarification_round"] = round_num
        if preview_run:
            planning_done_detail["preview"] = True
        self.bridge.send_status(
            run_id,
            "planning",
            planning_done_detail,
        )

        tagged_attachments = dict(getattr(tagged, "attachments", None) or {})
        tagged_attachment_names = dict(getattr(tagged, "attachment_names", None) or {})
        self.bridge.send_status(run_id, "checking", {})
        if "static_checks" not in self._protections_off:
            check_dag(
                plan_res.nodes,
                plan_res.entries,
                enabled_tools=self.policy.enabled_tools,
                attachments=set(tagged_attachments),
                allow_search_name=True,
            )
        if "plan_request_check" not in self._protections_off:
            user_text = "\n".join([prompt.text, *user_clarifications])
            check_plan_against_request(
                plan_res.nodes,
                plan_res.entries,
                user_text,
                policy=self.policy,
                address_book=self.address_book,
            )
        search_names, search_name_nodes = _search_name_placeholders(
            plan_res.nodes,
            plan_res.entries,
            self.address_book,
        )
        for contact_name, typed_word in search_names:
            self._check_cancelled(run_id)
            q_text = (
                f"{contact_name} is one of your contacts. "
                f'Search the web for the word "{typed_word}" anyway?'
            )
            try:
                ans = self.bridge.ask_question(run_id, q_text, ["Search anyway", "Don't search"])
            except ModuleError as exc:
                if exc.code == "timeout":
                    ans = None
                else:
                    raise
            self._check_cancelled(run_id)
            if ans != "Search anyway":
                raise _err(
                    "search_name_declined",
                    "Nothing was searched or sent: the search would have included your contact's name.",
                )
        tool_by_id = _node_tools(plan_res.nodes)
        if (
            reader == "local"
            and not warned_remote_extractor
            and not selected_local_is_local
            and not self.allow_remote_extractor
            and any(tool in _EXTRACTOR_TOOLS for tool in tool_by_id.values())
        ):
            warned_remote_extractor = True
            log.warning("Run %s warning: extractor_not_local", run_id)
            self.bridge.send_status(run_id, "checking", {"warnings": ["extractor_not_local"]})
        self._check_cancelled(run_id)

        self.bridge.send_status(run_id, "running", {})

        def _ask_user(question: str) -> str:
            self._check_cancelled(run_id)
            ans = self.bridge.ask_question(run_id, question, ["yes", "no"])
            self._check_cancelled(run_id)
            return ans if ans is not None else ""

        def _preflight_choose(name: str, candidates: list[tuple[str, str]]) -> Optional[str]:
            self._check_cancelled(run_id)
            pool = candidates if candidates else list(self.address_book.items())
            if not pool:
                return None
            options = [f"{label} ({addr})" for label, addr in pool]
            opt_map = {f"{label} ({addr})": label for label, addr in pool}
            prompt_text = (
                f"Select contact for {name!r}:" if candidates else f"No match for {name!r}; choose a contact:"
            )
            picked = self.bridge.ask_question(run_id, prompt_text, options)
            self._check_cancelled(run_id)
            return opt_map.get(picked) if picked is not None else None

        def _approve_noop(node: Node, summary: dict[str, Any], sign_request: SignRequest) -> bool:
            return True

        def _with_rpc_card_line(sr: SignRequest) -> SignRequest:
            if not rpc_card_line:
                return sr
            copied = sr.model_copy(deep=True)
            summary_obj = copied.display.get("summary")
            if isinstance(summary_obj, dict):
                lines = summary_obj.get("lines")
                if isinstance(lines, list):
                    if rpc_card_line not in lines:
                        lines.append(rpc_card_line)
                else:
                    summary_obj["lines"] = [rpc_card_line]
            else:
                copied.display["rpc_verification"] = rpc_card_line
            return copied

        def _submit(step_id: str, sign_request: SignRequest) -> dict[str, Any]:
            self._check_cancelled(run_id)
            receipt = self.bridge.submit(run_id, step_id, _with_rpc_card_line(sign_request))
            self._check_cancelled(run_id)
            st = receipt.get("status") if isinstance(receipt, dict) else "error"
            if st == "success":
                self.bridge.send_status(
                    run_id,
                    "running",
                    {"id": step_id, "status": "submitted", "output": {"hash": receipt.get("hash"), "status": st}},
                )
            else:
                err_msg = receipt.get("error") if isinstance(receipt, dict) else None
                if err_msg:
                    log.warning(
                        "Run %s step %s submit status=%s error=%s",
                        run_id,
                        step_id,
                        st,
                        _scrub(str(err_msg), self._secret_values),
                    )
                status_text = str(st or "error")
                self.bridge.send_status(
                    run_id,
                    "running",
                    {"id": step_id, "status": status_text, "error": f"status={status_text}"},
                )
            return receipt

        def _on_runtime_warning(code: str) -> None:
            if code and code not in emitted_warnings:
                emitted_warnings.add(code)
                log.warning("Run %s warning: %s", run_id, code)
                self.bridge.send_status(run_id, "running", {"warnings": [code]})

        pending_extract_purpose: list[Optional[str]] = [None]
        active_extract_purpose: list[Optional[str]] = [None]
        raw_extractor_llm = selected_cloud_llm if reader == "cloud" else selected_local_llm
        recorded_extractor_llm = _RecordedLlm(
            raw_extractor_llm,
            recorder=recorder,
            url=selected_cloud_url if reader == "cloud" else selected_local_url,
            is_local=False if reader == "cloud" else selected_local_is_local,
            get_purpose=lambda: active_extract_purpose[0] or "reading a document",
        )
        inner_extract_cb = self._extractor_factory(recorded_extractor_llm)

        def _recorded_extract(*args: Any, **kwargs: Any) -> Any:
            purpose = pending_extract_purpose[0] or "reading a document"
            pending_extract_purpose[0] = None
            active_extract_purpose[0] = purpose
            try:
                return inner_extract_cb(*args, **kwargs)
            finally:
                active_extract_purpose[0] = None

        if self._fetch_url is None:
            fetch_url_cb = None
        else:
            def _recorded_fetch_url(url: str) -> str:
                recorder.record_web_page(url=url)
                pending_extract_purpose[0] = "reading a web page"
                return self._fetch_url(url)
            fetch_url_cb = _recorded_fetch_url

        if self._search is None:
            search_cb = None
        else:
            search_endpoint = _search_endpoint_url(self._search)

            def _recorded_search(query: str) -> str:
                recorder.record_search(url=search_endpoint, query=query)
                pending_extract_purpose[0] = "reading a web page"
                return self._search(query)
            search_cb = _recorded_search

        effective_exchange_router: Optional[str] = None
        if selected_exchange_opt is not None:
            if (
                selected_exchange_opt.chain_id is None
                and selected_exchange_opt.id == "uniswap_v2"
                and prompt.chain_id not in (1, 31337)
            ):
                effective_exchange_router = default_spenders_for_chain(prompt.chain_id).get("uniswap_v2_router")
            else:
                effective_exchange_router = selected_exchange_opt.router

        ctx = ToolContext(
            rpc=rpc,
            chain_id=prompt.chain_id,
            account=account,
            tokens=default_token_list(),
            address_book=self.address_book,
            ask_user=_ask_user,
            run_id=run_id,
            policy=self.policy,
            attachments=tagged_attachments,
            attachment_names=tagged_attachment_names,
            extract=_recorded_extract,
            fetch_url=fetch_url_cb,
            search=search_cb,
            config={
                "auto_approver": self._auto_approver,
                "_injection_classifier": self._injection_classifier,
                "_screening_warn": _on_runtime_warning,
                "_masked_prompt": str(getattr(tagged, "text", "") or ""),
                "exchange_id": selected_exchange_opt.id if selected_exchange_opt is not None else None,
                "exchange_label": selected_exchange_opt.label if selected_exchange_opt is not None else None,
                "exchange_router": effective_exchange_router,
            },
        )
        def _show_preview(
            step_node: Node,
            summary: dict[str, Any],
            sign_request: SignRequest,
            extra: dict[str, Any],
        ) -> None:
            self._check_cancelled(run_id)
            step_num = int(extra.get("step", 0))
            step_id = str(extra.get("step_id") or step_node.id)
            send_card = getattr(self.bridge, "send_preview_card", None)
            if callable(send_card):
                send_card(run_id, step_id, _with_rpc_card_line(sign_request), step_num)
            self._check_cancelled(run_id)

        report = run_dag(
            plan_res.nodes,
            plan_res.entries,
            ctx,
            approve=_approve_noop,
            submit=_submit,
            choose=_preflight_choose,
            verify_receipt=True,
            check=("static_checks" not in self._protections_off),
            preview=preview_run,
            show_preview=_show_preview if preview_run else None,
            policy_verify=("policy_verify" not in self._protections_off),
            masked_prompt=str(getattr(tagged, "text", "") or ""),
            search_name_consent=search_name_nodes,
            ask_before_every=ask_before_every_run,
        )
        self._check_cancelled(run_id)
        if preview_run and not (report.cancelled or report.errors) and report.preview_totals:
            send_totals = getattr(self.bridge, "send_preview_totals", None)
            if callable(send_totals):
                send_totals(run_id, report.preview_totals)
        node_sources = _node_output_sources(plan_res.nodes, plan_res.entries)
        self._emit_report_nodes(run_id, report, node_sources=node_sources, tool_by_id=tool_by_id)

        if report.cancelled or report.errors:
            if report.errors:
                first = report.errors[0]
                raise ModuleError(
                    str(first.get("module", MOD)),
                    str(first.get("code", "run_cancelled")),
                    str(first.get("message", "run cancelled")),
                    first.get("details") if isinstance(first.get("details"), dict) else None,
                )
            raise _err(report.cancel_reason or "run_cancelled", "run cancelled", run_id=run_id)

        self._log_egress_summary(run_id, "done", recorder)
        self.bridge.send_status(
            run_id,
            "done",
            self._build_done_detail(
                run_id,
                plan_res.nodes,
                report,
                node_sources=node_sources,
                recorder=recorder,
            ),
        )

    def run_forever(self) -> None:
        """Process incoming prompts one at a time until stopped."""
        try:
            while True:
                try:
                    self.run_once()
                except ModuleError as exc:
                    if exc.module == "bridge" and exc.code == "stopped":
                        break
                    raise
        finally:
            self.stop()
