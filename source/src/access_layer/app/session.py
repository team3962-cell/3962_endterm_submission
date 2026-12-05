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
    - cloud_unconfigured: complexity is at least cloud_threshold, but no cloud model is configured.
    - clarification_timeout: user did not answer a clarification question in time.
    - bad_clarification: clarification answer was empty, over 500 characters, or contained paste marks/wrapper tags.
    - still_unclear: request remained ambiguous after MAX_CLARIFICATION_ROUNDS (5) clarification questions.
    - search_name_declined: user declined or did not answer a websearch contact-name consent prompt.
    - stopped: user abandoned the active run via stop message.
    - wallet_changed: wallet account or chain_id changed during an active run.
    - run_cancelled: run cancelled without a detailed error record.
    - internal_error: unexpected non-ModuleError exception during a run.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
import hashlib
import hmac
import inspect
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time
from typing import Any, Callable, Optional, Sequence, Union
import unicodedata
from urllib.parse import urlsplit
import uuid

from .. import screening
from ..core import HttpRpcClient, ModuleError, PolicyConfig, RpcClient, SignRequest, ToolContext, default_token_list
from ..core import file_overlay
from ..core.abi import check_address
from ..core.ens import ENS_RE as _ENS_RE
from ..core.tokens import (
    BUILTIN_TOKEN_NAMES,
    KNOWN_CHAINS,
    MAINNET_CHAIN_ID,
    MAX_CUSTOM_TOKENS_PER_CHAIN,
    Token,
    builtin_tokens,
    chain_name,
    clean_token_name,
    custom_tokens as get_custom_tokens,
    DEFAULT_LISTED_SYMBOLS,
    decode_abi_string_or_bytes32,
    is_builtin_listed,
    listed_builtins as get_listed_builtins,
    set_listed_builtins,
    decode_abi_uint8_decimals,
    format_amount,
    set_custom_tokens,
    to_checksum_address,
    validate_token_decimals,
    validate_token_symbol,
)
from ..dag import Node, RunReport, check_dag, parse_call, run_dag
from ..front import (
    Attachment,
    TaggedRequest,
    build_clarification_question,
    complexity as compute_complexity,
    default_temperature,
    make_extractor,
    make_llm,
    observe_llm_calls,
    strip_request_chars,
    suppress_llm_observer,
)
from ..front.ens_lookup import resolve_tagged_ens
from ..front.llm import SAMPLING_LIMITS, check_reasoning_effort, check_sampling, check_temperature
from ..net import transport as net_transport
from .model_catalog import PROVIDER_ENDPOINTS, PROVIDER_HOSTS, list_oa_models, list_provider_models
from .model_directory import documented_models, effort_levels
from .app_info import (
    APP_INFO_ID,
    APP_INFO_NAME,
    HELP_SECTION_GUIDANCE,
    MANIFEST_LINE,
    AppInfoInputs,
    build_app_info,
    build_app_info_slots,
    build_static_app_info,
    caps_view,
)
from ..policy import AutoApprover, check_plan_against_request
from ..runner import (
    check_rpc_chain_id,
    load_address_book_file,
    load_policy_file,
    validate_local_rpc_url,
)
from ..tools import PERMIT_DEADLINE_SECONDS, TOOLS
from ..tools.base import UNISWAP_V2_ROUTER, default_spenders_for_chain, mentions_permit2
from .blocklist import parse_blocklist
from ..visibility import PageLine, PdfRejected, PdfTooManyPages, pdf_visible_text
from ..visibility import ocr
from ..webfetch import SEARCH_PROVIDERS, SearXNGProvider, TavilyProvider, make_fetcher
from .display_names import (
    DisplayNames,
    format_chain_name,
    format_host_name,
    format_spender_key,
    format_timestamp,
    friendly_error_message,
)
from .egress import EgressRecorder, extract_host
from .helios import HELIOS_ENGINES, HeliosManager, HeliosSettings, check_helios, HeliosWaitCancelled
from ..core.approval_record import RECORD_FILENAME as APPROVAL_RECORD_FILENAME, ApprovalRecord
from .messages import build_messages
from .run_record import RunLogCapture, RunTracking, finalize_and_save_run_record
from . import secrets_store
from .pin_attempts import ATTEMPTS_FILENAME, PinAttemptLimiter
from .settings_vault import SettingsVault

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
        "search_options",
        "search_default",
        "cloud_threshold",
        "cloud_planner_ask",
        "planner_mode",
        "receipt_source",
        "network",
        "allow_remote_extractor",
        "helios",
        "ask_before_every_signing",
        "run_record_dir",
        "address_books",
        "blocklist",
        "custom_tokens",
        "listed_tokens",
        "cloud_model_default",
        "page_defaults",
    }
)
# Composer switches remembered between sessions (settings "page_defaults"); the pickers' choices are
# remembered in rpc_default / model_default / cloud_model_default / exchange_default / search_default.
PAGE_DEFAULT_SWITCHES = ("rpc_verify", "preview")
# Who reads documents and web pages (the composer's reader), also kept in "page_defaults".
PAGE_DEFAULT_READERS = ("local", "cloud")
# The browser wallet chosen in Settings: the id it announces to the page (EIP-6963 rdns, e.g. io.rabby).
_PAGE_WALLET_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_SETTINGS_KEYS = _REQUIRED_SETTINGS_KEYS | _OPTIONAL_SETTINGS_KEYS
_CUSTOM_TOKEN_ENTRY_KEYS = frozenset({"address", "symbol", "decimals", "name"})
_ERC20_SEL_SYMBOL = "0x95d89b41"
_ERC20_SEL_NAME = "0x06fdde03"
_ERC20_SEL_DECIMALS = "0x313ce567"
_LLM_KEYS = frozenset({"base_url", "model", "api_key_env", "timeout_seconds"})
# Default time limit for a whole cloud or OA chat model reply. Since FL-154 the limit covers the whole
# reply, not each wait for data; planner bench v3 saw Flash turns of up to 23.3k output tokens (mostly
# thinking), about two minutes, and Tor adds to that. Local models keep 180 s.
CLOUD_TIMEOUT_SECONDS = 300
_RPC_OPTION_KEYS = frozenset({"id", "label", "url", "chain_id", "kind", "api_key_env", "helios", "tor", "_note"})
_EXCHANGE_OPTION_KEYS = frozenset({"id", "label", "router", "chain_id", "verified", "_note"})
_SEARCH_OPTION_KEYS = frozenset({"id", "label", "kind", "url", "api_key_env", "_note"})
_HELIOS_KEYS = frozenset(
    {"binary", "consensus_rpc", "checkpoint", "port", "sync_timeout_seconds", "allow_http", "engine", "node", "_note"}
)
_SAMPLING_KEYS = ("temperature", "top_p", "max_tokens", "repeat_penalty")
_MODEL_OPTION_KEYS = frozenset(
    {"id", "label", "kind", "base_url", "model", "api_key_env", "timeout_seconds", "tickets_env", "tor", "_note", "reasoning_effort", *_SAMPLING_KEYS}
)

# Cloud providers the page can add. All speak the OpenAI chat-completions format; each keeps its key
# in its own environment variable so adding one never overwrites another. Model ids are defaults the
# user can change on the page.
CLOUD_PROVIDERS: dict[str, dict[str, str]] = {
    "gemini": {
        "label": "Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-flash-latest",
        "api_key_env": "ACCESS_LAYER_LLM_API_KEY",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-5.4-mini",
        "api_key_env": "ACCESS_LAYER_OPENAI_API_KEY",
    },
    "xai": {
        "label": "Grok (xAI)",
        "base_url": "https://api.x.ai/v1",
        "model": "grok-4.3",
        "api_key_env": "ACCESS_LAYER_XAI_API_KEY",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-opus-5-5",
        "api_key_env": "ACCESS_LAYER_ANTHROPIC_API_KEY",
    },
}
_PROPS_TIMEOUT_SECONDS = 1.5


_PROOF_ERROR_MARKERS = (
    "proof window",
    "witness root",
    "historical state",
    "missing trie node",
    "header not found",
)


_SUMMARY_ADDR_RE = re.compile(r"(?<![0-9a-fA-F])0x[0-9a-fA-F]{40}(?![0-9a-fA-F])")
_SUMMARY_BRACKET_RE = re.compile(r"\s*\[([^\]]+)\]")
_SUMMARY_TRUST_BADGES = frozenset({"UNTRUSTED", "CALCULATED"})  # policy/summaries.py badges
_SUMMARY_UNIX_RE = re.compile(r"^(Expiration|Deadline):\s*(\d{9,12})(.*)$")
_SUMMARY_CHAIN_RE = re.compile(r"^Chain ID:\s*(\d+)\s*$")
_SUMMARY_PARTY_PREFIXES = ("Recipient:", "From:", "To:", "Spender:", "Router:")


def _enrich_text_addresses(text: str, dn: DisplayNames) -> str:
    """Place known display names next to standalone 0x addresses in signing card text.

    Safety rule: always keep the full address visible; never replace an address with a name alone.
    """
    if not isinstance(text, str) or "0x" not in text:
        return text

    def _repl(m: re.Match[str]) -> str:
        addr = m.group(0)
        name = dn.lookup_name(addr)
        if not name:
            return addr
        # Avoid double-labelling when the text already has "<Name> (0x...)" right before this address.
        before = text[: m.start()]
        if before.rstrip().endswith(f"{name} (") or before.rstrip().endswith(f"{name}("):
            return addr
        return f"{name} ({addr})"

    return _SUMMARY_ADDR_RE.sub(_repl, text)


def _enrich_summary_lines(lines: list[Any], dn: DisplayNames) -> list[Any]:
    """Label addresses, spenders, chain IDs, and unix timestamps on approval/preview cards.

    Safety rule: never remove an address from a signing card; always show the name NEXT TO it.
    """
    out: list[Any] = []
    for item in lines:
        if not isinstance(item, str):
            out.append(item)
            continue
        line = item
        m_chain = _SUMMARY_CHAIN_RE.fullmatch(line.strip())
        if m_chain:
            cid = int(m_chain.group(1))
            out.append(f"Network: {format_chain_name(cid)} (Chain ID: {cid})")
            continue
        m_unix = _SUMMARY_UNIX_RE.fullmatch(line.strip())
        if m_unix:
            label, ts_str, rest = m_unix.group(1), m_unix.group(2), m_unix.group(3)
            out.append(f"{label}: {format_timestamp(int(ts_str))} ({ts_str}){rest}")
            continue
        if any(line.startswith(p) for p in _SUMMARY_PARTY_PREFIXES):
            key, val = line.split(":", 1)
            val_s = val.strip()
            addr_m = _SUMMARY_ADDR_RE.search(val_s)
            if addr_m:
                addr = addr_m.group(0)
                name = dn.lookup_name(addr)
                if name is None:
                    bm = _SUMMARY_BRACKET_RE.search(val_s)
                    if bm and bm.group(1).strip().upper() not in _SUMMARY_TRUST_BADGES:
                        name = format_spender_key(bm.group(1).strip())
                # Drop a spender-key bracket (now shown as the name) but keep trust badges such as
                # [UNTRUSTED]: they are never a name and must stay on the line.
                cleaned_val = _SUMMARY_BRACKET_RE.sub(
                    lambda m: m.group(0) if m.group(1).strip().upper() in _SUMMARY_TRUST_BADGES else "", val_s
                ).strip()
                if name and cleaned_val.startswith(addr):
                    # Preserve full address and any trailing provenance/notes, just add friendly name next to it.
                    rest = cleaned_val[len(addr):]
                    out.append(f"{key}: {name} ({addr}){rest}")
                    continue
            out.append(line)
            continue
        out.append(line)
    return out


class _HeliosProofErrors:
    """RPC client wrapper: explain Helios failures caused by a node that cannot serve recent proofs."""

    def __init__(self, inner: RpcClient, label: str) -> None:
        self._inner = inner
        self._label = label
        self.url = getattr(inner, "url", None)

    def call(self, method: str, params: list[Any]) -> Any:
        try:
            return self._inner.call(method, params)
        except ModuleError as exc:
            text = str(exc.message).lower()
            if "out of sync" in text:
                raise _err(
                    "helios_out_of_sync",
                    (
                        "Helios fell behind the chain: the consensus server's updates came in late, so Helios "
                        f"would not vouch for {self._label}'s data ({exc.message}). It usually catches up within a "
                        "minute: try again shortly, or untick Verify with Helios."
                    ),
                    method=method,
                ) from exc
            if any(m in text for m in _PROOF_ERROR_MARKERS):
                raise _err(
                    "helios_rpc_no_proofs",
                    (
                        f"Helios could not verify {self._label}: the node does not serve eth_getProof for the "
                        f"blocks Helios checks ({exc.message}). Choose a node that keeps recent state, such as "
                        "PublicNode, or untick Verify with Helios."
                    ),
                    method=method,
                ) from exc
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _get_api_key(env_name: str) -> Optional[str]:
    """Read an API key: shell environment variable wins, then OS keystore."""
    val = os.environ.get(env_name, "").strip()
    if val:
        return val
    ks_val = secrets_store.get(env_name)
    if ks_val:
        stripped = ks_val.strip()
        if stripped:
            return stripped
    return None


# OA chat was called "zkAPI" before 4 Dec 2026. The old names are still read, so saved settings, .env
# files and paid ticket files keep working.
OA_TICKETS_ENV = "OA_TICKETS_FILE"
# Model kinds answered by a cloud provider. "oa" (OA chat) is the anonymous one: it buys a short-lived
# OpenRouter key with Open Anonymity tickets.
CLOUD_KINDS = ("cloud", "oa")
OA_PROVIDER_NAME = "Open Anonymity (OA chat)"
LEGACY_TICKETS_ENV = "ZKAPI_TICKETS_FILE"
OA_TICKETS_FILENAME = ".oa_tickets.json"
LEGACY_TICKETS_FILENAME = ".zkapi_tickets.json"


def _default_tickets_path(base_dir: Path) -> Path:
    """The tickets file in ``base_dir``: the old-named one if only that exists."""
    new, old = base_dir / OA_TICKETS_FILENAME, base_dir / LEGACY_TICKETS_FILENAME
    return old if old.is_file() and not new.exists() else new


def _collect_settings_secret_envs(settings_path: Path) -> tuple[set[str], set[str]]:
    """Return (api_key_env_names, tickets_env_names) referenced in ``settings_path``."""
    api_envs: set[str] = set()
    ticket_envs: set[str] = {OA_TICKETS_ENV, LEGACY_TICKETS_ENV}
    if not file_overlay.exists(settings_path):  # the vault's copy counts once it is open
        return api_envs, ticket_envs
    try:
        data = json.loads(file_overlay.read_text(settings_path))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return api_envs, ticket_envs
    if not isinstance(data, dict):
        return api_envs, ticket_envs
    for key in ("llm", "cloud_llm"):
        block = data.get(key)
        if isinstance(block, dict):
            ev = block.get("api_key_env")
            if isinstance(ev, str) and _ENV_NAME_RE.fullmatch(ev.strip()):
                api_envs.add(ev.strip())
    for list_key in ("model_options", "rpc_options", "search_options"):
        items = data.get(list_key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            ev = item.get("api_key_env")
            if isinstance(ev, str) and _ENV_NAME_RE.fullmatch(ev.strip()):
                api_envs.add(ev.strip())
            tv = item.get("tickets_env")
            if isinstance(tv, str) and _ENV_NAME_RE.fullmatch(tv.strip()):
                ticket_envs.add(tv.strip())
    return api_envs, ticket_envs


def migrate_secrets_on_start(settings_path: Path, env_path: Path) -> dict[str, Any]:
    """Migrate plain-file secrets (.env, .pin.key, plain OA chat tickets) to the OS keystore.

    Every item is copied and read back to confirm before the old copy is removed or replaced.
    Does nothing (and logs the fallback notice once) when no system keystore is available.
    """
    result: dict[str, Any] = {"env": [], "pin": False, "tickets": []}
    if not secrets_store.available():
        return result

    settings_api_envs, ticket_envs = _collect_settings_secret_envs(settings_path)
    secret_names = set(secrets_store.KNOWN_API_KEY_ENVS) | {_PIN_ENV_NAME} | settings_api_envs
    result["env"] = secrets_store.migrate_env_file(env_path, secret_names)

    pin_key_path = env_path.parent / _PIN_KEY_FILENAME
    result["pin"] = secrets_store.migrate_pin_file(pin_key_path, _is_valid_pin_hash) is not None

    env_values: dict[str, str] = {}
    try:
        env_values = AppSession._read_env_file(env_path)
    except (OSError, UnicodeError):
        pass

    candidate_tickets: list[Path] = []
    for t_env in sorted(ticket_envs):
        raw_path = (os.environ.get(t_env) or env_values.get(t_env) or "").strip()
        if raw_path:
            candidate_tickets.append(Path(raw_path))
    default_tickets = _default_tickets_path(env_path.parent)
    if default_tickets.is_file():
        candidate_tickets.append(default_tickets)

    seen_ticket_paths: set[Path] = set()
    migrated_tickets: list[str] = []
    from . import oa_tickets

    for t_path in candidate_tickets:
        try:
            resolved = t_path.resolve()
        except OSError:
            resolved = t_path
        if resolved in seen_ticket_paths:
            continue
        seen_ticket_paths.add(resolved)
        if t_path.is_file() and secrets_store.migrate_ticket_file(t_path):
            migrated_tickets.append(str(t_path))
        pending = oa_tickets.pending_path_for(t_path)
        if pending.is_file() and secrets_store.migrate_ticket_file(pending):
            migrated_tickets.append(str(pending))
    result["tickets"] = migrated_tickets
    return result


def load_env_file(path: Path) -> list[str]:
    """Put the .env names that are not set yet into os.environ; return the names loaded (never values).

    Reading order: a variable already set in the shell wins, then the system keystore, then .env.
    Keys for RPC nodes (ANKR_API_KEY, DRPC_API_KEY), cloud models and search providers are loaded
    here so headless / .env setups keep working without `set -a && source .env`.
    """
    loaded: list[str] = []
    try:
        values = AppSession._read_env_file(path)
    except (OSError, UnicodeError):
        log.warning("Could not read env file %s", path)
        return loaded
    for name, value in values.items():
        if value and not os.environ.get(name) and not secrets_store.get(name):
            os.environ[name] = value
            loaded.append(name)
    old_tickets = os.environ.get(LEGACY_TICKETS_ENV) or values.get(LEGACY_TICKETS_ENV)
    if old_tickets and not os.environ.get(OA_TICKETS_ENV):  # .env written before the rename
        os.environ[OA_TICKETS_ENV] = old_tickets
        loaded.append(OA_TICKETS_ENV)
    return loaded


def _with_app_info(tagged: "TaggedRequest", text: str) -> "TaggedRequest":
    """Add the app info document as <doc_0> and tell the planner it exists (one manifest line)."""
    if not text or APP_INFO_ID in tagged.attachments:
        return tagged
    return tagged.model_copy(
        update={
            "text": f"{tagged.text}\n{MANIFEST_LINE}",
            "attachments": {APP_INFO_ID: text, **tagged.attachments},
            "attachment_names": {APP_INFO_ID: APP_INFO_NAME, **tagged.attachment_names},
        }
    )


def _host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
_TEXT_DOC_MIMES = frozenset({"text/plain", "text/csv"})
_EXTRACTOR_TOOLS = frozenset({"websearch", "doc_search", "product_info"})
MAX_CLARIFICATION_ROUNDS = 5
# Planner mode (settings "planner_mode"): "local" plans on the local model and uses the cloud model
# only when the complexity score reaches cloud_threshold; "cloud" plans every request in the cloud.
PLANNER_MODES = ("local", "cloud")
# Where the page watches a sent transaction until it is mined (settings "receipt_source"):
# "wallet" = the wallet's own provider (MetaMask's node), "public" = the network's public RPC.
RECEIPT_SOURCES = ("wallet", "public")
# FIX44/FIX47: the question asked when a host doesn't work over Tor (net.transport); the answer covers this prompt.
OWN_IP_YES = "Use my IP for this prompt"
OWN_IP_NO = "No, skip"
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
        "ticket",
        "tickets",
        "tickets_file",
        "ticket_file",
    }
)
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MODEL_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_DEFAULT_CLOUD_ENV = "ACCESS_LAYER_LLM_API_KEY"
_PIN_ENV_NAME = "KIBO_PIN_HASH"
_PIN_KEY_FILENAME = ".pin.key"
_PIN_RE = re.compile(r"^[0-9]{6}$")
_PIN_PBKDF2_ITERATIONS = 200_000
# Wrong-PIN limits (5th wrong PIN locks 30 s, then doubling up to 1 h) live in app/pin_attempts.py.


def _format_wait(seconds: int) -> str:
    """"45s", "2 min", "1 min 30s": how long the PIN stays locked."""
    if seconds < 60:
        return f"{seconds}s"
    mins, secs = divmod(seconds, 60)
    return f"{mins} min" if secs == 0 else f"{mins} min {secs}s"


def _pin_wait_message(seconds: int, *, tampered: bool) -> str:
    if tampered:
        return (
            "The record of wrong pincode attempts was changed or removed, so the pincode is locked. "
            f"Try again in {_format_wait(seconds)}."
        )
    return f"Too many incorrect attempts. Try again in {_format_wait(seconds)}."
ALLOWED_PROTECTIONS_OFF = frozenset(
    {
        "static_checks",
        "policy_verify",
        "plan_request_check",
        "injection_screening",
        "secret_screening",
        "origin_rules",
        "visibility_filter",
    }
)


def _err(code: str, message: str, **details: Any) -> ModuleError:
    return ModuleError(MOD, code, message, details)


def _ask_without_timeout(fn: Any, *args: Any) -> Any:
    """Invoke a bridge question/text callback with `timeout=None` when supported."""
    try:
        if "timeout" in inspect.signature(fn).parameters:
            return fn(*args, timeout=None)
    except (TypeError, ValueError):
        pass
    return fn(*args)


def _hash_pin(pin: str, *, iterations: int = _PIN_PBKDF2_ITERATIONS) -> str:
    salt_hex = secrets.token_hex(16)
    digest_hex = hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("ascii"),
        bytes.fromhex(salt_hex),
        iterations,
    ).hex()
    return f"pbkdf2_sha256:{iterations}:{salt_hex}:{digest_hex}"


def _parse_pin_hash(stored: str) -> Optional[tuple[int, bytes, str]]:
    if not isinstance(stored, str):
        return None
    parts = stored.strip().split(":")
    if len(parts) != 4:
        return None
    scheme, iter_s, salt_hex, digest_hex = parts
    if scheme != "pbkdf2_sha256" or not iter_s.isdigit():
        return None
    iterations = int(iter_s)
    if not (10_000 <= iterations <= 2_000_000):
        return None
    if len(digest_hex) != 64 or not all(c in "0123456789abcdef" for c in digest_hex):
        return None
    try:
        salt_bytes = bytes.fromhex(salt_hex)
    except ValueError:
        return None
    if len(salt_bytes) < 16 or salt_bytes.hex() != salt_hex.lower():
        return None
    return iterations, salt_bytes, digest_hex


def _is_valid_pin_hash(stored: str) -> bool:
    return _parse_pin_hash(stored) is not None


def _read_pin_key_file_at(path: Optional[Path]) -> Optional[str]:
    if path is None:
        return None
    try:
        if not path.is_file():
            return None
        raw = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        log.warning("Could not read pin key file %s", path)
        return None
    return raw or None


def _write_pin_key_file_at(path: Optional[Path], hashed: str) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".pin.key.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(hashed.strip() + "\n")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_pin_hash(pin_key_path: Optional[Path]) -> tuple[Optional[str], bool]:
    """(stored PIN hash or None, keystore unreadable?) from the OS keystore, else the .pin.key file."""
    if pin_key_path is not None and secrets_store.available():
        if pin_key_path.is_file():
            secrets_store.migrate_pin_file(pin_key_path, _is_valid_pin_hash)
        ks_hash, read_ok = secrets_store.get_checked(_PIN_ENV_NAME)
        if not read_ok:
            log.warning("System keystore could not be read when loading pincode hash")
            return None, True
        cleaned = ks_hash.strip() if isinstance(ks_hash, str) else ""
        if cleaned and _is_valid_pin_hash(cleaned):
            return cleaned, False
    key_file_hash = _read_pin_key_file_at(pin_key_path)
    cleaned_file = key_file_hash.strip() if isinstance(key_file_hash, str) else ""
    if cleaned_file and _is_valid_pin_hash(cleaned_file):
        return cleaned_file, False
    return None, False


def save_pin_hash(pin_key_path: Optional[Path], hashed: str, *, strict: bool = False) -> None:
    """Store the PIN hash in the OS keystore (read back to confirm), else the owner-only .pin.key file.

    ``strict``: a keystore that is there but refuses the write is an error (OSError), not a quiet
    fall-back to .pin.key. The next start reads the keystore first, so a hash left only in the file
    would lose to the old one (T-H15).
    """
    if pin_key_path is None:
        return
    cleaned = hashed.strip()
    if secrets_store.available():
        if secrets_store.set(_PIN_ENV_NAME, cleaned) and secrets_store.get(_PIN_ENV_NAME) == cleaned:
            return
        if strict:
            raise OSError("the system keystore did not accept the new password")
    _write_pin_key_file_at(pin_key_path, cleaned)


def _verify_pin_hash(pin: str, stored: str) -> bool:
    if not isinstance(pin, str) or _PIN_RE.fullmatch(pin) is None:
        return False
    parsed = _parse_pin_hash(stored)
    if parsed is None:
        return False
    iterations, salt_bytes, digest_hex = parsed
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("ascii"),
        salt_bytes,
        iterations,
    ).hex()
    return hmac.compare_digest(derived, digest_hex)


# Above this the page shows a warning (and the log notes it); there is no limit (4 Dec 2026).
_LONG_PERMIT_EXPIRY_SECONDS = 86400


def _validate_policy_deadline(policy: PolicyConfig) -> None:
    """The expiry the tools use must fit inside the window the policy check allows."""
    expiry = getattr(policy, "permit_expiry_seconds", PERMIT_DEADLINE_SECONDS)
    if policy.max_permit_deadline_seconds < expiry:
        raise _err(
            "bad_settings",
            (
                f"policy.max_permit_deadline_seconds ({policy.max_permit_deadline_seconds}) "
                f"must be >= policy.permit_expiry_seconds ({expiry})"
            ),
            max_permit_deadline_seconds=policy.max_permit_deadline_seconds,
            permit_deadline_seconds=expiry,
        )


def _scrub(text: str, secrets: tuple[str, ...], *, scan_secrets: bool = True) -> str:
    from ..screening import secret_scanner

    out = text
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    if scan_secrets:
        try:
            out = secret_scanner.scan_and_redact(out, "[REDACTED:{kind}]").clean_text
        except Exception:  # noqa: BLE001
            pass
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


def _page_node_output(output: Any) -> Any:
    """Hide a wallet's raw error string on a live graph update.

    The log still records it. The page gets the later scrubbed failure message.
    """
    if isinstance(output, dict) and "status" in output and "error" in output:
        safe = dict(output)
        safe.pop("error", None)
        return safe
    return output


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
    # FIX64/FIX65/FIX66: rendered OCR metadata. Standard-font PDF lines are checked by glyph
    # cmap without OCR; unverifiable lines use lazy line-crop OCR at doc_search time; scanned
    # pages, large images inside text pages (>=10% area), and image uploads are OCR'd at upload.
    rendered_text: Optional[str]
    rendered_complete: bool
    from_image: bool
    pdf_bytes: Optional[bytes]
    page_lines: tuple[tuple[str, ...], ...]
    page_line_info: tuple[tuple[PageLine, ...], ...]
    from_image_pages: frozenset[int]
    page_ocr: dict[int, ocr.RenderedPage]

    def __new__(
        cls,
        text: str,
        *,
        hidden_count: int = 0,
        unresolved_count: int = 0,
        flags: tuple[str, ...] = (),
        rendered_text: Optional[str] = None,
        rendered_complete: bool = True,
        from_image: bool = False,
        pdf_bytes: Optional[bytes] = None,
        page_lines: tuple[tuple[str, ...], ...] = (),
        page_line_info: tuple[tuple[PageLine, ...], ...] = (),
        from_image_pages: frozenset[int] = frozenset(),
        page_ocr: Optional[dict[int, ocr.RenderedPage]] = None,
    ) -> _PdfVisibleText:
        obj = super().__new__(cls, text)
        obj.hidden_count = hidden_count
        obj.unresolved_count = unresolved_count
        obj.flags = flags
        obj.rendered_text = rendered_text
        obj.rendered_complete = rendered_complete
        obj.from_image = from_image
        obj.pdf_bytes = pdf_bytes
        obj.page_lines = page_lines
        obj.page_line_info = page_line_info
        obj.from_image_pages = frozenset(from_image_pages)
        obj.page_ocr = dict(page_ocr) if page_ocr else {}
        return obj


def doc_view_for(extracted: Any, *, is_pdf: bool = False) -> dict[str, Any]:
    """Build the in-memory attachment_views entry for doc_search (never logged or sent)."""
    rendered_text = getattr(extracted, "rendered_text", None)
    return {
        "rendered_text": _strip_doc_chars(rendered_text) if isinstance(rendered_text, str) else None,
        "rendered_complete": bool(getattr(extracted, "rendered_complete", True)),
        "from_image": bool(getattr(extracted, "from_image", False)),
        "is_pdf": is_pdf,
        "pdf_bytes": getattr(extracted, "pdf_bytes", None),
        "page_lines": tuple(getattr(extracted, "page_lines", ()) or ()),
        "page_line_info": tuple(getattr(extracted, "page_line_info", ()) or ()),
        "from_image_pages": set(getattr(extracted, "from_image_pages", ()) or ()),
        "page_ocr": dict(getattr(extracted, "page_ocr", None) or {}),
        "crop_ocr": {},
    }


_IMAGE_DOC_MIMES = frozenset({"image/png", "image/jpeg"})


def _image_doc_text(data: bytes) -> _PdfVisibleText:
    """FIX64/FIX65: a PNG/JPEG upload, read by OCR (refused when OCR is not available)."""
    ok, reason = ocr.available()
    if not ok:
        raise _err(
            "image_needs_ocr",
            "Reading an image needs the OCR package (pip install -r source/requirements.txt): " + reason,
        )
    try:
        res = ocr.image_text(bytes(data))
    except ocr.ImageHasTransparency as exc:
        raise _err(
            "image_has_transparency",
            "The image has transparency, so what it shows depends on the background. "
            "Save it with a solid background or type the details yourself.",
        ) from exc
    except Exception as exc:  # noqa: BLE001 - bad or oversized image
        raise _err("image_unreadable", "The image could not be read", exception=type(exc).__name__) from exc
    cleaned = _strip_doc_chars(res.text)
    if not cleaned.strip():
        raise _err("image_no_text", "No readable text was found in the image")
    if res.dropped:
        log.warning("Image OCR dropped %d line(s) a person would not notice: %s", len(res.dropped), ",".join(sorted(set(res.dropped))))
    cleaned_lines = tuple(_strip_doc_chars(ln) for ln in res.lines)
    page_lines = (tuple(ln for ln in cleaned.splitlines() if ln.strip()),)
    page_line_info = (
        tuple(
            PageLine(text=ln, font_class="image", from_image=True, ocr_score=sc)
            for ln, sc in zip(cleaned_lines, res.line_scores)
            if ln.strip()
        ),
    )
    page_ocr = {
        0: ocr.RenderedPage(
            text=cleaned,
            lines=cleaned_lines,
            line_scores=res.line_scores,
            dropped=res.dropped,
        )
    }
    return _PdfVisibleText(
        cleaned,
        hidden_count=len(res.dropped),
        flags=tuple(sorted(set(res.dropped))),
        rendered_text=cleaned,
        rendered_complete=True,
        from_image=True,
        page_lines=page_lines,
        page_line_info=page_line_info,
        from_image_pages=frozenset({0}),
        page_ocr=page_ocr,
    )


def default_doc_text(data: bytes, mime: str, *, visibility_filter: bool = True) -> str:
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
        if not visibility_filter:
            try:
                import pymupdf  # noqa: PLC0415
                with pymupdf.open(stream=bytes(data), filetype="pdf") as doc:
                    extracted = "\n".join(page.get_text() for page in doc)
            except Exception as exc:  # noqa: BLE001
                raise _err(
                    "pdf_unreadable",
                    "PDF document could not be read",
                    exception=type(exc).__name__,
                ) from exc
            cleaned = _strip_doc_chars(extracted)
            if not cleaned.strip():
                raise _err("pdf_no_visible_text", "PDF document contains no visible text")
            return cleaned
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
        # FIX65/FIX66: at upload, OCR only scanned pages and large images (>= 10% of page area)
        # inside text pages. Text-layer lines are verified lazily at doc_search time via glyph
        # check (standard fonts: no OCR) or line-crop OCR (embedded/unverifiable fonts).
        raw_pdf_bytes = bytes(data)
        page_texts = list(pdf_res.page_texts) if pdf_res.page_texts else [pdf_res.text]
        page_line_infos: list[list[PageLine]] = []
        for idx in range(len(page_texts)):
            raw_pls = pdf_res.page_line_info[idx] if idx < len(pdf_res.page_line_info) else ()
            page_line_infos.append([
                PageLine(
                    text=_strip_doc_chars(pl.text),
                    bbox=pl.bbox,
                    font_class=pl.font_class,
                    from_image=pl.from_image,
                    ocr_score=pl.ocr_score,
                    parts=tuple(_strip_doc_chars(p) for p in pl.parts),
                )
                for pl in raw_pls
                if _strip_doc_chars(pl.text).strip()
            ])
        scan_pages = set(pdf_res.scan_pages)
        large_images = pdf_res.large_images
        page_ocr: dict[int, ocr.RenderedPage] = {}
        from_image_pages: set[int] = set()
        ocr_dropped: list[str] = []
        has_large_images = any(
            bool(rects) for pno, rects in enumerate(large_images) if pno not in scan_pages
        )
        if scan_pages or has_large_images:
            ocr_ok, ocr_reason = ocr.available()
            if ocr_ok:
                for pno in sorted(scan_pages):
                    try:
                        rp = ocr.pdf_page_ocr(raw_pdf_bytes, pno)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("PDF scan page %d OCR failed (%s)", pno + 1, type(exc).__name__)
                        continue
                    if rp.text.strip():
                        cleaned_scan = _strip_doc_chars(rp.text)
                        cleaned_lines = tuple(_strip_doc_chars(ln) for ln in rp.lines)
                        if pno < len(page_texts):
                            page_texts[pno] = cleaned_scan
                            page_line_infos[pno] = [
                                PageLine(text=ln, font_class="image", from_image=True, ocr_score=sc)
                                for ln, sc in zip(cleaned_lines, rp.line_scores)
                                if ln.strip()
                            ]
                        from_image_pages.add(pno)
                        page_ocr[pno] = ocr.RenderedPage(
                            text=cleaned_scan,
                            lines=cleaned_lines,
                            line_scores=rp.line_scores,
                            dropped=rp.dropped,
                        )
                        ocr_dropped.extend(rp.dropped)
                for pno, img_rects in enumerate(large_images):
                    if pno in scan_pages or not img_rects or pno >= len(page_texts):
                        continue
                    for img_bbox in img_rects:
                        try:
                            rp = ocr.pdf_region_ocr(raw_pdf_bytes, pno, img_bbox, pad_ratio=0.0)
                        except Exception as exc:  # noqa: BLE001
                            log.warning("PDF page %d image region OCR failed (%s)", pno + 1, type(exc).__name__)
                            continue
                        ocr_dropped.extend(rp.dropped)
                        if not rp.text.strip():
                            continue
                        img_lines = [
                            (_strip_doc_chars(ln), sc)
                            for ln, sc in zip(rp.lines, rp.line_scores)
                            if _strip_doc_chars(ln).strip()
                        ]
                        if not img_lines:
                            continue
                        added_text = "\n".join(ln for ln, _sc in img_lines)
                        page_texts[pno] = (
                            f"{page_texts[pno]}\n{added_text}" if page_texts[pno].strip() else added_text
                        )
                        for ln, sc in img_lines:
                            page_line_infos[pno].append(
                                PageLine(
                                    text=ln,
                                    bbox=img_bbox,
                                    font_class="image",
                                    from_image=True,
                                    ocr_score=sc,
                                )
                            )
            else:
                log.info("PDF image/scan OCR skipped: %s", ocr_reason)

        cleaned_pages = [_strip_doc_chars(pt) for pt in page_texts]
        cleaned = "\n\n".join(pt for pt in cleaned_pages if pt.strip())
        if not cleaned.strip():
            raise _err("pdf_no_visible_text", "PDF document contains no visible text")

        page_lines = tuple(tuple(ln for ln in pt.splitlines() if ln.strip()) for pt in cleaned_pages)
        non_empty_pages = {i for i, pt in enumerate(cleaned_pages) if pt.strip()}
        all_from_image = bool(from_image_pages) and non_empty_pages.issubset(from_image_pages)
        all_scans_read = bool(scan_pages) and scan_pages.issubset(from_image_pages)
        flags = (
            tuple(f for f in pdf_res.flags if f != "image_only_page")
            if all_scans_read
            else tuple(pdf_res.flags)
        ) + tuple(sorted(set(ocr_dropped)))
        unresolved_count = (
            0 if (all_scans_read and set(pdf_res.flags or ()) <= {"image_only_page"}) else pdf_res.unresolved_count
        )
        return _PdfVisibleText(
            cleaned,
            hidden_count=pdf_res.hidden_count + len(ocr_dropped),
            unresolved_count=unresolved_count,
            flags=flags,
            rendered_text=cleaned if all_from_image else None,
            rendered_complete=True,
            from_image=all_from_image,
            pdf_bytes=raw_pdf_bytes,
            page_lines=page_lines,
            page_line_info=tuple(tuple(pls) for pls in page_line_infos),
            from_image_pages=frozenset(from_image_pages),
            page_ocr=page_ocr,
        )
    if base_mime in _IMAGE_DOC_MIMES:
        if not visibility_filter:
            raise _err("image_needs_ocr", "images can only be read with the visibility filter on")
        return _image_doc_text(bytes(data))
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
    # False: the node does not serve eth_getProof for recent blocks, so Helios cannot verify it.
    helios: bool = True
    # False: the host is known not to work over Tor (skip Tor attempts, ask once per prompt).
    tor: bool = True

    def effective_url(self) -> str:
        """Return the RPC URL with any configured API key appended."""
        if not self.api_key:
            return self.url
        if "{api_key}" in self.url:
            return self.url.replace("{api_key}", self.api_key)
        if "{key}" in self.url:
            return self.url.replace("{key}", self.api_key)
        if "<key>" in self.url:
            return self.url.replace("<key>", self.api_key)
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
class SearchOption:
    """Validated search provider option (excluding any API key from repr)."""

    id: str
    label: str
    kind: str
    url: Optional[str] = None
    api_key_env: Optional[str] = None
    api_key: Optional[str] = field(default=None, repr=False)

    @property
    def available(self) -> bool:
        if self.kind == "tavily":
            return bool(self.api_key)
        return True

    @property
    def reason(self) -> Optional[str]:
        if self.kind == "tavily" and not self.api_key:
            return "missing_api_key"
        return None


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
    tickets_env: Optional[str] = None
    # None = provider default (0, or left out for providers that reject 0); see default_temperature.
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    repeat_penalty: Optional[float] = None
    # OpenAI-format reasoning_effort for cloud models (None = the provider's default).
    reasoning_effort: Optional[str] = None
    # False: the host is known not to work over Tor (skip Tor attempts, ask once per prompt).
    tor: bool = True

    def effective_temperature(self) -> Optional[float]:
        if self.temperature is not None:
            return self.temperature
        return default_temperature(self.base_url, self.model)

    def sampling(self) -> dict[str, Any]:
        return {
            k: v
            for k, v in (("top_p", self.top_p), ("max_tokens", self.max_tokens), ("repeat_penalty", self.repeat_penalty))
            if v is not None
        }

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


def _validate_address_book_no_duplicates(
    address_book: dict[str, str],
    *,
    code: str = "bad_settings",
) -> None:
    if not isinstance(address_book, dict):
        raise _err(code, "address_book must be a dict")
    seen: set[str] = set()
    for raw_name in address_book:
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise _err(code, f"address_book key must be a non-empty string, got {raw_name!r}")
        label = raw_name.strip()
        low = label.lower()
        if low in seen:
            raise _err(
                code,
                f"duplicate case-insensitive address_book contact {label!r}",
                name=label,
            )
        seen.add(low)


def _parse_address_book_setup(raw: Any) -> dict[str, str]:
    """Validate an updated address book submitted from the Settings tab."""
    import unicodedata
    from .display_names import SPENDER_KEY_LABELS
    from ..core.tokens import BUILTIN_TOKEN_NAMES

    _validate_address_book_no_duplicates(raw, code="bad_setup")
    reserved: set[str] = {
        "you",
        "your wallet",
        "me",
        "myself",
        "permit2",
        "uniswap",
    }
    for k, v in SPENDER_KEY_LABELS.items():
        reserved.add(k.strip().lower())
        reserved.add(v.strip().lower())
    for sym in BUILTIN_TOKEN_NAMES:
        reserved.add(sym.strip().lower())
    hex_re = re.compile(r"0x[0-9a-fA-F]+", re.IGNORECASE)
    cleaned: dict[str, str] = {}
    seen_nfkc: set[str] = set()
    for raw_name, raw_addr in raw.items():
        name = raw_name.strip()
        if any(ch in name for ch in ("\r", "\n", "\x00")) or len(name) > 40:
            raise _err("bad_setup", "contact name must be a single line up to 40 characters")
        if any(unicodedata.category(ch) in ("Cf", "Cc") for ch in name):
            raise _err("bad_setup", f"contact name {name!r} cannot contain control or invisible characters")
        if name.lower().startswith("0x") or hex_re.search(name):
            raise _err("bad_setup", f"contact name {name!r} cannot contain a 0x hex string")
        if name.lower().endswith(".eth") or _ENS_RE.fullmatch(name):
            raise _err("bad_setup", f"contact name {name!r} cannot be an ENS name")
        norm = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
        if norm in reserved:
            raise _err("bad_setup", f"contact name {name!r} is a reserved label")
        if norm in seen_nfkc:
            raise _err("bad_setup", f"duplicate address_book contact {name!r}", name=name)
        seen_nfkc.add(norm)
        if not isinstance(raw_addr, str) or not raw_addr.strip():
            raise _err("bad_setup", f"address for {name!r} must be a 0x wallet address")
        try:
            addr = check_address(raw_addr.strip())
        except ModuleError as exc:
            raise _err("bad_setup", f"address for {name!r} is not valid: {exc.message}") from exc
        cleaned[name] = addr
    return cleaned


@dataclass(frozen=True)
class AppSettings:
    """Validated application settings loaded from app_settings.json."""

    rpc: str
    address_book: dict[str, str]
    policy: PolicyConfig
    llm: LlmSettings
    # chain id -> its own address book (settings "address_books"); other chains use address_book.
    address_books: dict[int, dict[str, str]] = field(default_factory=dict)
    # Blocklist (settings "blocklist", a list of 0x addresses): a signing step that would pay or give permission
    # to one is stopped before its approval card (dag/executor.py _check_blocklist).
    blocklist: list[str] = field(default_factory=list)
    api_key: Optional[str] = field(default=None, repr=False)
    cloud_llm: Optional[LlmSettings] = None
    cloud_api_key: Optional[str] = field(default=None, repr=False)
    cloud_threshold: int = 5
    cloud_planner_ask: bool = True
    # "local": the local model plans; the cloud model only when the complexity score reaches
    # cloud_threshold. "cloud": the cloud model plans every request, without asking.
    planner_mode: str = "local"
    receipt_source: str = "wallet"
    # FIX44: how outbound requests leave this computer (net.transport); default Tor.
    network: "net_transport.NetworkSettings" = field(default_factory=lambda: net_transport.NetworkSettings())
    allow_remote_extractor: bool = False
    rpc_options: tuple[RpcOption, ...] = ()
    rpc_default: str = "default"
    model_options: tuple[ModelOption, ...] = ()
    model_default: str = "local"
    cloud_model_default: Optional[str] = None
    exchange_options: tuple[ExchangeOption, ...] = ()
    exchange_default: str = "uniswap_v2"
    search_options: tuple[SearchOption, ...] = ()
    search_default: str = "duckduckgo"
    helios: Optional[HeliosSettings] = None
    ask_before_every_signing: bool = False
    all_secrets: tuple[str, ...] = field(default=(), repr=False)
    run_record_dir: Optional[str] = None
    custom_tokens: tuple[Token, ...] = ()
    # chain id -> built-in symbols the user added back (beyond ETH and USDC), settings "listed_tokens".
    listed_tokens: dict[int, frozenset[str]] = field(default_factory=dict)
    # Remembered composer switches (rpc_verify, preview), settings "page_defaults".
    page_defaults: dict[str, Any] = field(default_factory=dict)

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
            f"rpc_default={self.rpc_default!r}, model_default={self.model_default!r})"
        )


def _parse_llm_entry(
    llm_raw: Any,
    field_name: str,
    *,
    allow_missing_key: bool = False,
    default_timeout: Optional[float] = None,
) -> tuple[LlmSettings, Optional[str]]:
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
        api_key = _get_api_key(env_name)

    if not _is_loopback_url(base_url) and api_key is None and not allow_missing_key:
        raise _err(
            "missing_api_key",
            f"API key environment variable {env_name or '<unset>'!r} is not set for non-loopback {field_name} URL",
            api_key_env=env_name or "",
        )

    effective_default = default_timeout if default_timeout is not None else (180 if field_name == "llm" else CLOUD_TIMEOUT_SECONDS)
    timeout_seconds: float = effective_default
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


def _validate_consensus_url(url: Any, field_name: str, allow_http: bool = False) -> str:
    if not isinstance(url, str) or not url.strip():
        raise _err("bad_settings", f"{field_name} must be a non-empty URL")
    cleaned = url.strip()
    try:
        parsed = urlsplit(cleaned)
    except ValueError as exc:
        raise _err("bad_settings", f"{field_name} is not a valid URL") from exc
    scheme = parsed.scheme.lower()
    if allow_http:
        if scheme not in ("https", "http") or not parsed.hostname:
            raise _err("bad_settings", f"{field_name} must use https:// or http://", url=cleaned)
    else:
        if scheme != "https" or not parsed.hostname:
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
                api_key = _get_api_key(env_name)
                if has_default and raw_default == oid_clean and api_key is None:
                    raise _err(
                        "missing_api_key",
                        f"API key environment variable {env_name!r} is not set for default rpc_options[{idx}]. "
                        f"Save it in the system keystore or add {env_name}=<your key> to the .env file next to examples/ and start the app again.",
                        api_key_env=env_name,
                    )

        if raw_kind == "local":
            checked_url = validate_local_rpc_url(url)
        else:
            checked_url = _validate_https_url(url, f"rpc_options[{idx}].url")
        raw_helios = item.get("helios", True)
        if not isinstance(raw_helios, bool):
            raise _err("bad_settings", f"rpc_options[{idx}].helios must be a boolean")
        raw_tor = item.get("tor", True)
        if not isinstance(raw_tor, bool):
            raise _err("bad_settings", f"rpc_options[{idx}].tor must be a boolean")

        options.append(
            RpcOption(
                id=oid_clean,
                label=label.strip(),
                url=checked_url,
                chain_id=chain_id,
                kind=raw_kind,
                api_key_env=env_name,
                api_key=api_key,
                helios=raw_helios,
                tor=raw_tor,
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


def _resolve_exchange_router(
    exchange_opt: Any,
    chain_id: int,
    spender_map: Optional[dict[str, str]] = None,
) -> Optional[str]:
    if exchange_opt is None:
        return None
    if (
        getattr(exchange_opt, "chain_id", None) is None
        and getattr(exchange_opt, "id", None) == "uniswap_v2"
        and chain_id not in (1, 31337)
    ):
        spenders = spender_map if spender_map is not None else default_spenders_for_chain(chain_id)
        return spenders.get("uniswap_v2_router")
    router = getattr(exchange_opt, "router", None)
    return router if isinstance(router, str) else None


def _build_exchange_choices(
    exchange_options: Sequence[Any],
    chain_id: int,
    spender_map: Optional[dict[str, str]] = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Build (name -> router, name -> label) for named exchanges offered by settings on chain_id."""
    spenders = {
        **default_spenders_for_chain(chain_id),
        **{k.lower(): v for k, v in (spender_map or {}).items()},
    }
    opt_by_router: dict[str, tuple[str, str]] = {}
    for opt in exchange_options:
        if not _exchange_matches_chain(getattr(opt, "chain_id", None), chain_id):
            continue
        opt_router = _resolve_exchange_router(opt, chain_id, spender_map=spenders)
        if not opt_router:
            continue
        key = opt_router.strip().lower()
        if key not in opt_by_router:
            opt_label = str(getattr(opt, "label", "") or "").strip()
            opt_by_router[key] = (opt_router.strip(), opt_label)
    choices: dict[str, str] = {}
    labels: dict[str, str] = {}
    for name in ("uniswap", "sushiswap"):
        built_in = spenders.get(name)
        if isinstance(built_in, str) and built_in.strip():
            hit = opt_by_router.get(built_in.strip().lower())
            if hit is not None:
                choices[name] = hit[0]
                if hit[1]:
                    labels[name] = hit[1]
    return choices, labels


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


def _validate_searxng_url(raw_url: Any, label: str) -> str:
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise _err("bad_settings", f"{label} must be a non-empty URL string")
    cleaned = raw_url.strip()
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not host or scheme not in ("http", "https"):
        raise _err("bad_settings", f"{label} must be an http:// or https:// URL with a host")
    if scheme == "http" and host not in _LOOPBACK_HOSTS:
        raise _err(
            "bad_settings",
            f"{label} may use http:// only for loopback hosts (127.0.0.1, localhost, ::1); use https:// otherwise",
        )
    return cleaned.rstrip("/")


def _parse_search_options(
    raw_list: Any,
    raw_default: Any,
    has_default: bool,
) -> tuple[tuple[SearchOption, ...], str]:
    if not isinstance(raw_list, list) or len(raw_list) == 0:
        raise _err("bad_settings", "search_options must be a non-empty list")
    options: list[SearchOption] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            raise _err("bad_settings", f"search_options[{idx}] must be a JSON object")
        extra = set(item) - _SEARCH_OPTION_KEYS
        if extra:
            raise _err(
                "bad_settings",
                f"unknown search_options[{idx}] fields: {sorted(extra)}",
                unknown_fields=sorted(extra),
            )
        oid = item.get("id")
        label = item.get("label")
        kind = item.get("kind")
        if not isinstance(oid, str) or not oid.strip():
            raise _err("bad_settings", f"search_options[{idx}].id must be a non-empty string")
        if not isinstance(label, str) or not label.strip():
            raise _err("bad_settings", f"search_options[{idx}].label must be a non-empty string")
        oid_clean = oid.strip()
        if oid_clean in seen_ids:
            raise _err("bad_settings", f"duplicate search_options id {oid_clean!r}", id=oid_clean)
        seen_ids.add(oid_clean)
        if not isinstance(kind, str) or kind not in ("duckduckgo", "searxng", "tavily"):
            raise _err(
                "bad_settings",
                f"search_options[{idx}].kind must be 'duckduckgo', 'searxng', or 'tavily'",
            )

        checked_url: Optional[str] = None
        env_name: Optional[str] = None
        api_key: Optional[str] = None

        if kind == "searxng":
            if "api_key_env" in item and item["api_key_env"] is not None:
                raise _err("bad_settings", f"search_options[{idx}].api_key_env is not valid for searxng")
            checked_url = _validate_searxng_url(item.get("url"), f"search_options[{idx}].url")
        elif kind == "tavily":
            if "url" in item and item["url"] is not None:
                raise _err("bad_settings", f"search_options[{idx}].url is not valid for tavily")
            raw_env = item.get("api_key_env", "TAVILY_API_KEY")
            if not isinstance(raw_env, str) or not raw_env.strip():
                raise _err("bad_settings", f"search_options[{idx}].api_key_env must be a non-empty string")
            stripped_env = raw_env.strip()
            if not _ENV_NAME_RE.fullmatch(stripped_env):
                raise _err(
                    "key_in_settings_file",
                    f"search_options[{idx}].api_key_env must be an environment variable name, not a secret key",
                )
            env_name = stripped_env
            api_key = _get_api_key(env_name)
        else:
            if "url" in item and item["url"] is not None:
                raise _err("bad_settings", f"search_options[{idx}].url is not valid for duckduckgo")
            if "api_key_env" in item and item["api_key_env"] is not None:
                raise _err("bad_settings", f"search_options[{idx}].api_key_env is not valid for duckduckgo")

        options.append(
            SearchOption(
                id=oid_clean,
                label=label.strip(),
                kind=kind,
                url=checked_url,
                api_key_env=env_name,
                api_key=api_key,
            )
        )

    if has_default:
        if not isinstance(raw_default, str) or not raw_default.strip():
            raise _err("bad_settings", "search_default must be a non-empty string")
        default_id = raw_default.strip()
        if default_id not in seen_ids:
            raise _err(
                "bad_settings",
                f"search_default {default_id!r} does not match any id in search_options",
                search_default=default_id,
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

    # "wasm" (default): the official WebAssembly Helios run by Node, works on Windows too.
    # "native": the helios program (macOS, Linux with glibc 2.38+; no Windows build).
    engine = raw.get("engine", "wasm")
    if engine not in HELIOS_ENGINES:
        raise _err("bad_settings", f"helios.engine must be one of {list(HELIOS_ENGINES)}")
    node = raw.get("node", "node")
    if not isinstance(node, str) or not node.strip():
        raise _err("bad_settings", "helios.node must be a non-empty string")

    raw_allow_http = raw.get("allow_http", False)
    if not isinstance(raw_allow_http, bool):
        raise _err("bad_settings", "helios.allow_http must be a boolean")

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
        consensus_rpc[cid] = _validate_consensus_url(v, f"helios.consensus_rpc[{k!r}]", allow_http=raw_allow_http)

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

    # The WebAssembly Helios took about 135 s for a first Sepolia sync in testing (30 Nov 2026).
    sync_timeout = raw.get("sync_timeout_seconds", 300 if engine == "wasm" else 120)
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
        allow_http=raw_allow_http,
        engine=engine,
        node=node.strip(),
    )


def _extract_ticket_secrets_from_file(path: str | Path) -> list[str]:
    p = Path(path)
    if not p.is_file():
        return []
    try:
        data = secrets_store.read_encrypted_json(p)
    except Exception:
        return []
    secrets: list[str] = []

    def _collect(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("finalized_ticket", "blinded_request", "signed_response") and isinstance(v, str) and v.strip():
                    secrets.append(v.strip())
                else:
                    _collect(v)
        elif isinstance(obj, list):
            for item in obj:
                _collect(item)

    _collect(data)
    return secrets


def _parse_sampling_fields(item: dict[str, Any], where: str) -> dict[str, Any]:
    """Optional temperature / top_p / max_tokens / repeat_penalty on a model option."""
    out: dict[str, Any] = {}
    try:
        if item.get("temperature") is not None:
            out["temperature"] = check_temperature(item["temperature"])
        out.update(check_sampling({k: item.get(k) for k in SAMPLING_LIMITS if item.get(k) is not None}))
    except ModuleError as exc:
        raise _err("bad_settings", f"{where}: {exc.message}") from exc
    return out


def _parse_model_options(
    raw_list: Any,
    raw_default: Any,
    has_default: bool,
) -> tuple[tuple[ModelOption, ...], str, Optional[str]]:
    if not isinstance(raw_list, list) or not raw_list:
        raise _err("bad_settings", "model_options must be a non-empty list")
    options: list[ModelOption] = []
    removed_ids: set[str] = set()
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
        if kind == "zkapi":  # OA chat saved before 4 Dec 2026
            if oid.startswith("zkapi-client-") and "tickets_env" not in item:
                removed_ids.add(oid.strip())  # an entry for the removed zkAPI client: ignored
                continue
            kind = "oa"
        if not isinstance(kind, str) or kind not in ("local", *CLOUD_KINDS):
            raise _err("bad_settings", f"model_options[{idx}].kind must be 'local', 'cloud' or 'oa'")
        oid_clean = oid.strip()
        if oid_clean in seen_ids:
            raise _err("bad_settings", f"duplicate model_options id {oid_clean!r}", id=oid_clean)
        seen_ids.add(oid_clean)

        raw_tor = item.get("tor", True)
        if not isinstance(raw_tor, bool):
            raise _err("bad_settings", f"model_options[{idx}].tor must be a boolean")

        if kind == "oa":
            if "api_key_env" in item:
                raise _err("bad_settings", f"model_options[{idx}].api_key_env is not allowed for oa; use tickets_env instead")
            base_url = item.get("base_url")
            model = item.get("model")
            if not isinstance(base_url, str) or not base_url.strip():
                raise _err("bad_settings", f"model_options[{idx}].base_url must be a non-empty string")
            if not isinstance(model, str) or not model.strip():
                raise _err("bad_settings", f"model_options[{idx}].model must be a non-empty string")
            raw_tickets_env = item.get("tickets_env", "OA_TICKETS_FILE")
            if not isinstance(raw_tickets_env, str):
                raise _err("bad_settings", f"model_options[{idx}].tickets_env must be a string")
            tickets_env = raw_tickets_env.strip()
            if tickets_env == LEGACY_TICKETS_ENV:
                tickets_env = OA_TICKETS_ENV
            if not tickets_env or not _ENV_NAME_RE.fullmatch(tickets_env):
                raise _err(
                    "key_in_settings_file",
                    f"model_options[{idx}].tickets_env must be an environment variable name, not a ticket, key, or file path",
                    field="tickets_env",
                )
            raw_timeout = item.get("timeout_seconds", CLOUD_TIMEOUT_SECONDS)
            if (
                isinstance(raw_timeout, bool)
                or not isinstance(raw_timeout, (int, float))
                or not math.isfinite(raw_timeout)
                or raw_timeout < 5
                or raw_timeout > 900
            ):
                raise _err(
                    "bad_settings",
                    f"model_options[{idx}].timeout_seconds must be a number from 5 to 900",
                )
            options.append(
                ModelOption(
                    id=oid_clean,
                    label=label.strip(),
                    kind=kind,
                    base_url=base_url.strip(),
                    model=model.strip(),
                    timeout_seconds=float(raw_timeout),
                    tickets_env=tickets_env,
                    tor=raw_tor,
                    **_parse_sampling_fields(item, f"model_options[{idx}]"),
                )
            )
        else:
            if "tickets_env" in item:
                raise _err("bad_settings", f"model_options[{idx}].tickets_env is only allowed for oa options")
            sampling_fields = _parse_sampling_fields(item, f"model_options[{idx}]")
            if item.get("reasoning_effort") is not None:
                if kind != "cloud":
                    raise _err("bad_settings", f"model_options[{idx}].reasoning_effort is only allowed for cloud options")
                try:
                    sampling_fields["reasoning_effort"] = check_reasoning_effort(item["reasoning_effort"])
                except ModuleError as exc:
                    raise _err("bad_settings", f"model_options[{idx}].{exc.message}") from exc
            llm_sub = {k: v for k, v in item.items() if k in _LLM_KEYS}
            llm_cfg, api_key = _parse_llm_entry(
                llm_sub,
                f"model_options[{idx}]" if kind == "local" else "cloud_llm",
                allow_missing_key=(kind == "cloud"),
                default_timeout=180 if kind == "local" else CLOUD_TIMEOUT_SECONDS,
            )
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
                    tor=raw_tor,
                    **sampling_fields,
                )
            )

    local_opts = [o for o in options if o.kind == "local"]
    cloud_opts = [o for o in options if o.kind in CLOUD_KINDS]
    if not local_opts:
        raise _err("bad_settings", "model_options must include at least one 'local' option")

    by_id = {o.id: o for o in options}
    if has_default:
        if not isinstance(raw_default, str) or not raw_default.strip():
            raise _err("bad_settings", "model_default must be a non-empty string")
        default_id = raw_default.strip()
        if default_id in removed_ids:
            default_id = local_opts[0].id
        if default_id not in by_id:
            raise _err("bad_settings", f"model_default {default_id!r} does not match any id in model_options", model_default=default_id)
    else:
        default_id = local_opts[0].id

    local_default = default_id if by_id[default_id].kind == "local" else local_opts[0].id
    if cloud_opts:
        cloud_default: Optional[str] = default_id if (by_id[default_id].kind in CLOUD_KINDS) else cloud_opts[0].id
    else:
        cloud_default = None
    return tuple(options), local_default, cloud_default


def _parse_page_defaults(raw: Any) -> dict[str, Any]:
    """Validate the optional 'page_defaults' map: remembered composer switches (true/false each)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _err("bad_settings", "page_defaults must be a JSON object")
    out: dict[str, Any] = {}
    for key, val in raw.items():
        if key == "reader":
            if val not in PAGE_DEFAULT_READERS:
                raise _err("bad_settings", "page_defaults.reader must be 'local' or 'cloud'")
            out[key] = val
            continue
        if key == "wallet":
            if not isinstance(val, str) or _PAGE_WALLET_ID_RE.fullmatch(val) is None:
                raise _err("bad_settings", "page_defaults.wallet must be a wallet id such as 'io.metamask'")
            out[key] = val
            continue
        if key not in PAGE_DEFAULT_SWITCHES:
            raise _err("bad_settings", f"page_defaults has an unknown key {key!r}")
        if not isinstance(val, bool):
            raise _err("bad_settings", f"page_defaults.{key} must be true or false")
        out[key] = val
    return out


def _parse_listed_tokens_settings(raw: Any) -> dict[int, frozenset[str]]:
    """Validate the optional 'listed_tokens' map: chain id -> built-in symbols the user added back."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _err("bad_settings", "listed_tokens must be a JSON object mapping chain_id to a list of symbols")
    builtin_syms: dict[int, set[str]] = {}
    for b in builtin_tokens():
        builtin_syms.setdefault(b.chain_id, set()).add(b.symbol.upper())
    out: dict[int, frozenset[str]] = {}
    for raw_cid, raw_list in raw.items():
        raw_cid_str = str(raw_cid).strip()
        if not raw_cid_str.isdigit() or int(raw_cid_str) <= 0 or str(int(raw_cid_str)) != raw_cid_str:
            raise _err("bad_settings", f"listed_tokens key {raw_cid!r} must be a positive chain id integer")
        cid = int(raw_cid_str)
        if not isinstance(raw_list, list) or not all(isinstance(x, str) for x in raw_list):
            raise _err("bad_settings", f"listed_tokens[{raw_cid!r}] must be a list of token symbols")
        syms = {x.strip().upper() for x in raw_list if x.strip()}
        unknown = syms - builtin_syms.get(cid, set())
        if unknown:
            raise _err("bad_settings", f"listed_tokens[{raw_cid!r}]: {sorted(unknown)} are not built-in tokens on chain {cid}")
        syms -= DEFAULT_LISTED_SYMBOLS
        if syms:
            out[cid] = frozenset(syms)
    return out


def _parse_custom_tokens_settings(raw: Any) -> tuple[Token, ...]:
    """Validate the optional 'custom_tokens' map in app_settings.json."""
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise _err("bad_settings", "custom_tokens must be a JSON object mapping chain_id to a list of tokens")

    builtins = builtin_tokens()
    builtin_addrs_by_chain: dict[int, set[str]] = {}
    builtin_syms_by_chain: dict[int, set[str]] = {}
    for b in builtins:
        builtin_syms_by_chain.setdefault(b.chain_id, set()).add(b.symbol.upper())
        if b.address is not None:
            builtin_addrs_by_chain.setdefault(b.chain_id, set()).add(b.address.lower())

    parsed: list[Token] = []
    seen_chains: set[int] = set()
    for raw_cid, raw_list in raw.items():
        raw_cid_str = str(raw_cid).strip()
        try:
            cid = int(raw_cid_str)
        except ValueError:
            raise _err("bad_settings", f"custom_tokens key {raw_cid!r} must be a positive chain id integer") from None
        if cid <= 0 or str(cid) != raw_cid_str:
            raise _err("bad_settings", f"custom_tokens key {raw_cid!r} must be a positive chain id integer")
        if cid in seen_chains:
            raise _err("bad_settings", f"duplicate chain id {cid} in custom_tokens")
        seen_chains.add(cid)
        if not isinstance(raw_list, list):
            raise _err("bad_settings", f"custom_tokens[{raw_cid!r}] must be a list of token objects")
        if len(raw_list) > MAX_CUSTOM_TOKENS_PER_CHAIN:
            raise _err(
                "bad_settings",
                f"custom_tokens[{raw_cid!r}] exceeds maximum of {MAX_CUSTOM_TOKENS_PER_CHAIN} tokens per chain",
            )
        seen_addrs: set[str] = set(builtin_addrs_by_chain.get(cid, set()))
        seen_syms: set[str] = set(builtin_syms_by_chain.get(cid, set())) | {"ETH"}
        for idx, item in enumerate(raw_list):
            if not isinstance(item, dict):
                raise _err("bad_settings", f"custom_tokens[{raw_cid!r}][{idx}] must be a JSON object")
            extra = set(item) - _CUSTOM_TOKEN_ENTRY_KEYS
            if extra:
                raise _err(
                    "bad_settings",
                    f"unknown custom_tokens[{raw_cid!r}][{idx}] fields: {sorted(extra)}",
                    unknown_fields=sorted(extra),
                )
            for req_key in ("address", "symbol", "decimals"):
                if req_key not in item:
                    raise _err(
                        "bad_settings",
                        f"custom_tokens[{raw_cid!r}][{idx}] is missing required field {req_key!r}",
                    )
            try:
                checksum_addr = to_checksum_address(item["address"])
                sym = validate_token_symbol(item["symbol"])
                dec = validate_token_decimals(item["decimals"])
            except ModuleError as exc:
                raise _err(
                    "bad_settings",
                    f"custom_tokens[{raw_cid!r}][{idx}]: {exc.message}",
                ) from exc
            raw_name = item.get("name", "")
            if raw_name is not None and not isinstance(raw_name, str):
                raise _err("bad_settings", f"custom_tokens[{raw_cid!r}][{idx}].name must be a string")
            cleaned_name = clean_token_name(raw_name or "")
            addr_key = checksum_addr.lower()
            if addr_key in seen_addrs:
                raise _err(
                    "bad_settings",
                    f"custom_tokens[{raw_cid!r}][{idx}]: address {checksum_addr} is already registered on chain {cid}",
                )
            sym_key = sym.upper()
            if sym_key in seen_syms:
                raise _err(
                    "bad_settings",
                    f"custom_tokens[{raw_cid!r}][{idx}]: symbol {sym!r} is already taken on chain {cid}",
                )
            seen_addrs.add(addr_key)
            seen_syms.add(sym_key)
            parsed.append(
                Token(
                    symbol=sym,
                    chain_id=cid,
                    address=checksum_addr,
                    decimals=dec,
                    name=cleaned_name,
                    supports_permit=False,
                    approve_zero_first=False,
                    verified=False,
                )
            )
    return tuple(parsed)


# Built-in Ethereum mainnet defaults, used when a multi-network settings file (one with rpc_options) has no
# entry for chain 1, e.g. a settings vault saved before Mainnet was offered. Checked 4 Dec 2026: PublicNode
# answers chain 1 without a key and serves eth_getProof at latest; the Nimbus beacon API answers for mainnet.
MAINNET_DEFAULT_RPC = RpcOption(
    id="publicnode-mainnet",
    label="PublicNode (Mainnet)",
    url="https://ethereum-rpc.publicnode.com",
    chain_id=MAINNET_CHAIN_ID,
    kind="remote",
)
MAINNET_DEFAULT_CONSENSUS_RPC = "http://testing.mainnet.beacon-api.nimbus.team"


def _with_mainnet_defaults(
    rpc_options: tuple[RpcOption, ...],
    exchange_options: tuple[ExchangeOption, ...],
    helios_settings: Optional[HeliosSettings],
) -> tuple[tuple[RpcOption, ...], tuple[ExchangeOption, ...], Optional[HeliosSettings]]:
    """Add a Mainnet node, Mainnet exchanges and a Mainnet Helios consensus node when the settings have none."""
    if not any(o.chain_id == MAINNET_CHAIN_ID for o in rpc_options):
        if not any(o.id == MAINNET_DEFAULT_RPC.id for o in rpc_options):
            rpc_options = (*rpc_options, MAINNET_DEFAULT_RPC)
    if not any(o.chain_id == MAINNET_CHAIN_ID for o in exchange_options):
        # Anvil (31337) forks mainnet, so its routers are mainnet routers; chain 1 also serves the Anvil fork.
        exchange_options = tuple(
            replace(o, chain_id=MAINNET_CHAIN_ID) if o.chain_id == 31337 else o for o in exchange_options
        )
    # The default consensus node is plain HTTP, so it is added only where the settings allow HTTP.
    if (
        helios_settings is not None
        and helios_settings.allow_http
        and MAINNET_CHAIN_ID not in helios_settings.consensus_rpc
    ):
        helios_settings = replace(
            helios_settings,
            consensus_rpc={**helios_settings.consensus_rpc, MAINNET_CHAIN_ID: MAINNET_DEFAULT_CONSENSUS_RPC},
        )
    return rpc_options, exchange_options, helios_settings


def load_settings(path: str | Path) -> AppSettings:
    """Load and validate app_settings.json, reading any API key strictly from os.environ."""
    p = Path(path)
    try:
        raw_text = file_overlay.read_text(p)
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

    if "search_options" in data:
        search_options, search_default = _parse_search_options(
            data["search_options"],
            data.get("search_default"),
            "search_default" in data,
        )
    else:
        if "search_default" in data:
            raise _err("bad_settings", "search_default requires search_options")
        search_options = ()
        search_default = "duckduckgo"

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
    address_books: dict[int, dict[str, str]] = {}
    raw_books = data.get("address_books")
    if raw_books is not None:
        if not isinstance(raw_books, dict) or not raw_books:
            raise _err("bad_settings", "address_books must be an object mapping chain id to an address book file")
        for raw_cid, raw_path in raw_books.items():
            try:
                cid = int(str(raw_cid))
            except ValueError:
                raise _err("bad_settings", f"address_books key {raw_cid!r} must be a chain id") from None
            if cid <= 0:
                raise _err("bad_settings", f"address_books key {raw_cid!r} must be a positive chain id")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise _err("bad_settings", f"address_books[{raw_cid}] must be a non-empty path string")
            book_path = _resolve_rel_path(settings_dir, raw_path)
            if not file_overlay.exists(book_path):
                # A new network starts with an empty book; the Address book tab fills it.
                file_overlay.write_text(book_path, "{}\n")
            try:
                book = load_address_book_file(book_path) if file_overlay.read_text(book_path).strip() not in ("", "{}") else {}
            except ModuleError as exc:
                raise _err("bad_settings", f"address_books[{raw_cid}]: {exc.message}") from exc
            _validate_address_book_no_duplicates(book)
            address_books[cid] = book
    # Mainnet never falls back to the default book: that one holds Anvil's public test-key accounts,
    # and ETH sent to them on mainnet is taken at once. Without a "1" entry mainnet starts empty.
    address_books.setdefault(MAINNET_CHAIN_ID, {})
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
        raw_cmd = data.get("cloud_model_default")
        removed = isinstance(raw_cmd, str) and raw_cmd.startswith("zkapi-client-") and raw_cmd.strip() not in by_id
        if "cloud_model_default" in data and not removed:
            if not isinstance(raw_cmd, str) or raw_cmd.strip() not in by_id or by_id[raw_cmd.strip()].kind not in CLOUD_KINDS:
                raise _err("bad_settings", "cloud_model_default must be the id of a cloud or oa entry in model_options")
            cloud_model_default = raw_cmd.strip()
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

    oa_ticket_secrets: list[str] = []
    for opt in model_options:
        if opt.kind == "oa" and opt.tickets_env:
            tf = os.environ.get(opt.tickets_env, "").strip()
            if tf:
                oa_ticket_secrets.extend(_extract_ticket_secrets_from_file(tf))

    all_secrets = tuple(
        dict.fromkeys(
            [opt.api_key for opt in model_options if opt.api_key]
            + [opt.api_key for opt in rpc_options if opt.api_key]
            + [opt.api_key for opt in search_options if opt.api_key]
            + oa_ticket_secrets
        )
    )

    helios_settings: Optional[HeliosSettings] = None
    if "helios" in data and data["helios"] is not None:
        helios_settings = _parse_helios_settings(data["helios"])
    if "rpc_options" in data:
        rpc_options, exchange_options, helios_settings = _with_mainnet_defaults(
            rpc_options, exchange_options, helios_settings
        )

    cloud_threshold = 5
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

    planner_mode = "local"
    if "planner_mode" in data:
        raw_mode = data["planner_mode"]
        if raw_mode not in PLANNER_MODES:
            raise _err("bad_settings", f"planner_mode must be one of {list(PLANNER_MODES)}")
        planner_mode = raw_mode

    try:
        network = net_transport.parse_network_settings(data.get("network"))
    except ModuleError as exc:
        raise _err("bad_settings", exc.message) from exc

    receipt_source = "wallet"
    if "receipt_source" in data:
        raw_src = data["receipt_source"]
        if raw_src not in RECEIPT_SOURCES:
            raise _err("bad_settings", f"receipt_source must be one of {list(RECEIPT_SOURCES)}")
        receipt_source = raw_src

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

    run_record_dir: Optional[str] = None
    if "run_record_dir" in data and data["run_record_dir"] is not None:
        raw_rrd = data["run_record_dir"]
        if not isinstance(raw_rrd, str) or not raw_rrd.strip():
            raise _err("bad_settings", "run_record_dir must be a non-empty path string when set")
        run_record_dir = str(_resolve_rel_path(settings_dir, raw_rrd.strip()))

    custom_tokens = _parse_custom_tokens_settings(data.get("custom_tokens"))
    set_custom_tokens(custom_tokens)
    listed_tokens = _parse_listed_tokens_settings(data.get("listed_tokens"))
    set_listed_builtins(listed_tokens)

    try:
        blocklist = parse_blocklist(data.get("blocklist") or [])
    except ModuleError as exc:
        raise _err("bad_settings", f"blocklist: {exc.message}") from exc

    return AppSettings(
        rpc=rpc_url,
        address_book=address_book,
        address_books=address_books,
        blocklist=blocklist,
        policy=policy,
        llm=llm_settings,
        api_key=api_key,
        cloud_llm=cloud_llm_settings,
        cloud_api_key=cloud_api_key,
        cloud_threshold=cloud_threshold,
        cloud_planner_ask=cloud_planner_ask,
        planner_mode=planner_mode,
        receipt_source=receipt_source,
        network=network,
        allow_remote_extractor=allow_remote_extractor,
        rpc_options=rpc_options,
        rpc_default=rpc_default,
        model_options=model_options,
        model_default=model_default,
        cloud_model_default=cloud_model_default,
        exchange_options=exchange_options,
        exchange_default=exchange_default,
        search_options=search_options,
        search_default=search_default,
        helios=helios_settings,
        ask_before_every_signing=ask_before_every_signing,
        all_secrets=all_secrets,
        run_record_dir=run_record_dir,
        custom_tokens=custom_tokens,
        listed_tokens=listed_tokens,
        page_defaults=_parse_page_defaults(data.get("page_defaults")),
    )


def _node_tools(nodes: list[Node]) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in nodes:
        try:
            out[node.id] = parse_call(node.call).tool
        except ModuleError:
            out[node.id] = node.type
    return out


def _plan_uses_web_search(nodes: Sequence[Node], entries: Sequence[Any] = ()) -> bool:
    """Return True when any planned websearch node performs a search query rather than a direct URL fetch."""
    entry_by_ph = {
        e.placeholder: str(e.value)
        for e in entries
        if getattr(e, "placeholder", None)
    }
    for node in nodes:
        if node.type != "tool":
            continue
        try:
            pc = parse_call(node.call)
        except ModuleError:
            continue
        if pc.tool != "websearch" or not pc.args:
            continue
        first = pc.args[0]
        if first.kind == "placeholder" and first.ptype == "url":
            continue
        raw = entry_by_ph.get(first.raw, first.raw) if first.kind == "placeholder" else first.raw
        scheme = urlsplit(str(raw).strip()).scheme.lower()
        if scheme in ("http", "https"):
            continue
        return True
    return False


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
    protections_off: frozenset[str] = frozenset(),
) -> Any:
    try:
        sig = inspect.signature(tagger)
    except (TypeError, ValueError):
        return tagger(text, address_book, attachments)
    params = list(sig.parameters.values())
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    kwargs: dict[str, Any] = {}
    if has_varkw or "protections_off" in sig.parameters:
        kwargs["protections_off"] = protections_off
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
    rpc: Any = None,
    fallback_to_cloud: bool = True,
    disabled_tools: Optional[set[str]] = None,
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
    if has_varkw or "rpc" in params:
        kwargs["rpc"] = rpc
    if not fallback_to_cloud and (has_varkw or "fallback_to_cloud" in params):
        kwargs["fallback_to_cloud"] = False
    if disabled_tools and (has_varkw or "disabled_tools" in params):
        kwargs["disabled_tools"] = frozenset(disabled_tools)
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
        label: str | None = None,
        unlinkable: bool = False,
        provider: str | None = None,
    ) -> None:
        self._inner = inner
        self._recorder = recorder
        self._url = getattr(inner, "base_url", None) or url
        self._is_local = is_local
        self._get_purpose = get_purpose
        self._label = label
        self._unlinkable = unlinkable
        self._provider = provider

    def __call__(self, messages: list[dict[str, str]]) -> str:
        self._recorder.record_model(
            url=self._url,
            is_local=self._is_local,
            purpose=self._get_purpose(),
            messages=messages,
            label=self._label,
            unlinkable=self._unlinkable,
            provider=self._provider,
        )
        with suppress_llm_observer():
            return self._inner(messages)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _RecordedLlm):
            return self._inner == other._inner
        return self._inner == other


def _read_llama_context_size(base_url: str, timeout: float = _PROPS_TIMEOUT_SECONDS) -> Optional[int]:
    """Context size llama-server was started with (its -c flag), from GET /props; None if unknown.

    Loopback only: this never contacts another computer.
    """
    if not _is_loopback_url(base_url):
        return None
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[: -len("/v1")]
    try:
        import urllib.request

        req = urllib.request.Request(root + "/props", headers={"Accept": "application/json"}, method="GET")
        with net_transport.urlopen(req, timeout=timeout, purpose="local model") as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - server down or not llama.cpp
        return None
    if not isinstance(data, dict):
        return None
    settings = data.get("default_generation_settings")
    for source in (settings if isinstance(settings, dict) else {}, data):
        n_ctx = source.get("n_ctx")
        if isinstance(n_ctx, int) and not isinstance(n_ctx, bool) and n_ctx > 0:
            return n_ctx
    return None


def make_llm_for_option(opt: "ModelOption", api_key: Optional[str] = None) -> Any:
    """Chat-completions client for a local or cloud model option, with its temperature and sampling."""
    return make_llm(
        opt.base_url,
        opt.model,
        api_key if api_key is not None else opt.api_key,
        timeout=opt.timeout_seconds,
        temperature=opt.effective_temperature(),
        sampling=opt.sampling(),
        reasoning_effort=opt.reasoning_effort,
    )


# Reply limit sent with every OA chat call when the model's settings set none. OpenRouter checks a
# request's worst case (prompt + max_tokens) against the ephemeral key's credit before it answers;
# with no max_tokens it assumes the model's whole output window and a small ticket-bought key gets
# HTTP 402 at once (FL-151). Thinking tokens count against this limit: in planner bench v3 (558
# Gemini 3.8 Flash planner turns) the median turn used 594 output tokens, p99 10.6k and the largest
# 23.3k, nearly all thinking. A key that cannot cover this gets one retry under what it can afford.
OA_DEFAULT_MAX_TOKENS = 32768
# Smallest reply limit worth retrying with after OpenRouter says a key "can only afford" fewer tokens
# (below this, Flash's thinking alone often fills the reply and the plan comes back cut off).
OA_MIN_MAX_TOKENS = 2048
_AFFORD_RE = re.compile(r"can only afford\s+(\d+)", re.IGNORECASE)


def _http_status(exc: ModuleError) -> Optional[int]:
    if exc.code != "http_error" or not isinstance(exc.details, dict):
        return None
    status = exc.details.get("status")
    return status if isinstance(status, int) else None


class OaChatLlm:
    """OpenAI-compatible LLM client using unlinkable ephemeral keys bought with OA tickets (oa_tickets.py).

    One key lease (``cost`` tickets) lasts about 20 minutes and is reused for every call until it
    expires or runs out of credit. A key bought moments ago that OpenRouter refuses is never
    followed by another purchase: the next key would be refused the same way and waste tickets.
    """

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        tickets_env: str,
        timeout_seconds: float,
        register_secret: Optional[Callable[[str], None]] = None,
        temperature: Optional[float] = 0.0,
        on_tickets_changed: Optional[Callable[[], None]] = None,
        sampling: Optional[dict[str, Any]] = None,
        reasoning_effort: Optional[str] = None,
    ) -> None:
        self.base_url = base_url
        self.model = model
        self.tickets_env = tickets_env
        self.timeout_seconds = timeout_seconds
        # Left out for OpenAI / Anthropic / xAI models on OpenRouter, which reject 0.
        self.temperature = temperature
        self._sampling = {k: v for k, v in (sampling or {}).items() if k != "temperature"}
        self._sampling.setdefault("max_tokens", OA_DEFAULT_MAX_TOKENS)
        self.reasoning_effort = reasoning_effort
        self._register_secret = register_secret
        self._on_tickets_changed = on_tickets_changed
        self._active_key: Optional[str] = None
        self._active_client: Optional[Any] = None
        self._active_max_tokens: int = int(self._sampling["max_tokens"])
        self._expires_at_unix: Optional[float] = None
        self._last_acquire_was_fresh: bool = False
        # Tickets the last key lease cost (OA's price for this model); shown in Settings.
        self.last_ticket_cost: Optional[int] = None

    def key_expires_at(self) -> Optional[float]:
        """Unix time the current key lease ends, or None when no live key is held. Never the key itself."""
        if self._active_key is None or self._expires_at_unix is None:
            return None
        return self._expires_at_unix if time.time() < self._expires_at_unix else None

    def has_usable_key(self) -> bool:
        """True while the bought key will still be reused for the next call (same margin as _acquire_key)."""
        expires = self.key_expires_at()
        return expires is not None and time.time() < expires - 30

    def _clear_active_key(self) -> None:
        self._active_key = None
        self._active_client = None
        self._expires_at_unix = None

    def _notify_tickets_changed(self) -> None:
        if self._on_tickets_changed is not None:
            try:
                self._on_tickets_changed()
            except Exception:  # noqa: BLE001 - UI refresh must not fail inference
                pass

    def _make_client(self, key: str, max_tokens: int) -> Any:
        return make_llm(
            self.base_url,
            self.model,
            key,
            timeout=self.timeout_seconds,
            temperature=self.temperature,
            sampling={**self._sampling, "max_tokens": max_tokens},
            reasoning_effort=self.reasoning_effort,
        )

    def _tickets_path(self) -> Path:
        tickets_env = self.tickets_env or "OA_TICKETS_FILE"
        tickets_path_raw = os.environ.get(tickets_env, "").strip()
        if not tickets_path_raw:
            raise _err(
                "oa_tickets_missing",
                f"OA chat tickets file environment variable {tickets_env!r} is not set",
                tickets_env=tickets_env,
            )
        tickets_path = Path(tickets_path_raw)
        if not tickets_path.is_file():
            raise _err(
                "oa_tickets_missing",
                f"OA chat tickets file not found at {str(tickets_path)!r}",
                tickets_file=str(tickets_path),
            )
        return tickets_path

    def _active_ticket_count(self) -> Optional[int]:
        """Unspent tickets in the file, or None when it cannot be read. No network."""
        try:
            from . import oa_tickets

            return oa_tickets.count_active_tickets(self._tickets_path())
        except Exception:  # noqa: BLE001 - only used to word an error
            return None

    def _acquire_key(self) -> str:
        now = time.time()
        if self._active_key is not None and self._expires_at_unix is not None:
            if now < (self._expires_at_unix - 30):
                self._last_acquire_was_fresh = False
                return self._active_key

        from . import oa_tickets

        tickets_path = self._tickets_path()

        station_notified = False
        outer_observer = oa_tickets._STATION_OBSERVER.get()

        def _track_station(url: str, purpose: str) -> None:
            nonlocal station_notified
            station_notified = True
            if outer_observer is not None:
                outer_observer(url, purpose)

        lease_failed = True
        try:
            with oa_tickets.observe_station_calls(_track_station):
                # Price of one key lease for this model; None when OA's public price list is unreachable.
                cost = oa_tickets.fetch_model_ticket_cost(self.model)
                lease = oa_tickets.request_unlinkable_key(tickets_path, ticket_count=cost or 1)
                self.last_ticket_cost = cost or 1
            if not station_notified and outer_observer is not None:
                outer_observer(
                    f"{oa_tickets.DEFAULT_ORG_API_BASE.rstrip('/')}/api/request_key",
                    "redeeming an OA chat payment ticket for a short-lived key",
                )
            lease_failed = False
        except oa_tickets.TicketRedeemError as exc:
            code = {
                "tickets_exhausted": "oa_exhausted",
                "ticket_spent": "oa_exhausted",
                "tickets_missing": "oa_tickets_missing",
                "tickets_unreadable": "oa_tickets_unreadable",
                "bad_tickets_file": "oa_tickets_unreadable",
                "unreachable": "oa_unreachable",
                "model_not_available": "oa_model_unavailable",
            }.get(exc.code, "oa_failed")
            text = {
                "oa_exhausted": f"OA chat credits exhausted: {exc}",
                "oa_tickets_unreadable": f"OA chat tickets file {str(tickets_path)!r} is malformed: {exc}",
                "oa_unreachable": f"OA ticket station request failed: {exc}",
            }.get(code, f"OA chat error: {exc}")
            raise _err(code, text, error=str(exc)) from exc
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
            raise _err("oa_tickets_unreadable", f"OA chat tickets file {str(tickets_path)!r} is malformed: {exc}", error=str(exc)) from exc
        except OSError as exc:
            raise _err("oa_tickets_unreadable", f"OA chat tickets file {str(tickets_path)!r} cannot be read: {exc}", error=str(exc)) from exc
        finally:
            if lease_failed:
                self._notify_tickets_changed()  # tickets may have been archived; refresh Settings

        key = lease.get("key") if isinstance(lease, dict) else None
        if not isinstance(key, str) or not key.strip():
            self._notify_tickets_changed()
            raise _err("oa_failed", "OA ticket station did not return an ephemeral key")

        key_clean = key.strip()
        if self._register_secret is not None:
            self._register_secret(key_clean)

        self._active_key = key_clean
        exp = lease.get("expires_at_unix") if isinstance(lease, dict) else None
        self._expires_at_unix = float(exp) if isinstance(exp, (int, float)) else (now + 1200)
        self._active_max_tokens = int(self._sampling["max_tokens"])
        self._active_client = self._make_client(key_clean, self._active_max_tokens)
        self._last_acquire_was_fresh = True
        self._notify_tickets_changed()  # Settings now shows the live key's 20-minute window
        return key_clean

    def _call_active(self, messages: list[dict[str, str]]) -> str:
        """Call with the live key; on a 402 that names an affordable reply limit, retry once under it."""
        assert self._active_client is not None and self._active_key is not None
        try:
            return self._active_client(messages)
        except ModuleError as exc:
            if _http_status(exc) != 402:
                raise
            match = _AFFORD_RE.search(str(exc.details.get("provider_message") or ""))
            if match is None:
                raise
            affordable = int(int(match.group(1)) * 0.9)
            if affordable < OA_MIN_MAX_TOKENS or affordable >= self._active_max_tokens:
                raise
            # The key still has credit, just not for the full reply limit: keep the key, ask for less.
            self._active_max_tokens = affordable
            self._active_client = self._make_client(self._active_key, affordable)
            return self._active_client(messages)

    def _key_refused(self, status: int, exc: ModuleError, *, fresh: bool) -> ModuleError:
        """The error for a key OpenRouter refused. Says "exhausted" only when no ticket is left."""
        # 401: the key is unknown or revoked. 402: no credit for this request. Neither key is worth
        # keeping. 403 (blocked network, moderation) says nothing about the key: keep it for the next call.
        if status in (401, 402):
            self._clear_active_key()
        reason = exc.details.get("provider_message") if isinstance(exc.details, dict) else None
        active = self._active_ticket_count()
        detail = f": {reason}" if reason else ""
        if status in (401, 402) and active == 0:
            return _err(
                "oa_exhausted",
                f"OA chat key ran out of credit (HTTP {status}{detail}) and no tickets are left; "
                "add a new ticket code, use a cloud API key, or switch to the local model.",
                status=status,
                active_tickets=active,
                provider_message=reason,
            )
        when = "an OA chat key bought just now" if fresh else "the OA chat key"
        tickets_note = (
            f" No more tickets were spent; {active} still unspent." if active is not None else " No more tickets were spent."
        )
        return _err(
            "oa_key_rejected",
            f"OpenRouter refused {when} with HTTP {status}{detail}.{tickets_note}",
            status=status,
            active_tickets=active,
            provider_message=reason,
        )

    def __call__(self, messages: list[dict[str, str]]) -> str:
        self._acquire_key()
        try:
            return self._call_active(messages)
        except ModuleError as exc:
            status = _http_status(exc)
            if status not in (401, 402, 403):
                raise
            if status == 403 or self._last_acquire_was_fresh:
                raise self._key_refused(status, exc, fresh=self._last_acquire_was_fresh) from exc
            # The cached key expired or spent its credit: one fresh key from the next ticket(s).
            self._clear_active_key()
            self._acquire_key()
            try:
                return self._call_active(messages)
            except ModuleError as retry_exc:
                retry_status = _http_status(retry_exc)
                if retry_status in (401, 402, 403):
                    raise self._key_refused(retry_status, retry_exc, fresh=True) from retry_exc
                raise


class _ReaderLocalLlm:
    """The local model used as the document reader.

    When its server is not running, the error says the reader asked for the local model; the
    generic text tells the user to switch the planner, which is wrong when the planner is on cloud.
    """

    def __init__(self, inner: Any, *, cloud_ready: bool) -> None:
        self._inner = inner
        self._cloud_ready = cloud_ready

    def __call__(self, messages: list[dict[str, str]]) -> str:
        try:
            return self._inner(messages)
        except ModuleError as exc:
            details = exc.details if isinstance(exc.details, dict) else {}
            if exc.code != "request_failed" or not details.get("connection_refused"):
                raise
            url = details.get("url") or "its address"
            switch = (
                'choose Cloud under "Read documents and web pages with"'
                if self._cloud_ready
                else 'add a cloud model in Settings, then choose Cloud under "Read documents and web pages with"'
            )
            raise ModuleError(
                exc.module,
                exc.code,
                (
                    "The document reader is set to the local model, but the local model server isn't running "
                    f"at {url}. Start llama-server (see README, step 1), or {switch}."
                ),
                {**details, "reader": "local"},
            ) from exc

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _ReaderLocalLlm):
            return self._inner == other._inner
        return self._inner == other

    def __hash__(self) -> int:
        return hash(self._inner)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _RecordedRpc:
    """Delegates RpcClient calls while recording non-loopback JSON-RPC egress."""

    def __init__(self, inner: RpcClient, *, url: str | None, recorder: EgressRecorder) -> None:
        self._inner = inner
        # The node the calls really reach: with Helios on, `inner` talks to Helios on 127.0.0.1, which
        # forwards to this node, so the given URL wins (only its host is recorded, never a key).
        self._url = url or getattr(inner, "url", None)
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
        elif pc.tool in ("doc_search", "product_info"):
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


def _extract_tx_hash(details: Any) -> Optional[str]:
    if not isinstance(details, dict):
        return None
    tx_hash = details.get("hash") or details.get("tx_hash")
    if isinstance(tx_hash, str) and tx_hash.strip():
        return tx_hash.strip()
    return None


def _is_broadcast_tx_error(err: Any) -> bool:
    """True when a tx failure carries a broadcast hash that cancel must not hide."""
    if isinstance(err, ModuleError):
        return err.code in _TX_FAILURE_CODES and _extract_tx_hash(err.details) is not None
    if isinstance(err, dict):
        return err.get("code") in _TX_FAILURE_CODES and _extract_tx_hash(err.get("details")) is not None
    return False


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


# Plain-English explanations shown in Settings -> Tools (no Solidity signatures or argument names).
_TOOL_EXPLANATIONS: dict[str, str] = {
    "send": "Sends ETH or a token from your wallet to a contact or Ethereum address. Always requires your wallet signature.",
    "swap": "Exchanges one token for another on a decentralized exchange, returning the new tokens to your own wallet. Requires your wallet signature.",
    "swap_and_send": "Swaps one token for another and sends the resulting tokens directly to someone else's address. Requires your wallet signature.",
    "approve": "Gives a specific app or address permission to spend an exact amount of one of your tokens (never unlimited). Requires your wallet signature.",
    "revoke_allowance": "Cancels an existing token spending permission by setting it back to zero. Requires your wallet signature.",
    "permit": "Signs a gasless, time-limited spending permission for a token that supports permits, without sending an approval transaction first. Requires your wallet signature.",
    "approve_permit2": "Grants the Permit2 contract permission to handle an exact amount of a token so apps that use Permit2 can move it when you authorize them. Requires your wallet signature.",
    "set_permit2_allowance": "Records a time-limited spending allowance for a specific spender through Permit2 on-chain, expiring automatically based on your permit expiry setting. Requires your wallet signature.",
    "sign_permit2_permit": "Signs a gasless, time-limited Permit2 permission allowing a specific spender to use an exact token amount. Requires your wallet signature.",
    "transferfrom": "Moves tokens from another wallet that has already approved you to spend them. Requires your wallet signature.",
    "permit2_transferfrom": "Moves tokens from another wallet using an active Permit2 allowance they granted you. Requires your wallet signature.",
    "get_bal": "Reads your wallet's current balance for a token without changing anything on-chain.",
    "get_exchange_Rate": "Checks the current swap quote between two tokens on the selected decentralized exchange.",
    "allowance": "Checks how much of a token a spender is currently allowed to spend from an account.",
    "get_permit2_allowance": "Checks how much of a token a spender is allowed to use through Permit2.",
    "get_permit2_expiry_time": "Checks how much time remains before a Permit2 spending allowance expires.",
    "list_approvals": "Lists the token approvals, permits, and Permit2 permissions you have granted through this app.",
    "check_registry": "Looks up a saved contact name in your address book to find their wallet address.",
    "doc_search": "Reads an attached file or the app's built-in guide to extract specific details or answer a question.",
    "product_info": "Answers questions about this app, your connected wallet, network, settings, and available tools.",
    "websearch": "Looks up public information online or reads a webpage you reference.",
    "math": "Performs arithmetic or comparisons locally, such as splitting amounts or checking balances against thresholds.",
    "ask_user": "Pauses and asks you a clarifying question before continuing when a request needs your input.",
}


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
        address_books: Optional[dict[int, dict[str, str]]] = None,
        blocklist: Optional[list[str]] = None,
        cloud_llm: Any = None,
        cloud_threshold: int = 5,
        cloud_planner_ask: bool = True,
        planner_mode: str = "local",
        receipt_source: str = "wallet",
        network: "Optional[net_transport.NetworkSettings]" = None,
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
        search_options: Optional[Sequence[SearchOption]] = None,
        search_default: Optional[str] = None,
        search_providers: Optional[dict[str, Callable[[str], str]]] = None,
        helios: Optional[HeliosSettings] = None,
        helios_manager: Optional[HeliosManager] = None,
        helios_rpc_client: Optional[RpcClient] = None,
        ask_before_every_signing: bool = False,
        run_record_dir: Optional[str] = None,
        settings_path: Optional[str] = None,
        env_path: Optional[str] = None,
        pin_hash: Optional[str] = None,
        pin_key_path: Optional[Union[str, Path]] = None,
        custom_tokens: Optional[Sequence[Token]] = None,
        page_defaults: Optional[dict[str, Any]] = None,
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
        # Per-network address books (settings "address_books"); self.address_book is the book of the
        # network the current run uses, switched at the start of each run (_use_address_book_for).
        self._fallback_address_book = dict(address_book)
        self._address_books: dict[int, dict[str, str]] = {
            int(cid): dict(book) for cid, book in (address_books or {}).items()
        }
        for book in self._address_books.values():
            _validate_address_book_no_duplicates(book)
        self.blocklist: list[str] = list(blocklist or [])
        self.policy = policy
        self.cloud_llm = cloud_llm
        self.cloud_threshold = cloud_threshold
        self.cloud_planner_ask = bool(cloud_planner_ask)
        self.planner_mode = planner_mode if planner_mode in PLANNER_MODES else "local"
        self.receipt_source = receipt_source if receipt_source in RECEIPT_SOURCES else "wallet"
        # FIX44: None keeps the network layer as it is (tests); the app passes the settings block.
        self.network = network if network is not None else net_transport.current_settings()
        if network is not None:
            net_transport.configure(network)
        self.tor_status: Optional[tuple[bool, str]] = None
        self._setup_lock = threading.RLock()
        self._tor_check_seq: int = 0
        self.allow_remote_extractor = bool(allow_remote_extractor)
        self.ask_before_every_signing = bool(ask_before_every_signing)
        self.run_record_dir = str(run_record_dir) if run_record_dir is not None else None
        self._settings_path = str(settings_path) if settings_path else None
        self._env_path = str(env_path) if env_path else None
        # Every approval / permit the user gives through the app, kept next to .env (see core/approval_record.py).
        self._approval_record: Optional[ApprovalRecord] = (
            ApprovalRecord(Path(self._env_path).parent / APPROVAL_RECORD_FILENAME) if self._env_path else None
        )
        if pin_key_path:
            self._pin_key_path: Optional[Path] = Path(pin_key_path)
        elif self._env_path:
            self._pin_key_path = Path(self._env_path).parent / _PIN_KEY_FILENAME
        else:
            self._pin_key_path = None
        self._llm_is_local = bool(llm_is_local)
        self._llm_url = llm_url or getattr(llm, "base_url", None)
        self._cloud_llm_url = cloud_llm_url or getattr(cloud_llm, "base_url", None)
        self._rpc_url = rpc_url or getattr(rpc, "url", None)
        self._protections_off: frozenset[str] = frozenset(protections_off)
        for sw in sorted(self._protections_off):
            log.warning("Protection switch off at start-up: protection_off:%s", sw)
        vis_filter = "visibility_filter" not in self._protections_off
        if doc_text is not None:
            self._doc_text = doc_text
        else:
            self._doc_text = lambda data, mime: default_doc_text(data, mime, visibility_filter=vis_filter)
        self._extractor_factory = extractor_factory if extractor_factory is not None else make_extractor
        self._fetch_url = make_fetcher(visibility_filter=vis_filter) if fetch_url is _UNSET else fetch_url
        self._search = _default_search() if search is _UNSET else search
        self.connect_timeout = connect_timeout
        self._run_id_factory = run_id_factory or (lambda: f"run-{uuid.uuid4().hex[:12]}")
        self._write = write_line or print
        # A list, not a copy, so a secret registered mid-run (the OA chat ephemeral
        # key) is visible to the egress recorder and log capture created earlier.
        self._secret_values: list[str] = [s for s in secret_values if s]
        self._auto_approver = AutoApprover(policy)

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
        # Can the Helios binary run here? Checked once in the background (real manager only), shown on the
        # page next to "Verify with Helios", and a run with Helios on refuses at once when it cannot.
        self.helios_status: Optional[tuple[bool, str]] = None
        if helios is not None and helios_manager is None:
            threading.Thread(target=self._check_helios_async, daemon=True, name="helios-check").start()

        self._has_explicit_model_options = model_options is not None and len(model_options) > 0
        if self._has_explicit_model_options:
            assert model_options is not None
            self._model_options: tuple[ModelOption, ...] = tuple(model_options)
            local_opts = [o for o in self._model_options if o.kind == "local"]
            cloud_opts = [o for o in self._model_options if o.kind in CLOUD_KINDS]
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

        self._has_explicit_search_options = search_options is not None and len(search_options) > 0
        if self._has_explicit_search_options:
            assert search_options is not None
            self._search_options: tuple[SearchOption, ...] = tuple(search_options)
            self._search_default: str = search_default or self._search_options[0].id
            for sopt in self._search_options:
                if sopt.api_key:
                    self._register_secret(sopt.api_key)
        else:
            self._search_options = ()
            self._search_default = "duckduckgo"
        self._search_by_id: dict[str, SearchOption] = {opt.id: opt for opt in self._search_options}
        self._pasted_search_keys: dict[str, str] = {}
        self._search_providers: dict[str, Callable[[str], str]] = (
            dict(search_providers) if search_providers else {}
        )

        if custom_tokens is not None:
            self._custom_tokens: list[Token] = [t.model_copy(deep=True) for t in custom_tokens]
            set_custom_tokens(self._custom_tokens)
        else:
            self._custom_tokens = list(get_custom_tokens())
        self._page_defaults: dict[str, Any] = {
            k: v
            for k, v in (page_defaults or {}).items()
            if (k in PAGE_DEFAULT_SWITCHES and isinstance(v, bool))
            or (k == "reader" and v in PAGE_DEFAULT_READERS)
            or (k == "wallet" and isinstance(v, str) and _PAGE_WALLET_ID_RE.fullmatch(v) is not None)
        }

        if hasattr(self.bridge, "set_setup_handler"):
            self.bridge.set_setup_handler(self.apply_page_setup)
        if hasattr(self.bridge, "set_defaults_handler"):
            self.bridge.set_defaults_handler(self.apply_page_defaults)
        if hasattr(self.bridge, "set_models_handler"):
            self.bridge.set_models_handler(self.list_models_for_page)
        if hasattr(self.bridge, "set_token_lookup_handler"):
            self.bridge.set_token_lookup_handler(self.lookup_token_for_page)
        self._pin_hash: Optional[str] = None
        self._pin_store_unreadable: bool = False
        if pin_hash is not None:
            cleaned_pin_hash = pin_hash.strip() if isinstance(pin_hash, str) else ""
            if cleaned_pin_hash and _is_valid_pin_hash(cleaned_pin_hash):
                self._pin_hash = cleaned_pin_hash
        else:
            stored_hash = self._load_pin_hash()
            if stored_hash is not None:
                self._pin_hash = stored_hash
            elif not self._pin_store_unreadable:
                env_secret = self._read_env_secret(_PIN_ENV_NAME)
                legacy_raw = env_secret if env_secret is not None else os.environ.get(_PIN_ENV_NAME)
                legacy_cleaned = legacy_raw.strip() if isinstance(legacy_raw, str) else ""
                if legacy_cleaned and _is_valid_pin_hash(legacy_cleaned):
                    self._pin_hash = legacy_cleaned
                    try:
                        if self._pin_key_path is not None:
                            self._save_pin_hash(legacy_cleaned)
                        if env_secret is not None:
                            if secrets_store.available() and self._env_path:
                                secrets_store.migrate_env_file(Path(self._env_path), (_PIN_ENV_NAME,))
                            else:
                                self._write_env_secret(_PIN_ENV_NAME, None)
                    except OSError:
                        log.warning("Could not migrate legacy pincode hash")
                    os.environ.pop(_PIN_ENV_NAME, None)
        self._pin_lock = threading.Lock()
        # Wrong-PIN backoff, kept by the backend in an encrypted record next to .env so that a restart,
        # a clock change or an edit to the file cannot reset it (see app/pin_attempts.py).
        self._pin_attempts = PinAttemptLimiter(
            self._pin_key_path.parent / ATTEMPTS_FILENAME if self._pin_key_path is not None else None
        )
        if hasattr(self.bridge, "set_pin_handler"):
            self.bridge.set_pin_handler(self.apply_pin_auth)
        if hasattr(self.bridge, "set_pin_configured"):
            self.bridge.set_pin_configured(self._pin_hash is not None or self._pin_store_unreadable)
        self._local_n_ctx_cache: dict[str, Optional[int]] = {}
        if network is not None or self._tor_impossible_hosts():
            self._sync_tor_impossible_hosts()
        self._publish_page_setup()
        self._refresh_local_context_sizes_async()
        if hasattr(self.bridge, "set_cloud_reader_available"):
            self.bridge.set_cloud_reader_available(self._cloud_model_default is not None)
        if hasattr(self.bridge, "set_ask_before_every_signing"):
            self.bridge.set_ask_before_every_signing(self.ask_before_every_signing)
        self._publish_provider_options()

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

    def _register_secret(self, secret: str) -> None:
        if secret and secret not in self._secret_values:
            self._secret_values.append(secret)

    def _tor_impossible_hosts(self) -> frozenset[str]:
        hosts: set[str] = set()
        for opt in self._rpc_options:
            if opt.tor is False:
                h = _host_of(opt.url)
                if h:
                    hosts.add(h)
        for opt in self._model_options:
            if opt.tor is False:
                h = _host_of(opt.base_url)
                if h:
                    hosts.add(h)
        return frozenset(hosts)

    def _sync_tor_impossible_hosts(self) -> None:
        net_transport.set_tor_impossible_hosts(self._tor_impossible_hosts())

    def _publish_provider_options(self) -> None:
        if not hasattr(self.bridge, "set_provider_options"):
            return
        self.bridge.set_provider_options(
            rpc_options=[
                {
                    "id": o.id,
                    "label": o.label,
                    "kind": o.kind,
                    "chain_id": o.chain_id,
                    "helios": o.helios,
                    **({"tor": False} if o.tor is False else {}),
                }
                for o in self._rpc_options
            ],
            rpc_default=self._rpc_default,
            model_options=[
                {
                    "id": o.id,
                    "label": o.label,
                    "kind": o.kind,
                    **({"tor": False} if o.tor is False else {}),
                }
                for o in self._model_options
            ],
            model_default=self._model_default,
            cloud_model_default=self._cloud_model_default,
            exchange_options=[
                {"id": o.id, "label": o.label, "chain_id": o.chain_id}
                for o in self._exchange_options
            ],
            exchange_default=self._exchange_default,
            search_options=(
                [
                    {
                        "id": o.id,
                        "label": o.label,
                        "kind": o.kind,
                        "available": o.available,
                        "reason": o.reason,
                        **(
                            {
                                "has_key": bool(o.api_key),
                                "key_source": (
                                    "saved"
                                    if o.id in self._pasted_search_keys
                                    else (
                                        "none"
                                        if not o.api_key
                                        else (
                                            "env"
                                            if o.api_key_env and os.environ.get(o.api_key_env, "").strip()
                                            else "keystore"
                                        )
                                    )
                                ),
                            }
                            if o.kind == "tavily"
                            else {}
                        ),
                    }
                    for o in self._search_options
                ]
                if self._has_explicit_search_options
                else None
            ),
            search_default=self._search_default if self._has_explicit_search_options else None,
        )

    def _get_llm_client(self, opt: ModelOption) -> Any:
        client = self._llm_clients.get(opt.id)
        if client is None:
            if opt.kind == "oa":
                client = OaChatLlm(
                    base_url=opt.base_url,
                    model=opt.model,
                    tickets_env=opt.tickets_env or "OA_TICKETS_FILE",
                    timeout_seconds=opt.timeout_seconds,
                    register_secret=self._register_secret,
                    temperature=opt.effective_temperature(),
                    on_tickets_changed=self._publish_page_setup,
                    sampling=opt.sampling(),
                    reasoning_effort=opt.reasoning_effort,
                )
            else:
                client = make_llm_for_option(opt)
            self._llm_clients[opt.id] = client
        return client

    def _cloud_setup_models(self) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        for opt in self._model_options:
            if opt.kind not in CLOUD_KINDS:
                continue
            active_tickets: Optional[int] = None
            tickets_info: Optional[dict[str, Any]] = None
            if opt.kind == "oa":
                ticket_env = opt.tickets_env or "OA_TICKETS_FILE"
                ticket_path = os.environ.get(ticket_env, "").strip() or (self._read_env_secret(ticket_env) or "").strip()
                if ticket_path and Path(ticket_path).is_file():
                    os.environ.setdefault(ticket_env, ticket_path)
                    try:
                        from . import oa_tickets

                        summary = oa_tickets.ticket_summary(ticket_path)
                        active_tickets = summary["active"]
                        tickets_info = {
                            **summary,
                            "window_seconds": oa_tickets.KEY_LEASE_SECONDS,
                        }
                        zk_client = self._llm_clients.get(opt.id)
                        live_key = False
                        if isinstance(zk_client, OaChatLlm):
                            live_key = zk_client.has_usable_key()
                            expires = zk_client.key_expires_at()
                            if expires is not None:
                                tickets_info["key_expires_at"] = int(expires)
                            if zk_client.last_ticket_cost is not None:
                                tickets_info["key_cost"] = int(zk_client.last_ticket_cost)
                    except Exception:  # noqa: BLE001
                        active_tickets = None
                        tickets_info = None
                        live_key = False
                    # A bought key serves every prompt for about 20 minutes, so the model stays ready
                    # after its last ticket is spent, until that key runs out.
                    key_set = active_tickets is None or active_tickets > 0 or live_key
                else:
                    key_set = False
            else:
                key_set = bool(opt.api_key)
            models.append(
                {
                    "id": opt.id,
                    "label": opt.label,
                    "kind": opt.kind,
                    "base_url": opt.base_url,
                    "model": opt.model,
                    "timeout_seconds": opt.timeout_seconds,
                    "key_set": key_set,
                    "active_tickets": active_tickets,
                    **({"tickets": tickets_info} if tickets_info is not None else {}),
                    "reasoning_effort": opt.reasoning_effort,
                    "efforts": effort_levels(PROVIDER_HOSTS.get(_host_of(opt.base_url), ""), opt.model)
                    if opt.kind == "cloud"
                    else [],
                    "tor": opt.tor,
                }
            )
        return models

    def _tokens_payload(self) -> dict[str, list[dict[str, Any]]]:
        """All known tokens per chain (built-ins + added) for the page's runtime setup."""
        builtins = builtin_tokens()
        chains = sorted(set(KNOWN_CHAINS) | {t.chain_id for t in builtins} | {t.chain_id for t in self._custom_tokens})
        out: dict[str, list[dict[str, Any]]] = {}
        for cid in chains:
            entries: list[dict[str, Any]] = []
            for t in builtins:
                if t.chain_id == cid and is_builtin_listed(t):
                    entries.append(
                        {
                            "symbol": t.symbol,
                            "address": t.address,
                            "decimals": t.decimals,
                            "name": t.name or BUILTIN_TOKEN_NAMES.get(t.symbol, ""),
                            # Only ETH and USDC are fixed; a built-in the user added back can be removed again.
                            "builtin": t.symbol.upper() in DEFAULT_LISTED_SYMBOLS,
                        }
                    )
            for t in self._custom_tokens:
                if t.chain_id == cid:
                    entries.append(
                        {
                            "symbol": t.symbol,
                            "address": t.address,
                            "decimals": t.decimals,
                            "name": t.name,
                            "builtin": False,
                        }
                    )
            out[str(cid)] = entries
        return out

    def _tools_payload(self) -> list[dict[str, Any]]:
        """Settings -> Tools: every planner tool, its kind, plain-English description and on/off state."""
        enabled = self.policy.enabled_tools
        out: list[dict[str, Any]] = []
        for name in TOOLS.names():
            spec = TOOLS.get(name).spec
            out.append(
                {
                    "name": name,
                    "kind": spec.exec_class,
                    "description": _TOOL_EXPLANATIONS.get(name, spec.description),
                    "enabled": enabled is None or name in enabled,
                }
            )
        return out

    def _publish_page_setup(self) -> None:
        if not hasattr(self.bridge, "set_runtime_setup"):
            return
        with self._setup_lock:
            policy_caps = {
                sym: {
                    "per_request": str(cap.per_request),
                    "per_recipient": str(cap.per_recipient),
                }
                for sym, cap in self.policy.caps.items()
            }
            auto_approve_limit = {
                sym: str(lim) for sym, lim in self.policy.auto_approve_limit.items()
            }
            self.bridge.set_runtime_setup(
                cloud_threshold=self.cloud_threshold,
                cloud_planner_ask=self.cloud_planner_ask,
                planner_mode=self.planner_mode,
                receipt_source=self.receipt_source,
                network=self._network_payload(),
                allow_remote_extractor=self.allow_remote_extractor,
                ask_before_every_signing=self.ask_before_every_signing,
                models=self._cloud_setup_models(),
                local_models=self._local_setup_models(),
                permit_expiry_seconds=self.policy.permit_expiry_seconds,
                max_permit_deadline_seconds=self.policy.max_permit_deadline_seconds,
                permit_expiry_mode=getattr(self.policy, "permit_expiry_mode", "default"),
                policy_caps=policy_caps,
                auto_approve_limit=auto_approve_limit,
                address_book=dict(self._fallback_address_book),
                address_books={cid: dict(book) for cid, book in self._address_books.items()},
                blocklist=list(self.blocklist),
                tokens=self._tokens_payload(),
                page_defaults=dict(self._page_defaults),
                tools=self._tools_payload(),
                **(
                    {"helios": {"ok": self.helios_status[0], "detail": self.helios_status[1]}}
                    if self.helios_status is not None
                    else {}
                ),
            )

    def _address_book_for(self, chain_id: Any) -> dict[str, str]:
        if isinstance(chain_id, int) and not isinstance(chain_id, bool) and chain_id in self._address_books:
            return self._address_books[chain_id]
        if chain_id == MAINNET_CHAIN_ID:
            return {}  # never the default book (Anvil's public test-key accounts) on mainnet
        return self._fallback_address_book

    def _use_address_book_for(self, chain_id: Any) -> None:
        """Make the given network's address book the one this run uses."""
        book = self._address_book_for(chain_id)
        if book is not self.address_book and book != self.address_book:
            self.address_book = dict(book)
            screening.configure_vocab(self.address_book.keys())
        else:
            self.address_book = dict(book)

    def _app_info_bundle_for_run(
        self,
        *,
        account: str,
        chain_id: int,
        rpc_opt: Any,
        rpc_verified: Optional[bool],
        exchange_opt: Any,
        search_opt: Any,
        local_opt: Any,
        cloud_opt: Any,
        reader: str,
        ask_before_every_signing: Optional[bool] = None,
    ) -> tuple[str, dict[str, str], str]:
        """Return (doc_0_text, local_slots, static_doc_0_text) for this run.

        When reader == 'cloud', doc_0_text is the zero-fingerprint static template
        so no user/session/wallet/contact data leaves the machine.
        """
        enabled = self.policy.enabled_tools
        tools: list[tuple[str, str, str]] = []
        for name in TOOLS.names():
            if enabled is not None and name not in enabled:
                continue
            spec = TOOLS.get(name).spec
            tools.append((name, spec.exec_class, spec.description))
        all_tokens = default_token_list().all()
        chain_tokens = [t for t in all_tokens if t.chain_id == chain_id]
        if not chain_tokens and chain_id == 31337:
            chain_tokens = [t for t in all_tokens if t.chain_id == 1]  # Anvil forks mainnet
        on_chain = list(dict.fromkeys(["ETH", *[t.symbol for t in chain_tokens]]))
        token_addresses = {t.symbol: t.address for t in chain_tokens if t.address}
        spender_map = default_spenders_for_chain(chain_id)
        effective_exchange_router = _resolve_exchange_router(exchange_opt, chain_id, spender_map)

        def _model(o: Any) -> Optional[str]:
            return f"{o.label} (model id {o.model})" if o is not None else None

        info = AppInfoInputs(
            account=account,
            chain_id=chain_id,
            wallet_name=str(getattr(self.bridge, "wallet_name", "") or ""),
            rpc_label=rpc_opt.label if rpc_opt is not None else "",
            rpc_kind="remote" if getattr(rpc_opt, "kind", "") == "remote" else "local",
            rpc_verified=rpc_verified,
            rpc_options=[
                f"{o.label} (chain id {o.chain_id})" if o.chain_id is not None else o.label for o in self._rpc_options
            ],
            exchange_label=getattr(exchange_opt, "label", None),
            exchange_router=effective_exchange_router,
            search_label=getattr(search_opt, "label", None),
            planner_mode=self.planner_mode,
            receipt_source=self.receipt_source,
            network_mode=getattr(self.network, "mode", None),
            own_ip_fallback=getattr(self.network, "own_ip_fallback", None),
            local_model=_model(local_opt),
            cloud_model=_model(cloud_opt),
            cloud_kind=(
                "OA chat (Open Anonymity tickets)" if getattr(cloud_opt, "kind", None) == "oa"
                else "Normal API" if cloud_opt is not None else None
            ),
            cloud_effort=getattr(cloud_opt, "reasoning_effort", None),
            model_options=[f"{o.label} ({o.kind})" for o in self._model_options],
            reader=reader,
            cloud_threshold=self.cloud_threshold,
            cloud_planner_ask=self.cloud_planner_ask,
            allow_remote_extractor=self.allow_remote_extractor,
            ask_before_every_signing=(
                self.ask_before_every_signing
                if ask_before_every_signing is None
                else ask_before_every_signing
            ),
            permit_expiry_seconds=self.policy.permit_expiry_seconds,
            max_permit_deadline_seconds=self.policy.max_permit_deadline_seconds,
            permit_expiry_mode=getattr(self.policy, "permit_expiry_mode", "default"),
            caps=caps_view(self.policy),
            auto_approve={str(k): format_amount(v) for k, v in (self.policy.auto_approve_limit or {}).items()},
            tools=tools,
            tokens=on_chain,
            token_addresses=token_addresses,
            contacts=[],
            spenders=sorted(spender_map.keys()),
            spender_addresses=dict(sorted(spender_map.items())),
            exchanges=[
                o.label for o in self._exchange_options if _exchange_matches_chain(o.chain_id, chain_id)
            ],
        )
        slots = build_app_info_slots(info)
        static_doc = build_static_app_info()
        doc_text = static_doc if reader == "cloud" else build_app_info(info)
        return doc_text, slots, static_doc

    def _app_info_for_run(
        self,
        *,
        account: str,
        chain_id: int,
        rpc_opt: Any,
        rpc_verified: Optional[bool],
        exchange_opt: Any,
        search_opt: Any,
        local_opt: Any,
        cloud_opt: Any,
        reader: str,
        ask_before_every_signing: Optional[bool] = None,
    ) -> str:
        """The app information document for this run (read by product_info and legacy doc_search on <doc_0>)."""
        doc_text, _slots, _static_doc = self._app_info_bundle_for_run(
            account=account,
            chain_id=chain_id,
            rpc_opt=rpc_opt,
            rpc_verified=rpc_verified,
            exchange_opt=exchange_opt,
            search_opt=search_opt,
            local_opt=local_opt,
            cloud_opt=cloud_opt,
            reader=reader,
            ask_before_every_signing=ask_before_every_signing,
        )
        return doc_text

    def list_models_for_page(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        """Models a provider offers now, from its own endpoint (see model_catalog).

        target is "oa" (OA chat) or a provider name (gemini, openai, xai, anthropic). The key is the one the
        page sent with the request (pasted, not saved yet), else the key of a configured option for
        that provider, else the provider's environment variable. With no key at all, the list is the
        one from the provider's documentation (model_directory.py). Only fixed hosts are asked.
        """
        target = msg.get("target")
        if target == "oa":
            return list_oa_models()
        if not isinstance(target, str) or target not in PROVIDER_ENDPOINTS:
            raise _err("bad_setup", f"target must be oa or one of {sorted(PROVIDER_ENDPOINTS)}")
        raw_key = msg.get("api_key")
        key = raw_key.strip() if isinstance(raw_key, str) and raw_key.strip() else None
        if key is not None and (len(key) > 512 or any(c.isspace() for c in key)):
            raise _err("bad_setup", "api_key is not a valid key")
        if key is None:
            for opt in self._model_options:
                if opt.kind == "cloud" and opt.api_key and PROVIDER_HOSTS.get(_host_of(opt.base_url)) == target:
                    key = opt.api_key
                    break
        if key is None:
            env_name = CLOUD_PROVIDERS.get(target, {}).get("api_key_env")
            key = _get_api_key(env_name) if env_name else None
        if key is None:
            # No key yet: the models the provider's documentation lists (model_directory.py).
            return documented_models(target)
        ep_host = _host_of(PROVIDER_ENDPOINTS[target]["url"])
        if self.network.mode == "tor" and ep_host and (
            ep_host in self._tor_impossible_hosts() or net_transport.is_tor_impossible(ep_host)
        ):
            # The live list can't be fetched over Tor: show the documented list instead (no network),
            # marked so the page can say why it is not the live list for this key.
            docs = documented_models(target)
            if docs:
                return [{**m, "source": "docs_tor"} for m in docs]
            name = format_host_name(ep_host)
            raise ModuleError(
                "net.transport",
                "tor_impossible",
                f"{name} doesn't work over Tor; you'll be asked when a prompt needs it.",
                {"host": ep_host, "purpose": "model list"},
            )
        return list_provider_models(target, key)

    def _rpc_option_for_chain(self, chain_id: Any) -> Optional[RpcOption]:
        """The configured node for `chain_id` (the default first, usable keys only, Tor-capable under Tor)."""
        if isinstance(chain_id, bool) or not isinstance(chain_id, int):
            return None
        default_opt = self._rpc_by_id.get(self._rpc_default)
        ordered = ([default_opt] if default_opt is not None else []) + [
            o for o in self._rpc_options if default_opt is None or o.id != default_opt.id
        ]
        matching = [o for o in ordered if o.chain_id == chain_id and (not o.api_key_env or o.api_key)]
        if not matching:
            return None
        if self.network.mode == "tor":
            tor_ok = [o for o in matching if o.tor is not False]
            if tor_ok:
                return tor_ok[0]
        return matching[0]

    def _rpc_client_for_chain(self, chain_id: int) -> RpcClient:
        """Return the configured RPC client for `chain_id`, or raise unknown_chain."""
        opt_for_chain = self._rpc_option_for_chain(chain_id)
        if opt_for_chain is not None:
            return self._get_rpc_client(opt_for_chain)
        default_opt = self._rpc_by_id.get(self._rpc_default)
        ordered: list[RpcOption] = []
        if default_opt is not None:
            ordered.append(default_opt)
        for opt in self._rpc_options:
            if default_opt is None or opt.id != default_opt.id:
                ordered.append(opt)

        untyped = [
            o for o in ordered
            if o.chain_id is None and (not o.api_key_env or o.api_key)
        ]
        for opt in untyped:
            client = self._get_rpc_client(opt)
            try:
                rpc_cid = check_rpc_chain_id(client)
            except ModuleError as exc:
                raise _err("rpc_error", f"RPC error checking chain id: {exc.message}") from exc
            except Exception as exc:
                raise _err("rpc_error", f"RPC error checking chain id: {type(exc).__name__}") from exc
            if rpc_cid == chain_id:
                return client

        raise _err(
            "unknown_chain",
            f"No RPC node is configured for {chain_name(chain_id)} (chain {chain_id}).",
            chain_id=chain_id,
        )

    def _lookup_erc20_token(self, chain_id: Any, address: Any) -> dict[str, Any]:
        """Read and validate ERC-20 metadata on-chain via the configured RPC for `chain_id`."""
        if isinstance(chain_id, bool) or not isinstance(chain_id, int) or chain_id <= 0:
            raise _err("unknown_chain", "chain_id must be a positive integer")
        try:
            checksum_addr = to_checksum_address(address)
        except ModuleError as exc:
            raise _err("bad_address", exc.message) from exc

        rpc_client = self._rpc_client_for_chain(chain_id)

        builtins = [t for t in builtin_tokens() if t.chain_id == chain_id]
        with self._setup_lock:
            added_on_chain = [t for t in self._custom_tokens if t.chain_id == chain_id]

        addr_low = checksum_addr.lower()
        # A hidden built-in (WETH, USDT, DAI until the user adds it) may be added back by its address.
        hidden_match = next(
            (b for b in builtins if b.address is not None and b.address.lower() == addr_low and not is_builtin_listed(b)),
            None,
        )
        for existing in (*builtins, *added_on_chain):
            if existing is hidden_match:
                continue
            if existing.address is not None and existing.address.lower() == addr_low:
                raise _err(
                    "token_exists",
                    f"This token ({existing.symbol}) is already in the list for {chain_name(chain_id)}.",
                    chain_id=chain_id,
                    address=checksum_addr,
                )

        if len(added_on_chain) >= MAX_CUSTOM_TOKENS_PER_CHAIN:
            raise _err(
                "too_many_tokens",
                f"At most {MAX_CUSTOM_TOKENS_PER_CHAIN} custom tokens can be added on {chain_name(chain_id)}.",
                chain_id=chain_id,
            )

        try:
            code = rpc_client.call("eth_getCode", [checksum_addr, "latest"])
        except ModuleError as exc:
            raise _err("rpc_error", f"RPC error checking contract code: {exc.message}") from exc
        except Exception as exc:
            raise _err("rpc_error", f"RPC error checking contract code: {type(exc).__name__}") from exc

        if not isinstance(code, str) or code.strip().lower() in ("", "0x", "0x0") or len(code.strip()) <= 2:
            raise _err(
                "no_contract",
                f"No contract found at {checksum_addr} on {chain_name(chain_id)}.",
                chain_id=chain_id,
                address=checksum_addr,
            )

        def _eth_call_erc20(selector: str, what: str, *, required: bool) -> Optional[str]:
            try:
                res = rpc_client.call("eth_call", [{"to": checksum_addr, "data": selector}, "latest"])
            except ModuleError as exc:
                msg_low = (exc.message or "").lower()
                if exc.code == "rpc_error" and any(
                    m in msg_low
                    for m in ("revert", "invalid opcode", "out of gas", "execution", "bad instruction", "not implemented")
                ):
                    if required:
                        raise _err(
                            "not_erc20",
                            f"Contract at {checksum_addr} does not implement ERC-20 {what}().",
                        ) from exc
                    return None
                if not required:
                    return None
                raise _err("rpc_error", f"RPC error reading {what}(): {exc.message}") from exc
            except Exception as exc:
                if not required:
                    return None
                raise _err("rpc_error", f"RPC error reading {what}(): {type(exc).__name__}") from exc
            return res if isinstance(res, str) else None

        sym_hex = _eth_call_erc20(_ERC20_SEL_SYMBOL, "symbol", required=True)
        dec_hex = _eth_call_erc20(_ERC20_SEL_DECIMALS, "decimals", required=True)
        name_hex = _eth_call_erc20(_ERC20_SEL_NAME, "name", required=False)

        raw_sym = decode_abi_string_or_bytes32(sym_hex)
        if raw_sym is None:
            raise _err("not_erc20", f"Contract at {checksum_addr} did not return a readable ERC-20 symbol().")
        try:
            symbol = validate_token_symbol(raw_sym)
        except ModuleError as exc:
            raise _err("bad_symbol", exc.message) from exc

        raw_dec = decode_abi_uint8_decimals(dec_hex)
        if raw_dec is None:
            raise _err("not_erc20", f"Contract at {checksum_addr} did not return a readable ERC-20 decimals().")
        try:
            decimals = validate_token_decimals(raw_dec)
        except ModuleError as exc:
            raise _err("bad_decimals", exc.message) from exc

        raw_name = decode_abi_string_or_bytes32(name_hex) if name_hex is not None else None
        token_name = clean_token_name(raw_name or "")

        taken_syms = {t.symbol.upper() for t in (*builtins, *added_on_chain)} | {"ETH"}
        if hidden_match is None and symbol.upper() in taken_syms:
            known = next((b for b in builtins if b.symbol.upper() == symbol.upper() and b.address), None)
            hint = f" The known {known.symbol} on this network is {known.address}." if known and not is_builtin_listed(known) else ""
            raise _err(
                "symbol_taken",
                f"Symbol {symbol} is already used by another token on {chain_name(chain_id)}.{hint}",
                chain_id=chain_id,
                symbol=symbol,
            )

        return {
            "chain_id": chain_id,
            "address": checksum_addr,
            "symbol": symbol,
            "name": token_name,
            "decimals": decimals,
        }

    def lookup_token_for_page(self, msg: dict[str, Any]) -> dict[str, Any]:
        """Handle a page 'token_lookup' request off the event loop."""
        return self._lookup_erc20_token(msg.get("chain_id"), msg.get("address"))

    def apply_page_setup(self, msg: dict[str, Any]) -> str:
        """Apply cloud key and routing options sent from the temporary page panel.

        The API key is kept in memory and, when the model names an environment
        variable, in that variable and the gitignored .env file. It is never
        written into the settings JSON.
        """
        if not isinstance(msg, dict):
            raise _err("bad_setup", "setup must be an object")

        threshold = msg.get("cloud_threshold", self.cloud_threshold)
        if isinstance(threshold, bool) or not isinstance(threshold, int) or not 1 <= threshold <= 10000:
            raise _err("bad_setup", "cloud_threshold must be an integer from 1 to 10000")
        for flag in ("cloud_planner_ask", "allow_remote_extractor", "ask_before_every_signing"):
            if flag in msg and not isinstance(msg[flag], bool):
                raise _err("bad_setup", f"{flag} must be true or false")
        if "planner_mode" in msg and msg.get("planner_mode") is not None and msg["planner_mode"] not in PLANNER_MODES:
            raise _err("bad_setup", f"planner_mode must be one of {list(PLANNER_MODES)}")
        if "receipt_source" in msg and msg.get("receipt_source") is not None and msg["receipt_source"] not in RECEIPT_SOURCES:
            raise _err("bad_setup", f"receipt_source must be one of {list(RECEIPT_SOURCES)}")
        new_network: Optional[net_transport.NetworkSettings] = None
        if msg.get("network_mode") is not None or msg.get("own_ip_fallback") is not None:
            try:
                new_network = net_transport.parse_network_settings(
                    {
                        "mode": msg.get("network_mode") or self.network.mode,
                        "socks": self.network.socks,
                        "own_ip_fallback": msg.get("own_ip_fallback") or self.network.own_ip_fallback,
                    }
                )
            except ModuleError as exc:
                raise _err("bad_setup", exc.message) from exc
        new_address_book: Optional[dict[str, str]] = (
            _parse_address_book_setup(msg["address_book"])
            if "address_book" in msg
            else None
        )
        new_blocklist: Optional[list[str]] = None
        if "blocklist" in msg:
            try:
                new_blocklist = parse_blocklist(msg["blocklist"])
            except ModuleError as exc:
                raise _err("bad_setup", exc.message) from exc
        book_chain_id: Optional[int] = None
        if "address_book_chain_id" in msg and msg.get("address_book_chain_id") is not None:
            raw_cid = msg.get("address_book_chain_id")
            if isinstance(raw_cid, bool) or not isinstance(raw_cid, int) or raw_cid <= 0:
                raise _err("bad_setup", "address_book_chain_id must be a positive chain id")
            book_chain_id = raw_cid if raw_cid in self._address_books else None

        target: Optional[ModelOption] = None
        create_id: Optional[str] = None
        raw_cloud = msg.get("cloud_model")
        if raw_cloud is not None:
            if not isinstance(raw_cloud, str) or not raw_cloud.strip():
                raise _err("bad_setup", "cloud_model must be a non-empty string")
            cloud_id_raw = raw_cloud.strip()
            target = self._model_by_id.get(cloud_id_raw)
            if target is not None and target.kind not in CLOUD_KINDS:
                raise _err("bad_setup", "cloud_model must be a configured cloud model")
            if target is None:
                if _MODEL_ID_RE.fullmatch(cloud_id_raw) is None:
                    raise _err("bad_setup", "cloud_model id is not valid")
                create_id = cloud_id_raw
        elif self._cloud_model_default is not None:
            target = self._model_by_id.get(self._cloud_model_default)

        new_secret: Optional[str] = None
        clear_secret = msg.get("clear_api_key") is True
        if "api_key" in msg and msg.get("api_key") not in (None, ""):
            raw_key = msg.get("api_key")
            if not isinstance(raw_key, str):
                raise _err("bad_setup", "api_key must be a string")
            cleaned = raw_key.strip()
            if not cleaned or any(ch in cleaned for ch in ("\r", "\n", "\x00")) or len(cleaned) > 4096:
                raise _err("bad_setup", "api_key must be a single line")
            new_secret = cleaned
            clear_secret = False

        ticket_code: Optional[str] = None
        clear_tickets = msg.get("clear_ticket_code") is True
        if "ticket_code" in msg and msg.get("ticket_code") not in (None, ""):
            raw_code = msg.get("ticket_code")
            if not isinstance(raw_code, str):
                raise _err("bad_setup", "ticket_code must be a string")
            cleaned_code = raw_code.strip()
            if not cleaned_code or any(ch in cleaned_code for ch in ("\r", "\n", "\x00")) or len(cleaned_code) > 4096:
                raise _err("bad_setup", "ticket_code must be a single line")
            ticket_code = cleaned_code
            clear_tickets = False

        new_opt: Optional[ModelOption] = None
        new_client: Any = None
        if create_id is not None:
            raw_model = msg.get("model")
            raw_url = msg.get("base_url")
            if not isinstance(raw_model, str) or not raw_model.strip():
                raise _err("bad_setup", "model is required to add a cloud model")
            if not isinstance(raw_url, str) or not raw_url.strip():
                raise _err("bad_setup", "base_url is required to add a cloud model")
            # Ids the page builds: "oa-<model>" (OA chat; "zkapi-<model>" before 4 Dec 2026), anything
            # else a Normal API model.
            creating_oa = create_id.startswith(("oa-", "zkapi-")) or ticket_code is not None
            raw_provider = msg.get("provider")
            provider: Optional[dict[str, str]] = None
            if raw_provider is not None:
                if not isinstance(raw_provider, str) or raw_provider.strip() not in CLOUD_PROVIDERS:
                    raise _err("bad_setup", f"provider must be one of {sorted(CLOUD_PROVIDERS)}")
                if creating_oa:
                    raise _err("bad_setup", "OA chat models do not take a provider; choose the model id instead")
                provider = CLOUD_PROVIDERS[raw_provider.strip()]
            if not creating_oa and new_secret is None:
                raise _err("bad_setup", "api_key is required to add a cloud model")
            if creating_oa and ticket_code is None:
                raise _err("bad_setup", "ticket_code is required to add an OA chat model")
            timeout = float(CLOUD_TIMEOUT_SECONDS)
            if "timeout_seconds" in msg:
                raw_timeout = msg.get("timeout_seconds")
                if (
                    isinstance(raw_timeout, bool)
                    or not isinstance(raw_timeout, (int, float))
                    or isinstance(raw_timeout, float) and not math.isfinite(raw_timeout)
                    or raw_timeout < 5
                    or raw_timeout > 900
                ):
                    raise _err("bad_setup", "timeout_seconds must be a number from 5 to 900")
                timeout = float(raw_timeout)
            model_name = raw_model.strip()
            base_url = raw_url.strip()
            if creating_oa:
                label = f"{model_name} via OA chat (Open Anonymity)"
                new_client = None
                new_opt = ModelOption(
                    id=create_id,
                    label=label,
                    kind="oa",
                    base_url=base_url,
                    model=model_name,
                    tickets_env="OA_TICKETS_FILE",
                    timeout_seconds=timeout,
                )
            else:
                if provider is not None:
                    label = f"{provider['label']}: {model_name} (cloud)"
                    key_env = provider["api_key_env"]
                else:
                    label = "Gemini Flash (cloud)" if create_id == "gemini-flash" else model_name
                    key_env = _DEFAULT_CLOUD_ENV
                new_opt = ModelOption(
                    id=create_id,
                    label=label,
                    kind="cloud",
                    base_url=base_url,
                    model=model_name,
                    api_key_env=key_env,
                    timeout_seconds=timeout,
                    api_key=new_secret,
                )
                new_client = make_llm_for_option(new_opt)
            target = new_opt
        elif target is not None and any(
            k in msg for k in ("model", "base_url", "timeout_seconds", "api_key", "clear_api_key", "ticket_code", "clear_ticket_code", "reasoning_effort")
        ):
            if target.kind == "oa" and (new_secret is not None or clear_secret):
                raise _err("bad_setup", "OA chat models use a tickets file, not an API key")
            if target.kind != "oa" and (ticket_code is not None or clear_tickets):
                raise _err("bad_setup", "ticket_code is only allowed for OA chat models")
            model_name = target.model
            base_url = target.base_url
            timeout = target.timeout_seconds
            api_key = None if clear_secret else target.api_key
            if "model" in msg:
                raw_model = msg.get("model")
                if not isinstance(raw_model, str) or not raw_model.strip():
                    raise _err("bad_setup", "model must be a non-empty string")
                model_name = raw_model.strip()
            if "base_url" in msg:
                raw_url = msg.get("base_url")
                if not isinstance(raw_url, str) or not raw_url.strip():
                    raise _err("bad_setup", "base_url must be a non-empty string")
                base_url = raw_url.strip()
            if "timeout_seconds" in msg:
                raw_timeout = msg.get("timeout_seconds")
                if (
                    isinstance(raw_timeout, bool)
                    or not isinstance(raw_timeout, (int, float))
                    or isinstance(raw_timeout, float) and not math.isfinite(raw_timeout)
                    or raw_timeout < 5
                    or raw_timeout > 900
                ):
                    raise _err("bad_setup", "timeout_seconds must be a number from 5 to 900")
                timeout = float(raw_timeout)
            if new_secret is not None:
                api_key = new_secret
            new_label = target.label
            if model_name != target.model and target.model and target.model in target.label:
                # Labels the app wrote name the model ("... via OA chat", "OpenAI: <model> (cloud)").
                new_label = target.label.replace(target.model, model_name)
            new_opt = replace(
                target,
                label=new_label,
                model=model_name,
                base_url=base_url,
                timeout_seconds=timeout,
                api_key=api_key,
            )
            if target.kind == "cloud":
                new_client = make_llm_for_option(new_opt)

        if new_opt is not None and new_opt.kind == "cloud":
            allowed = effort_levels(PROVIDER_HOSTS.get(_host_of(new_opt.base_url), ""), new_opt.model)
            effort = new_opt.reasoning_effort
            if "reasoning_effort" in msg:
                raw_effort = msg.get("reasoning_effort")
                if raw_effort in (None, ""):
                    effort = None
                elif not isinstance(raw_effort, str) or raw_effort not in allowed:
                    raise _err(
                        "bad_setup",
                        f"reasoning_effort for {new_opt.model} must be one of {allowed}" if allowed
                        else f"{new_opt.model} does not take a reasoning effort here",
                    )
                else:
                    effort = raw_effort
            elif effort is not None and effort not in allowed:
                effort = None  # the new model does not take the old value
            if effort != new_opt.reasoning_effort:
                new_opt = replace(new_opt, reasoning_effort=effort)
                new_client = make_llm_for_option(new_opt)
        elif "reasoning_effort" in msg and msg.get("reasoning_effort") not in (None, ""):
            raise _err("bad_setup", "reasoning_effort applies to a Normal API (cloud) model only")

        local_opt_new: Optional[ModelOption] = None
        if "local_model" in msg and msg.get("local_model") is not None:
            local_opt_new = self._parse_local_model_setup(msg.get("local_model"))

        policy_updated = False
        new_policy: Optional[PolicyConfig] = None
        if "policy_caps" in msg or "auto_approve_limit" in msg or "permit_expiry_seconds" in msg or "permit_expiry_mode" in msg or "enabled_tools" in msg:
            raw_caps = msg.get("policy_caps", self.policy.caps)
            # Settings -> Tools: the tools the planner may use (all of them: no restriction, saved as null).
            raw_enabled: Optional[set[str]] = self.policy.enabled_tools
            if "enabled_tools" in msg:
                listed = msg.get("enabled_tools")
                if listed is None:
                    raw_enabled = None
                else:
                    if not isinstance(listed, list) or not all(isinstance(t, str) for t in listed):
                        raise _err("bad_setup", "enabled_tools must be a list of tool names")
                    known = set(TOOLS.names())
                    unknown = sorted(set(listed) - known)
                    if unknown:
                        raise _err("bad_setup", f"unknown tools: {', '.join(unknown)}")
                    raw_enabled = None if set(listed) == known else set(listed)
            raw_auto = msg.get("auto_approve_limit", self.policy.auto_approve_limit)
            raw_expiry = msg.get("permit_expiry_seconds", self.policy.permit_expiry_seconds)
            raw_expiry_mode = msg.get("permit_expiry_mode", getattr(self.policy, "permit_expiry_mode", "default"))
            try:
                new_policy = PolicyConfig.model_validate(
                    {
                        "caps": raw_caps,
                        "auto_approve_limit": raw_auto,
                        "slippage_default_bps": self.policy.slippage_default_bps,
                        "slippage_max_bps": self.policy.slippage_max_bps,
                        "enabled_tools": raw_enabled,
                        "max_permit_deadline_seconds": self.policy.max_permit_deadline_seconds,
                        "permit_expiry_seconds": raw_expiry,
                        "permit_expiry_mode": raw_expiry_mode,
                    }
                )
            except ModuleError as exc:
                raise _err("bad_setup", exc.message) from exc
            # No limit on the expiry the user sets (4 Dec 2026); only a warning above 24 hours.
            if new_policy.permit_expiry_seconds > _LONG_PERMIT_EXPIRY_SECONDS:
                log.warning(
                    "Permit expiry set to %s s (more than 24 hours): a long expiry gives a wrongly approved "
                    "spender longer to use the permission",
                    new_policy.permit_expiry_seconds,
                )
            for sym, auto_lim in sorted(new_policy.auto_approve_limit.items()):
                cap = new_policy.caps.get(sym)
                if cap is None:
                    continue
                if auto_lim >= cap.per_request or auto_lim >= cap.per_recipient:
                    raise _err(
                        "bad_setup",
                        (
                            f"{sym}: auto-approve limit ({auto_lim}) must be strictly below both caps "
                            f"(per-request {cap.per_request}, per-recipient {cap.per_recipient})"
                        ),
                    )
            policy_updated = True

        has_search_id = "search" in msg and msg.get("search") is not None
        has_search_key = "search_api_key" in msg and msg.get("search_api_key") not in (None, "")
        if "clear_search_api_key" in msg and not isinstance(msg.get("clear_search_api_key"), bool):
            raise _err("bad_setup", "clear_search_api_key must be true or false")
        clear_search_secret = msg.get("clear_search_api_key") is True
        search_target: Optional[SearchOption] = None
        new_search_secret: Optional[str] = None
        if has_search_id or has_search_key or clear_search_secret:
            raw_search = msg.get("search")
            if not isinstance(raw_search, str) or not raw_search.strip():
                raise _err("bad_setup", "search must be a non-empty string")
            search_id_clean = raw_search.strip()
            search_target = self._search_by_id.get(search_id_clean)
            if search_target is None:
                raise _err("bad_setup", f"unknown search option: {search_id_clean!r}")
            if search_target.kind != "tavily":
                raise _err("bad_setup", f"search option {search_id_clean!r} does not use an API key")
            if has_search_key:
                raw_skey = msg.get("search_api_key")
                if not isinstance(raw_skey, str):
                    raise _err("bad_setup", "search_api_key must be a string")
                cleaned_skey = raw_skey.strip()
                if (
                    not cleaned_skey
                    or any(ch in cleaned_skey for ch in ("\r", "\n", "\x00"))
                    or len(cleaned_skey) > 4096
                ):
                    raise _err("bad_setup", "search_api_key must be a single line")
                new_search_secret = cleaned_skey
                clear_search_secret = False

        if "add_token" in msg and "remove_token" in msg:
            raise _err("bad_setup", "cannot add and remove a token in the same setup request")

        add_token_obj: Optional[Token] = None
        if "add_token" in msg and msg.get("add_token") is not None:
            raw_add = msg.get("add_token")
            if not isinstance(raw_add, dict):
                raise _err("bad_setup", "add_token must be an object")
            extra_add = set(raw_add) - {"chain_id", "address", "symbol", "decimals", "name"}
            if extra_add:
                raise _err("bad_setup", f"add_token has unexpected fields: {sorted(extra_add)}")
            add_cid = raw_add.get("chain_id")
            if isinstance(add_cid, bool) or not isinstance(add_cid, int) or add_cid <= 0:
                raise _err("unknown_chain", "add_token.chain_id must be a positive integer")
            try:
                add_addr = to_checksum_address(raw_add.get("address"))
                add_sym = validate_token_symbol(raw_add.get("symbol"))
                add_dec = validate_token_decimals(raw_add.get("decimals"))
            except ModuleError as exc:
                raise _err(exc.code, exc.message) from exc
            live = self._lookup_erc20_token(add_cid, add_addr)
            if live["symbol"] != add_sym or live["decimals"] != add_dec:
                raise _err(
                    "token_changed",
                    (
                        f"Contract metadata changed on chain: expected {add_sym} ({add_dec} decimals), "
                        f"got {live['symbol']} ({live['decimals']} decimals)."
                    ),
                )
            add_token_obj = Token(
                symbol=live["symbol"],
                chain_id=add_cid,
                address=live["address"],
                decimals=live["decimals"],
                name=live["name"],
                supports_permit=False,
                approve_zero_first=False,
                verified=False,
            )

        remove_token_target: Optional[tuple[int, str]] = None
        if "remove_token" in msg and msg.get("remove_token") is not None:
            raw_rem = msg.get("remove_token")
            if not isinstance(raw_rem, dict):
                raise _err("bad_setup", "remove_token must be an object")
            extra_rem = set(raw_rem) - {"chain_id", "address"}
            if extra_rem:
                raise _err("bad_setup", f"remove_token has unexpected fields: {sorted(extra_rem)}")
            rem_cid = raw_rem.get("chain_id")
            if isinstance(rem_cid, bool) or not isinstance(rem_cid, int) or rem_cid <= 0:
                raise _err("unknown_chain", "remove_token.chain_id must be a positive integer")
            try:
                rem_addr = to_checksum_address(raw_rem.get("address"))
            except ModuleError as exc:
                raise _err("bad_address", exc.message) from exc
            rem_builtin = next(
                (
                    b for b in builtin_tokens()
                    if b.chain_id == rem_cid and b.address is not None and b.address.lower() == rem_addr.lower()
                ),
                None,
            )
            if rem_builtin is not None and rem_builtin.symbol.upper() in DEFAULT_LISTED_SYMBOLS:
                raise _err("builtin_token", "ETH and USDC are always listed and cannot be removed.")
            if rem_builtin is not None and not is_builtin_listed(rem_builtin):
                raise _err(
                    "unknown_token",
                    f"Token {rem_addr} is not in the added tokens for {chain_name(rem_cid)}.",
                )
            with self._setup_lock:
                found_rem = rem_builtin is not None or any(
                    t.chain_id == rem_cid and t.address is not None and t.address.lower() == rem_addr.lower()
                    for t in self._custom_tokens
                )
            if not found_rem:
                raise _err(
                    "unknown_token",
                    f"Token {rem_addr} is not in the added tokens for {chain_name(rem_cid)}.",
                )
            remove_token_target = (rem_cid, rem_addr)

        # Everything that can still fail runs here, before anything below is assigned (T-H16): a rejected
        # save must leave the old policy, switches and lists in force.
        hidden_builtin_add: Optional[Token] = None
        if add_token_obj is not None:
            hidden_builtin_add = next(
                (
                    b for b in builtin_tokens()
                    if b.chain_id == add_token_obj.chain_id and b.address is not None
                    and add_token_obj.address is not None
                    and b.address.lower() == add_token_obj.address.lower() and not is_builtin_listed(b)
                ),
                None,
            )
            if hidden_builtin_add is None:
                with self._setup_lock:
                    self._check_custom_token_fits(add_token_obj)
        oa_redeem_note = ""
        env_failed = False
        if new_opt is not None and target is not None:
            if clear_tickets and target.kind == "oa":
                tickets_env = target.tickets_env or "OA_TICKETS_FILE"
                os.environ.pop(tickets_env, None)
                try:
                    self._write_env_secret(tickets_env, None)
                except OSError:
                    env_failed = True
                    log.warning("page setup could not clear %s from env file", tickets_env)
                existing_client = self._llm_clients.get(target.id)
                if isinstance(existing_client, OaChatLlm):
                    existing_client._active_key = None
                    existing_client._active_client = None
                    existing_client._expires_at_unix = None
                oa_redeem_note = "Settings saved. Tickets unbound."
            elif ticket_code is not None and target.kind == "oa":
                tickets_env = target.tickets_env or "OA_TICKETS_FILE"
                _, redeem_res = self._redeem_oa_ticket_code(ticket_code, tickets_env, model_id=target.id)
                self._register_secret(ticket_code)
                try:
                    from . import oa_tickets

                    total_active = oa_tickets.count_active_tickets(redeem_res.out_path)
                except Exception:  # noqa: BLE001
                    total_active = None
                if getattr(redeem_res, "already_redeemed", False):
                    oa_redeem_note = (
                        f"This ticket code was already redeemed ({total_active} active tickets ready)."
                        if total_active is not None
                        else "This ticket code was already redeemed; your existing tickets are ready."
                    )

        self.cloud_threshold = threshold
        if "cloud_planner_ask" in msg:
            self.cloud_planner_ask = bool(msg["cloud_planner_ask"])
        if "planner_mode" in msg and msg.get("planner_mode") is not None:
            self.planner_mode = str(msg["planner_mode"])
        if "receipt_source" in msg and msg.get("receipt_source") is not None:
            self.receipt_source = str(msg["receipt_source"])
        recheck_tor = False
        stop_helios = False
        if new_network is not None and new_network != self.network:
            mode_or_socks_changed = (
                new_network.mode != self.network.mode
                or new_network.socks != self.network.socks
            )
            with self._setup_lock:
                self.network = new_network
                net_transport.configure(new_network)
                if mode_or_socks_changed:
                    self._tor_check_seq += 1
                    self.tor_status = None
                    recheck_tor = new_network.mode == "tor"
                    stop_helios = new_network.mode == "tor"
        if stop_helios:
            self._helios.stop()
        if "allow_remote_extractor" in msg:
            self.allow_remote_extractor = bool(msg["allow_remote_extractor"])
        if "ask_before_every_signing" in msg:
            self.ask_before_every_signing = bool(msg["ask_before_every_signing"])
            if hasattr(self.bridge, "set_ask_before_every_signing"):
                self.bridge.set_ask_before_every_signing(self.ask_before_every_signing)
        blocklist_updated = False
        if new_blocklist is not None:
            self.blocklist = list(new_blocklist)
            blocklist_updated = True
            log.info("Page setup updated the blocklist (%d addresses)", len(new_blocklist))
        address_book_updated = False
        if new_address_book is not None:
            # The page edits the book of the network the wallet is on (address_book_chain_id).
            if book_chain_id is not None:
                self._address_books[book_chain_id] = dict(new_address_book)
            else:
                self._fallback_address_book = dict(new_address_book)
            self.address_book = dict(new_address_book)
            screening.configure_vocab(self.address_book.keys())
            address_book_updated = True
            log.info(
                "Page setup updated the address book for %s (%d contacts)",
                f"chain {book_chain_id}" if book_chain_id is not None else "the default book",
                len(new_address_book),
            )
        if new_policy is not None:
            old_policy = self.policy
            self.policy = new_policy
            self._auto_approver._policy = new_policy
            diff_parts: list[str] = []
            for sym in sorted(set(old_policy.caps) | set(new_policy.caps)):
                oc = old_policy.caps.get(sym)
                nc = new_policy.caps.get(sym)
                if oc != nc:
                    old_s = f"{oc.per_request}/{oc.per_recipient}" if oc is not None else "unset"
                    new_s = f"{nc.per_request}/{nc.per_recipient}" if nc is not None else "removed"
                    diff_parts.append(f"{sym} caps {old_s} -> {new_s}")
            for sym in sorted(set(old_policy.auto_approve_limit) | set(new_policy.auto_approve_limit)):
                oa = old_policy.auto_approve_limit.get(sym)
                na = new_policy.auto_approve_limit.get(sym)
                if oa != na:
                    old_s = str(oa) if oa is not None else "unset"
                    new_s = str(na) if na is not None else "removed"
                    diff_parts.append(f"{sym} auto_approve {old_s} -> {new_s}")
            if old_policy.permit_expiry_seconds != new_policy.permit_expiry_seconds:
                diff_parts.append(
                    f"permit expiry {old_policy.permit_expiry_seconds}s -> {new_policy.permit_expiry_seconds}s"
                )
            if getattr(old_policy, "permit_expiry_mode", "default") != new_policy.permit_expiry_mode:
                diff_parts.append(f"Permit2 expiry: {new_policy.permit_expiry_mode}")
            log.info(
                "Page setup updated policy: %s",
                "; ".join(diff_parts) if diff_parts else "no cap or limit changes",
            )

        api_key_cleared = False
        if new_opt is not None and target is not None:
            if create_id is not None:
                self._model_options = tuple(list(self._model_options) + [new_opt])
                self._cloud_model_default = new_opt.id
            else:
                self._model_options = tuple(new_opt if opt.id == target.id else opt for opt in self._model_options)
            self._model_by_id[target.id] = new_opt
            if new_client is not None:
                self._llm_clients[target.id] = new_client
            else:
                self._llm_clients.pop(target.id, None)
            if new_secret:
                self._register_secret(new_secret)
            if new_client is not None and (create_id is not None or self._cloud_model_default == target.id):
                self.cloud_llm = new_client
                self._cloud_llm_url = new_opt.base_url
            env_name = new_opt.api_key_env
            if env_name and (new_secret is not None or clear_secret):
                if clear_secret:
                    api_key_cleared = bool(target.api_key)
                    os.environ.pop(env_name, None)
                elif new_secret is not None:
                    os.environ[env_name] = new_secret
                try:
                    where = self._save_api_key_secret(env_name, None if clear_secret else new_secret)
                except OSError:
                    env_failed = True
                    log.warning("page setup could not update saved API key for %s", env_name)
                else:
                    dest = "system keystore" if where == "keystore" else (self._env_path or ".env")
                    if clear_secret:
                        log.info("Cleared saved API key in %s and %s", env_name, dest)
                    else:
                        log.info(
                            "Updated API key in %s and %s (not written to settings file)",
                            env_name,
                            dest,
                        )

        local_persist_ok = True
        local_persist_note = ""
        if local_opt_new is not None:
            self._model_options = tuple(
                local_opt_new if opt.id == local_opt_new.id else opt for opt in self._model_options
            )
            self._model_by_id[local_opt_new.id] = local_opt_new
            self._llm_clients[local_opt_new.id] = make_llm_for_option(local_opt_new)
            if local_opt_new.id == self._model_default:
                self._llm_url = local_opt_new.base_url
            log.info(
                "Local model %s updated from the page: base_url=%s temperature=%s sampling=%s",
                local_opt_new.id,
                local_opt_new.base_url,
                local_opt_new.temperature,
                local_opt_new.sampling(),
            )
            local_persist_ok, local_persist_note = self._persist_public_setup(local_opt_new)

        search_key_updated = False
        search_key_cleared = False
        if search_target is not None and (new_search_secret is not None or clear_search_secret):
            # Same path as a pasted model key: the process environment plus the gitignored .env
            # file, so the key survives a restart. Never the settings file.
            search_env = search_target.api_key_env
            effective_search_key: Optional[str]
            if new_search_secret is not None:
                self._register_secret(new_search_secret)
                self._pasted_search_keys[search_target.id] = new_search_secret
                effective_search_key = new_search_secret
                if search_env:
                    os.environ[search_env] = new_search_secret
            else:
                search_key_cleared = bool(search_target.api_key)
                self._pasted_search_keys.pop(search_target.id, None)
                effective_search_key = None
                if search_env:
                    os.environ.pop(search_env, None)
            if search_env:
                try:
                    where = self._save_api_key_secret(search_env, effective_search_key)
                except OSError:
                    env_failed = True
                    log.warning("page setup could not update saved search API key for %s", search_env)
                else:
                    dest = "system keystore" if where == "keystore" else (self._env_path or ".env")
                    log.info(
                        "%s search API key in %s and %s (not written to settings file)",
                        "Updated" if effective_search_key else "Cleared",
                        search_env,
                        dest,
                    )
            updated_search_opt = replace(search_target, api_key=effective_search_key)
            self._search_options = tuple(
                updated_search_opt if opt.id == search_target.id else opt
                for opt in self._search_options
            )
            self._search_by_id[search_target.id] = updated_search_opt
            search_key_updated = True

        custom_tokens_updated = False
        token_change_note = ""
        if hidden_builtin_add is not None:
            # Adding a hidden built-in lists it again, keeping its built-in rules (permit, reset-to-zero).
            with self._setup_lock:
                current = get_listed_builtins()
                cid_h = hidden_builtin_add.chain_id
                current[cid_h] = frozenset(current.get(cid_h, frozenset()) | {hidden_builtin_add.symbol.upper()})
                set_listed_builtins(current)
            custom_tokens_updated = True
            token_change_note = f"Added {hidden_builtin_add.symbol} on {chain_name(hidden_builtin_add.chain_id)}."
            log.info("Page setup listed built-in token %s on chain %d", hidden_builtin_add.symbol, hidden_builtin_add.chain_id)
        elif add_token_obj is not None:
            with self._setup_lock:
                self._check_custom_token_fits(add_token_obj)
                self._custom_tokens.append(add_token_obj)
                set_custom_tokens(self._custom_tokens)
            custom_tokens_updated = True
            token_change_note = f"Added {add_token_obj.symbol} on {chain_name(add_token_obj.chain_id)}."
            log.info(
                "Page setup added custom token %s (%s, %d decimals) on chain %d",
                add_token_obj.symbol,
                add_token_obj.address,
                add_token_obj.decimals,
                add_token_obj.chain_id,
            )
        elif remove_token_target is not None and any(
            b.chain_id == remove_token_target[0] and b.address is not None
            and b.address.lower() == remove_token_target[1].lower()
            for b in builtin_tokens()
        ):
            # A built-in the user added back (WETH, USDT, DAI): hide it again.
            rem_cid, rem_addr = remove_token_target
            rem_b = next(
                b for b in builtin_tokens()
                if b.chain_id == rem_cid and b.address is not None and b.address.lower() == rem_addr.lower()
            )
            with self._setup_lock:
                current = get_listed_builtins()
                current[rem_cid] = frozenset(current.get(rem_cid, frozenset()) - {rem_b.symbol.upper()})
                set_listed_builtins(current)
            custom_tokens_updated = True
            token_change_note = f"Removed {rem_b.symbol} from {chain_name(rem_cid)}."
            log.info("Page setup hid built-in token %s on chain %d", rem_b.symbol, rem_cid)
            # A hidden token must not stay spendable through an old cap: drop its cap and
            # auto-approve limit unless the same symbol is still listed on another network.
            sym_u = rem_b.symbol.upper()
            still_listed = any(
                is_builtin_listed(b) for b in builtin_tokens() if b.symbol.upper() == sym_u
            ) or any(t.symbol.upper() == sym_u for t in self._custom_tokens)
            if not still_listed and (sym_u in self.policy.caps or sym_u in self.policy.auto_approve_limit):
                trimmed = self.policy.model_copy(
                    update={
                        "caps": {k: v for k, v in self.policy.caps.items() if k != sym_u},
                        "auto_approve_limit": {k: v for k, v in self.policy.auto_approve_limit.items() if k != sym_u},
                    }
                )
                self.policy = trimmed
                self._auto_approver._policy = trimmed
                policy_updated = True
        elif remove_token_target is not None:
            rem_cid, rem_addr = remove_token_target
            removed_tok: Optional[Token] = None
            with self._setup_lock:
                kept: list[Token] = []
                for t in self._custom_tokens:
                    if (
                        removed_tok is None
                        and t.chain_id == rem_cid
                        and t.address is not None
                        and t.address.lower() == rem_addr.lower()
                    ):
                        removed_tok = t
                    else:
                        kept.append(t)
                if removed_tok is None:
                    raise _err(
                        "unknown_token",
                        f"Token {rem_addr} is not in the added tokens for {chain_name(rem_cid)}.",
                    )
                self._custom_tokens = kept
                set_custom_tokens(self._custom_tokens)
            custom_tokens_updated = True
            token_change_note = f"Removed {removed_tok.symbol} from {chain_name(rem_cid)}."
            log.info(
                "Page setup removed custom token %s (%s) from chain %d",
                removed_tok.symbol,
                rem_addr,
                rem_cid,
            )
            # A removed token must not keep a cap or auto-approve limit: a token added later under the
            # same symbol would silently inherit them (T-M10a).
            sym_c = removed_tok.symbol.upper()
            still_listed_c = any(
                is_builtin_listed(b) for b in builtin_tokens() if b.symbol.upper() == sym_c
            ) or any(t.symbol.upper() == sym_c for t in self._custom_tokens)
            if not still_listed_c and (sym_c in self.policy.caps or sym_c in self.policy.auto_approve_limit):
                trimmed_c = self.policy.model_copy(
                    update={
                        "caps": {k: v for k, v in self.policy.caps.items() if k != sym_c},
                        "auto_approve_limit": {k: v for k, v in self.policy.auto_approve_limit.items() if k != sym_c},
                    }
                )
                self.policy = trimmed_c
                self._auto_approver._policy = trimmed_c
                policy_updated = True

        persist_ok = True
        persist_note = ""
        if local_opt_new is None or new_opt is not None or policy_updated or address_book_updated or custom_tokens_updated or blocklist_updated:
            persist_ok, persist_note = self._persist_public_setup(
                new_opt,
                policy_updated=policy_updated,
                address_book_updated=address_book_updated,
                address_book_chain_id=book_chain_id,
                custom_tokens_updated=custom_tokens_updated,
                blocklist_updated=blocklist_updated,
            )
        self._publish_page_setup()
        if recheck_tor:
            self._recheck_tor_async()
        if local_opt_new is not None:
            self._refresh_local_context_sizes_async()
        label_changed = create_id is None and target is not None and new_opt is not None and new_opt.label != target.label
        if create_id is not None or search_key_updated or label_changed:
            self._publish_provider_options()
            if create_id is not None and hasattr(self.bridge, "set_cloud_reader_available"):
                self.bridge.set_cloud_reader_available(self._cloud_model_default is not None)
        if not persist_ok or not local_persist_ok:
            # The page must see a failure, not "Settings saved." (T-H17). The changes stay in force
            # until the app stops, and the message says so.
            raise _err(
                "save_failed",
                (persist_note or local_persist_note or "Settings could not be saved.")
                + " The changes apply until you close the app.",
            )
        if env_failed:
            return persist_note or local_persist_note or "Settings could not be saved."
        if token_change_note:
            return token_change_note
        if api_key_cleared:
            return "Settings saved. Saved API key cleared."
        if search_key_cleared:
            return "Settings saved. Search API key cleared."
        if oa_redeem_note:
            return oa_redeem_note
        return "Settings saved."

    def _check_custom_token_fits(self, tok: Token) -> None:
        """Raise if ``tok`` cannot be added to the custom tokens (call with the setup lock held)."""
        same_chain = [t for t in self._custom_tokens if t.chain_id == tok.chain_id]
        chain_builtins = [t for t in builtin_tokens() if t.chain_id == tok.chain_id]
        if any(
            t.address is not None and tok.address is not None and t.address.lower() == tok.address.lower()
            for t in (*chain_builtins, *same_chain)
        ):
            raise _err(
                "token_exists",
                f"This token ({tok.symbol}) is already in the list for {chain_name(tok.chain_id)}.",
            )
        if len(same_chain) >= MAX_CUSTOM_TOKENS_PER_CHAIN:
            raise _err(
                "too_many_tokens",
                f"At most {MAX_CUSTOM_TOKENS_PER_CHAIN} custom tokens can be added on {chain_name(tok.chain_id)}.",
            )
        taken_syms = {t.symbol.upper() for t in (*chain_builtins, *same_chain)} | {"ETH"}
        if tok.symbol.upper() in taken_syms:
            raise _err(
                "symbol_taken",
                f"Symbol {tok.symbol} is already used by another token on {chain_name(tok.chain_id)}.",
            )

    def _parse_local_model_setup(self, raw: Any) -> ModelOption:
        """Validate the page's llama.cpp panel: endpoint and sampling for one local model option.

        The endpoint must stay on this computer (loopback), so the page cannot turn the local model
        into a remote one. A number left out or null goes back to the default.
        """
        if not isinstance(raw, dict):
            raise _err("bad_setup", "local_model must be an object")
        allowed = {"id", "base_url", *_SAMPLING_KEYS}
        extra = set(raw) - allowed
        if extra:
            raise _err("bad_setup", f"local_model has unexpected fields: {sorted(extra)}")
        raw_id = raw.get("id", self._model_default)
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise _err("bad_setup", "local_model.id must be a non-empty string")
        target = self._model_by_id.get(raw_id.strip())
        if target is None or target.kind != "local":
            raise _err("bad_setup", f"local_model.id {raw_id!r} is not a local model")
        base_url = target.base_url
        if "base_url" in raw and raw.get("base_url") is not None:
            raw_url = raw.get("base_url")
            if not isinstance(raw_url, str) or not raw_url.strip():
                raise _err("bad_setup", "local_model.base_url must be a non-empty string")
            base_url = raw_url.strip().rstrip("/")
            if not _is_loopback_url(base_url):
                raise _err(
                    "bad_setup",
                    "local_model.base_url must be on this computer (http://127.0.0.1, localhost or [::1])",
                )
        try:
            temperature = check_temperature(raw["temperature"]) if raw.get("temperature") is not None else None
            sampling = check_sampling({k: raw.get(k) for k in SAMPLING_LIMITS})
            make_llm(base_url, target.model, None, timeout=target.timeout_seconds)
        except ModuleError as exc:
            raise _err("bad_setup", f"local_model: {exc.message}") from exc
        return replace(
            target,
            base_url=base_url,
            temperature=temperature,
            top_p=sampling.get("top_p"),
            max_tokens=sampling.get("max_tokens"),
            repeat_penalty=sampling.get("repeat_penalty"),
        )

    def _local_setup_models(self) -> list[dict[str, Any]]:
        """Local model options for the llama.cpp panel, using the cached server context size."""
        models: list[dict[str, Any]] = []
        for opt in self._model_options:
            if opt.kind != "local":
                continue
            models.append(
                {
                    "id": opt.id,
                    "label": opt.label,
                    "base_url": opt.base_url,
                    "model": opt.model,
                    "temperature": opt.temperature,
                    "effective_temperature": opt.effective_temperature(),
                    "top_p": opt.top_p,
                    "max_tokens": opt.max_tokens,
                    "repeat_penalty": opt.repeat_penalty,
                    "n_ctx": self._local_n_ctx_cache.get(opt.base_url),
                }
            )
        return models

    def _refresh_local_context_sizes_async(self) -> None:
        """Probe llama-server /props off the event loop so saving settings never blocks."""
        local_urls = list(dict.fromkeys(opt.base_url for opt in self._model_options if opt.kind == "local"))
        if not local_urls or not hasattr(self.bridge, "set_runtime_setup"):
            return

        def _probe() -> None:
            changed = False
            for url in local_urls:
                n_ctx = _read_llama_context_size(url)
                if self._local_n_ctx_cache.get(url) != n_ctx:
                    self._local_n_ctx_cache[url] = n_ctx
                    changed = True
            if changed:
                self._publish_page_setup()

        threading.Thread(target=_probe, daemon=True, name="llama-props").start()

    def apply_pin_auth(self, msg: dict[str, Any]) -> tuple[bool, str, bool]:
        """Set a first-time 6-digit PIN or verify an existing PIN (never logging raw digits)."""
        with self._pin_lock:
            if self._pin_store_unreadable:
                return (
                    False,
                    "Your system keystore could not be read. Unlock it and restart the app.",
                    True,
                )
            if not isinstance(msg, dict):
                return False, "Enter all 6 digits of your pincode to continue.", self._pin_hash is not None
            wait_s = self._pin_attempts.wait_seconds()
            if wait_s > 0:
                return (
                    False,
                    _pin_wait_message(wait_s, tampered=self._pin_attempts.tampered),
                    self._pin_hash is not None,
                )
            mode = msg.get("mode")
            if mode == "change":
                old_pin = msg.get("old_pin")
                new_pin = msg.get("new_pin")
                if self._pin_hash is None:
                    return False, "No password is set yet.", False
                if (
                    not isinstance(old_pin, str)
                    or _PIN_RE.fullmatch(old_pin) is None
                    or not isinstance(new_pin, str)
                    or _PIN_RE.fullmatch(new_pin) is None
                ):
                    return False, "Passwords must be 6 digits.", True
                if not _verify_pin_hash(old_pin, self._pin_hash):
                    lock_s = self._pin_attempts.record_failure()
                    if lock_s > 0:
                        return (
                            False,
                            f"Incorrect current password. Too many attempts — try again in {_format_wait(lock_s)}.",
                            True,
                        )
                    return False, "Incorrect current password.", True
                # The settings vault is encrypted with the PIN. The new vault is written beside the old
                # one, the new hash is stored, and only then does the new vault replace the old (T-H15):
                # a failure or a stop at any point leaves a PIN that opens everything.
                vault = file_overlay.active_provider()
                hashed = _hash_pin(new_pin)
                old_hash = self._pin_hash
                if isinstance(vault, SettingsVault):
                    try:
                        vault.rekey(
                            old_pin,
                            new_pin,
                            between=(lambda: self._save_pin_hash(hashed, strict=True))
                            if self._pin_key_path is not None
                            else None,
                            undo=(lambda: self._save_pin_hash(old_hash, strict=True))
                            if self._pin_key_path is not None
                            else None,
                        )
                    except (ModuleError, OSError) as exc:
                        log.warning("Password change failed: %s", getattr(exc, "code", type(exc).__name__))
                        return False, "The password could not be changed. Your old password still works.", True
                elif self._pin_key_path is not None:
                    try:
                        self._save_pin_hash(hashed, strict=True)
                    except OSError:
                        log.warning("Password could not be saved")
                        return False, "Password could not be saved.", True
                self._pin_hash = hashed
                self._pin_attempts.record_success()
                if hasattr(self.bridge, "set_pin_configured"):
                    self.bridge.set_pin_configured(True)
                log.info("Pincode changed")
                return True, "Password updated.", True
            pin = msg.get("pin")
            if mode not in ("existing", "setup") or not isinstance(pin, str) or _PIN_RE.fullmatch(pin) is None:
                return False, "Enter all 6 digits of your pincode to continue.", self._pin_hash is not None
            if mode == "setup":
                if self._pin_hash is not None:
                    log.warning("Rejected first-time pincode setup: pincode is already configured")
                    return (
                        False,
                        "A pincode is already set. Reload the page and enter it to log in.",
                        True,
                    )
                hashed = _hash_pin(pin)
                if self._pin_key_path is not None:
                    try:
                        self._save_pin_hash(hashed)
                    except OSError:
                        log.warning("Pincode could not be saved")
                        return False, "Pincode could not be saved.", False
                self._pin_hash = hashed
                self._pin_attempts.record_success()
                if hasattr(self.bridge, "set_pin_configured"):
                    self.bridge.set_pin_configured(True)
                log.info("Pincode configured for the first time")
                return True, "Pincode set.", True
            if self._pin_hash is None:
                return (
                    False,
                    "No pincode is set yet. Reload the page to set your pincode (First-Time Setup).",
                    False,
                )
            if _verify_pin_hash(pin, self._pin_hash):
                self._pin_attempts.record_success()
                log.info("Pincode verified")
                return True, "Pincode verified.", True
            lock_s = self._pin_attempts.record_failure()
            if lock_s > 0:
                return (
                    False,
                    f"Incorrect pincode. Too many attempts — try again in {_format_wait(lock_s)}.",
                    True,
                )
            log.warning("Rejected pincode login: incorrect pincode")
            return False, "Incorrect pincode.", True

    def _load_pin_hash(self) -> Optional[str]:
        hashed, unreadable = load_pin_hash(self._pin_key_path)
        self._pin_store_unreadable = unreadable
        return hashed

    def _save_pin_hash(self, hashed: str, *, strict: bool = False) -> None:
        save_pin_hash(self._pin_key_path, hashed, strict=strict)

    def _save_api_key_secret(self, name: str, value: Optional[str]) -> str:
        """Save or clear an API key in the OS keystore (falling back to .env when unavailable)."""
        if not _ENV_NAME_RE.fullmatch(name):
            return "none"
        if value is None:
            if secrets_store.available():
                secrets_store.delete(name)
            if self._env_path and Path(self._env_path).is_file():
                self._write_env_secret(name, None)
            return "keystore" if secrets_store.available() else "env"
        if secrets_store.available():
            if secrets_store.set(name, value) and secrets_store.get(name) == value:
                if self._env_path and Path(self._env_path).is_file():
                    secrets_store.migrate_env_file(Path(self._env_path), (name,))
                return "keystore"
        self._write_env_secret(name, value)
        return "env"

    def _read_pin_key_file(self) -> Optional[str]:
        return _read_pin_key_file_at(self._pin_key_path)

    def _write_pin_key_file(self, hashed: str) -> None:
        _write_pin_key_file_at(self._pin_key_path, hashed)

    @staticmethod
    def _read_env_file(path: Path) -> dict[str, str]:
        existing: dict[str, str] = {}
        if not path.is_file():
            return existing
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, raw_value = line.split("=", 1)
            key = key.strip()
            if key.startswith("export "):
                key = key[len("export ") :].strip()
            if not _ENV_NAME_RE.fullmatch(key):
                continue
            raw_value = raw_value.strip()
            if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in ("'", '"'):
                quote = raw_value[0]
                inner = raw_value[1:-1]
                raw_value = re.sub(r'\\(["\\])', r"\1", inner) if quote == '"' else inner
            existing[key] = raw_value
        return existing

    def _read_env_secret(self, name: str) -> Optional[str]:
        if not self._env_path or not _ENV_NAME_RE.fullmatch(name):
            return None
        path = Path(self._env_path)
        try:
            values = self._read_env_file(path)
            if name == OA_TICKETS_ENV and not values.get(name):
                return values.get(LEGACY_TICKETS_ENV)  # .env written before the rename
            return values.get(name)
        except (OSError, UnicodeError):
            log.warning("Could not read env file %s", path)
            return None

    def _write_env_secret(self, name: str, value: Optional[str]) -> None:
        if not self._env_path or not _ENV_NAME_RE.fullmatch(name):
            return
        path = Path(self._env_path)
        existing = self._read_env_file(path)
        if value:
            existing[name] = value
        else:
            existing.pop(name, None)
        lines = [
            "# Local secrets for the access layer. Gitignored. Do not commit.",
            "# Load before the next start:  set -a && source .env && set +a",
        ]
        for key in sorted(existing):
            secret = existing[key]
            if not secret or any(ch in secret for ch in ("\n", "\r", "\x00")):
                continue
            escaped = secret.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'{key}="{escaped}"')
        secrets_store._atomic_write_bytes(path, ("\n".join(lines) + "\n").encode("utf-8"))

    def _redeem_oa_ticket_code(self, code: str, tickets_env: str, *, model_id: str) -> tuple[Path, Any]:
        from . import oa_tickets

        code = code.strip()
        if "tickets=" in code or "/tickets/" in code:
            parsed_url = urlsplit(code)
            if "/tickets/" in parsed_url.path and "tickets=" not in code:
                tail = parsed_url.path.split("/tickets/", 1)[1].split("/", 1)[0].strip()
                if tail:
                    code = tail

        existing_path = os.environ.get(tickets_env, "").strip() or (self._read_env_secret(tickets_env) or "").strip()
        if existing_path:
            tickets_path = Path(existing_path)
        else:
            base_dir = Path(self._env_path).parent if self._env_path else Path.cwd()
            tickets_path = _default_tickets_path(base_dir)

        tickets_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            redeem_result = oa_tickets.redeem_ticket_code(code, tickets_path)
        except Exception as exc:
            extra = ""
            if tickets_path.is_file():
                try:
                    existing_active = oa_tickets.count_active_tickets(tickets_path)
                    if existing_active > 0:
                        extra = f" (Note: you already have {existing_active} active tickets saved in {tickets_path.name}.)"
                except Exception:  # noqa: BLE001
                    pass
            raise _err("bad_setup", f"Could not redeem OA chat ticket code: {exc}{extra}") from exc

        os.environ[tickets_env] = str(tickets_path)
        try:
            self._write_env_secret(tickets_env, str(tickets_path))
        except OSError:
            log.warning("page setup could not save %s to env file", tickets_env)

        for secret in _extract_ticket_secrets_from_file(tickets_path):
            self._register_secret(secret)

        existing_client = self._llm_clients.get(model_id)
        if isinstance(existing_client, OaChatLlm):
            existing_client._active_key = None
            existing_client._active_client = None
            existing_client._expires_at_unix = None

        return tickets_path, redeem_result

    def _persist_public_setup(
        self,
        updated: Optional[ModelOption],
        *,
        policy_updated: bool = False,
        address_book_updated: bool = False,
        address_book_chain_id: Optional[int] = None,
        custom_tokens_updated: bool = False,
        blocklist_updated: bool = False,
    ) -> tuple[bool, str]:
        if not self._settings_path:
            return True, ""
        path = Path(self._settings_path)
        try:
            data = json.loads(file_overlay.read_text(path))
        except (OSError, json.JSONDecodeError):
            log.warning("Could not read settings file %s", path)
            return False, "Settings could not be saved."
        if not isinstance(data, dict):
            log.warning("Settings file %s does not contain a JSON object", path)
            return False, "Settings could not be saved."
        data["cloud_threshold"] = self.cloud_threshold
        data["cloud_planner_ask"] = self.cloud_planner_ask
        data["planner_mode"] = self.planner_mode
        data["receipt_source"] = self.receipt_source
        data["network"] = {
            "mode": self.network.mode,
            "socks": self.network.socks,
            "own_ip_fallback": self.network.own_ip_fallback,
        }
        data["allow_remote_extractor"] = self.allow_remote_extractor
        data["ask_before_every_signing"] = self.ask_before_every_signing
        if custom_tokens_updated or self._custom_tokens or "custom_tokens" in data:
            by_chain: dict[str, list[dict[str, Any]]] = {}
            with self._setup_lock:
                snapshot = list(self._custom_tokens)
            for tok in snapshot:
                by_chain.setdefault(str(tok.chain_id), []).append(
                    {
                        "address": tok.address,
                        "symbol": tok.symbol,
                        "decimals": tok.decimals,
                        "name": tok.name,
                    }
                )
            data["custom_tokens"] = by_chain
            listed_now = get_listed_builtins()
            data["listed_tokens"] = {str(cid): sorted(syms) for cid, syms in sorted(listed_now.items()) if syms}
        if updated is not None:
            timeout: int | float = int(updated.timeout_seconds) if updated.timeout_seconds == int(updated.timeout_seconds) else updated.timeout_seconds
            if isinstance(data.get("model_options"), list):
                found = False
                for item in data["model_options"]:
                    if isinstance(item, dict) and item.get("id") == updated.id:
                        item["base_url"] = updated.base_url
                        item["model"] = updated.model
                        item["timeout_seconds"] = timeout
                        item["label"] = updated.label
                        item["kind"] = updated.kind
                        for skey in (*_SAMPLING_KEYS, "reasoning_effort"):
                            sval = getattr(updated, skey)
                            if sval is None:
                                item.pop(skey, None)
                            else:
                                item[skey] = sval
                        if updated.api_key_env:
                            item["api_key_env"] = updated.api_key_env
                        item.pop("api_key", None)
                        found = True
                        break
                if not found:
                    entry: dict[str, Any] = {
                        "id": updated.id,
                        "label": updated.label,
                        "kind": updated.kind,
                        "base_url": updated.base_url,
                        "model": updated.model,
                        "timeout_seconds": timeout,
                    }
                    if updated.api_key_env:
                        entry["api_key_env"] = updated.api_key_env
                    if updated.tickets_env:
                        entry["tickets_env"] = updated.tickets_env
                    for skey in (*_SAMPLING_KEYS, "reasoning_effort"):
                        sval = getattr(updated, skey)
                        if sval is not None:
                            entry[skey] = sval
                    data["model_options"].append(entry)
            elif updated.id == "cloud" and isinstance(data.get("cloud_llm"), dict):
                data["cloud_llm"]["base_url"] = updated.base_url
                data["cloud_llm"]["model"] = updated.model
                data["cloud_llm"]["timeout_seconds"] = timeout
                data["cloud_llm"].pop("api_key", None)
        if isinstance(data.get("search_options"), list):
            for item in data["search_options"]:
                if isinstance(item, dict):
                    item.pop("api_key", None)
                    item.pop("search_api_key", None)

        policy_log = ""
        policy_failed = False
        if policy_updated:
            caps_json = {
                sym: {
                    "per_request": str(cap.per_request),
                    "per_recipient": str(cap.per_recipient),
                }
                for sym, cap in self.policy.caps.items()
            }
            auto_json = {sym: str(lim) for sym, lim in self.policy.auto_approve_limit.items()}
            raw_policy = data.get("policy")
            if isinstance(raw_policy, str) and raw_policy.strip():
                pol_path = Path(raw_policy.strip())
                if not pol_path.is_absolute():
                    pol_path = (path.parent / pol_path).resolve()
                try:
                    pol_data = json.loads(file_overlay.read_text(pol_path))
                    if isinstance(pol_data, dict):
                        pol_data["caps"] = caps_json
                        pol_data["auto_approve_limit"] = auto_json
                        if "permit_expiry_seconds" in pol_data or self.policy.permit_expiry_seconds != PERMIT_DEADLINE_SECONDS:
                            pol_data["permit_expiry_seconds"] = self.policy.permit_expiry_seconds
                        if "permit_expiry_mode" in pol_data or self.policy.permit_expiry_mode != "default":
                            pol_data["permit_expiry_mode"] = self.policy.permit_expiry_mode
                        if self.policy.enabled_tools is None:
                            pol_data.pop("enabled_tools", None)
                        else:
                            pol_data["enabled_tools"] = sorted(self.policy.enabled_tools)
                        file_overlay.write_text(pol_path, json.dumps(pol_data, indent=2) + "\n")
                        policy_log = f" (token caps written to {pol_path.name})"
                except (OSError, json.JSONDecodeError):
                    policy_failed = True
                    log.warning("The policy file %s could not be updated", pol_path)
            elif isinstance(raw_policy, dict):
                raw_policy["caps"] = caps_json
                raw_policy["auto_approve_limit"] = auto_json
                raw_policy["permit_expiry_seconds"] = self.policy.permit_expiry_seconds
                raw_policy["permit_expiry_mode"] = self.policy.permit_expiry_mode
                if self.policy.enabled_tools is None:
                    raw_policy.pop("enabled_tools", None)
                else:
                    raw_policy["enabled_tools"] = sorted(self.policy.enabled_tools)
                policy_log = " (token caps written to settings file)"
            else:
                data["policy"] = {
                    "caps": caps_json,
                    "auto_approve_limit": auto_json,
                    **(
                        {"enabled_tools": sorted(self.policy.enabled_tools)}
                        if self.policy.enabled_tools is not None
                        else {}
                    ),
                }
                policy_log = " (token caps written to settings file)"

        address_book_failed = False
        if address_book_updated:
            if address_book_chain_id is not None:
                raw_ab = (data.get("address_books") or {}).get(str(address_book_chain_id))
                book_to_write = self._address_books[address_book_chain_id]
            else:
                raw_ab = data.get("address_book")
                book_to_write = self._fallback_address_book
            if isinstance(raw_ab, str) and raw_ab.strip():
                ab_path = Path(raw_ab.strip())
                if not ab_path.is_absolute():
                    ab_path = (path.parent / ab_path).resolve()
                try:
                    file_overlay.write_text(ab_path, json.dumps(book_to_write, indent=2) + "\n")
                    policy_log += f" (address book written to {ab_path.name})"
                except OSError:
                    address_book_failed = True
                    log.warning("The address book file %s could not be updated", ab_path)
            else:
                data["address_book"] = dict(book_to_write)
                policy_log += " (address book written to settings file)"

        if blocklist_updated:
            data["blocklist"] = list(self.blocklist)
            policy_log += " (blocklist written to settings file)"

        text = json.dumps(data, indent=2) + "\n"
        secret = updated.api_key if updated is not None else None
        if secret and secret in text:
            log.warning("Refused to write the API key into settings file %s", path)
            return False, "Settings could not be saved."
        try:
            file_overlay.write_text(path, text)
        except OSError:
            log.warning("Settings file %s could not be updated", path)
            return False, "Settings could not be saved."
        log.info("Complexity score and switches written to %s%s", path, policy_log)
        if policy_failed or address_book_failed:
            return False, "Settings could not be saved."
        return True, ""

    def apply_page_defaults(self, msg: dict[str, Any]) -> str:
        """Remember the composer choices (RPC node, models, exchange, search, Helios verify, preview).

        Each value is checked against the configured options, applied as the new default the page gets
        on its next load, and written to the settings file. Nothing secret is involved.
        """
        if not isinstance(msg, dict):
            raise _err("bad_defaults", "defaults must be an object")

        def _pick(key: str, ids: set[str]) -> Optional[str]:
            raw = msg.get(key)
            if raw is None:
                return None
            if not isinstance(raw, str) or raw.strip() not in ids:
                raise _err("bad_defaults", f"{key} is not a configured option")
            return raw.strip()

        rpc = _pick("rpc", {o.id for o in self._rpc_options})
        if rpc is not None:
            rpc_opt = next(o for o in self._rpc_options if o.id == rpc)
            if rpc_opt.api_key_env and not rpc_opt.api_key:
                # Saved as the default, a node whose key is missing would stop the app at its next start.
                raise _err(
                    "bad_defaults",
                    f"{rpc_opt.label} needs the API key {rpc_opt.api_key_env}; save it in the system keystore or add it to .env first, then choose it.",
                )
        model = _pick("model", {o.id for o in self._model_options if o.kind == "local"})
        cloud_model = _pick("cloud_model", {o.id for o in self._model_options if o.kind in CLOUD_KINDS})
        exchange = _pick("exchange", {o.id for o in self._exchange_options})
        search = _pick("search", {o.id for o in self._search_options}) if self._has_explicit_search_options else None
        switches: dict[str, Any] = {}
        for key in PAGE_DEFAULT_SWITCHES:
            if key in msg and msg[key] is not None:
                if not isinstance(msg[key], bool):
                    raise _err("bad_defaults", f"{key} must be true or false")
                switches[key] = msg[key]
        if msg.get("reader") is not None:
            if msg["reader"] not in PAGE_DEFAULT_READERS:
                raise _err("bad_defaults", "reader must be 'local' or 'cloud'")
            switches["reader"] = msg["reader"]
        if msg.get("wallet") is not None:
            if not isinstance(msg["wallet"], str) or _PAGE_WALLET_ID_RE.fullmatch(msg["wallet"]) is None:
                raise _err("bad_defaults", "wallet must be a wallet id such as 'io.metamask'")
            switches["wallet"] = msg["wallet"]

        with self._setup_lock:
            if rpc is not None:
                self._rpc_default = rpc
            if model is not None:
                self._model_default = model
            if cloud_model is not None:
                self._cloud_model_default = cloud_model
            if exchange is not None:
                self._exchange_default = exchange
            if search is not None:
                self._search_default = search
            self._page_defaults.update(switches)
            saved = self._persist_page_defaults(
                rpc=rpc, model=model, cloud_model=cloud_model, exchange=exchange, search=search
            )
        self._publish_provider_options()
        self._publish_page_setup()
        return "Saved." if saved else "Applied for this session; the settings file could not be updated."

    def _persist_page_defaults(
        self,
        *,
        rpc: Optional[str],
        model: Optional[str],
        cloud_model: Optional[str],
        exchange: Optional[str],
        search: Optional[str],
    ) -> bool:
        if not self._settings_path:
            return True
        path = Path(self._settings_path)
        try:
            data = json.loads(file_overlay.read_text(path))
        except (OSError, json.JSONDecodeError):
            log.warning("Could not read settings file %s", path)
            return False
        if not isinstance(data, dict):
            return False
        # Only keys the settings file can hold: *_default needs its options list in the file.
        if rpc is not None and "rpc_options" in data:
            data["rpc_default"] = rpc
        if model is not None and "model_options" in data:
            data["model_default"] = model
        if cloud_model is not None and "model_options" in data:
            data["cloud_model_default"] = cloud_model
        if exchange is not None and "exchange_options" in data:
            data["exchange_default"] = exchange
        if search is not None and "search_options" in data:
            data["search_default"] = search
        if self._page_defaults:
            data["page_defaults"] = dict(sorted(self._page_defaults.items()))
        try:
            file_overlay.write_text(path, json.dumps(data, indent=2) + "\n")
        except OSError:
            log.warning("Settings file %s could not be updated", path)
            return False
        log.info("Composer choices written to %s", path)
        return True

    def start(self) -> None:
        """Verify local RPC, start the bridge, and print the page URL (always-on; does not block for hello)."""
        for sw in sorted(self._protections_off):
            log.warning("Protection switch off at start-up: protection_off:%s", sw)
            self._write(f"WARNING: protection_off:{sw}")
        if self.network.mode == "tor":
            # Through Tor the Tor check and the RPC node checks take tens of seconds (nodes that block
            # Tor are retried), so the bridge opens first and the checks report when they finish.
            self.bridge.start()
            url = self.bridge.page_url()
            self._write(f"Open the page: {url}")
            self._write("Bridge ready. Open the page and enter your PIN to start a session.")
            self._write("Checking Tor and the RPC nodes in the background...")
            with self._setup_lock:
                self._tor_check_seq += 1
                seq = self._tor_check_seq
            threading.Thread(
                target=self._startup_checks_through_tor,
                args=(seq,),
                daemon=True,
                name="startup-checks",
            ).start()
            return
        self._write("Network: direct (requests leave from your own IP address; Tor is off).")
        rpc_note = self._startup_rpc_note()
        self.bridge.start()
        url = self.bridge.page_url()
        self._write(f"Open the page: {url}")
        self._write(f"Bridge ready ({rpc_note}). Open the page and enter your PIN to start a session.")

    def _set_tor_status(self, status: tuple[bool, str], seq: int) -> bool:
        """Update tor_status and push to the page unless a newer check or mode switch superseded it."""
        with self._setup_lock:
            if seq != self._tor_check_seq or self.network.mode != "tor":
                return False
            self.tor_status = status
        try:
            self._publish_page_setup()
        except Exception:  # noqa: BLE001
            log.warning("could not publish the Tor state to the page")
        return True

    def _startup_checks_through_tor(self, seq: Optional[int] = None) -> None:
        """Fast local SOCKS5 probe, then online Tor check and RPC checks; tell the terminal and the page."""
        if seq is None:
            with self._setup_lock:
                seq = self._tor_check_seq
        try:
            if net_transport.socks is None:
                status = net_transport.check_tor()
                self._set_tor_status(status, seq)
                self._write(f"Tor: {status[1]}")
                return
            probe_status = net_transport.probe_socks()
            if not probe_status[0]:
                self._set_tor_status(probe_status, seq)
                self._write(f"Tor: {probe_status[1]}")
                self._write(
                    "Runs that need the network will refuse until Tor answers (start Tor, or switch "
                    "Settings > Providers & Toolchain > Network to your own IP). Anvil and the local model still work."
                )
                return
            self._set_tor_status(probe_status, seq)
            log.info("Tor: %s", probe_status[1])
            online_status = net_transport.check_tor()
            self._set_tor_status(online_status, seq)
            self._write(f"Tor: {online_status[1]}")
            if not online_status[0]:
                self._write(
                    "Runs that need the network will refuse until Tor answers (start Tor, or switch "
                    "Settings > Providers & Toolchain > Network to your own IP). Anvil and the local model still work."
                )
                return
            self._write(f"RPC nodes through Tor: {self._startup_rpc_note()}")
        except Exception as exc:  # noqa: BLE001 - a start-up note must never stop the app
            log.warning("start-up checks through Tor failed: %s", type(exc).__name__)

    def _helios_own_ip_consent(self, run_id: str, rpc_opt: Any) -> None:
        """Helios makes its own connections (not through this app's Tor layer): ask, or refuse.

        It is started without a proxy, so with Tor on it would contact the RPC node and the beacon
        node from the user's IP. Ask once per run (own_ip_fallback "ask"), or refuse (`helios_no_tor`).
        """
        rpc_host = extract_host(rpc_opt.url) or rpc_opt.label
        beacon = ""
        if self._helios_settings is not None:
            beacon = extract_host(str(self._helios_settings.consensus_rpc.get(getattr(rpc_opt, "chain_id", None)) or ""))
        targets = rpc_host + (f" and {beacon}" if beacon else "")
        if self.network.own_ip_fallback == "ask":
            self._check_cancelled(run_id)
            answer = _ask_without_timeout(
                self.bridge.ask_question,
                run_id,
                f"Helios cannot use Tor; it will contact {targets} from your own IP address. Continue with Helios?",
                [OWN_IP_YES, OWN_IP_NO],
            )
            self._check_cancelled(run_id)
            if answer == OWN_IP_YES:
                return
        self._helios.stop()
        raise _err(
            "helios_no_tor",
            (
                f"Helios cannot use Tor, and contacting {targets} from your own IP address was not allowed. "
                "Untick Verify with Helios to read through Tor without verification, or switch the network to your own IP."
            ),
        )

    def _check_helios_async(self) -> None:
        if self._helios_settings is None:
            return
        try:
            self.helios_status = check_helios(self._helios_settings)
        except Exception:  # noqa: BLE001 - a check must never stop the app
            return
        if not self.helios_status[0]:
            log.warning("Helios: %s", self.helios_status[1])
        try:
            self._publish_page_setup()
        except Exception:  # noqa: BLE001
            log.warning("could not publish the Helios state to the page")
        if self.helios_status[0]:
            self._warm_up_helios()

    def _warm_up_helios(self) -> None:
        """Start and sync Helios for the default RPC node in the background, so the first request does
        not wait minutes for it. Only with Network on your own IP (through Tor, Helios needs the user's
        OK each time) and when Verify with Helios is on for that node."""
        try:
            network = getattr(self, "network", None)
            if network is None or network.mode == "tor":
                return
            if getattr(self, "_page_defaults", {}).get("rpc_verify") is False:
                return
            opt = next((o for o in self._rpc_options if o.id == self._rpc_default), None)
            if (
                opt is None
                or opt.kind != "remote"
                or not opt.helios
                or opt.chain_id is None
                or (opt.api_key_env and not opt.api_key)
                or self._helios_settings is None
                or not self._helios_settings.consensus_rpc.get(opt.chain_id)
            ):
                return
            log.info("Helios: syncing in the background for %s so requests do not wait", opt.label)
            self._helios.ensure_running(
                opt.effective_url(), opt.chain_id, self._helios_settings, secrets=self._secret_values
            )
            log.info("Helios: ready for %s", opt.label)
        except Exception as exc:  # noqa: BLE001 - a warm-up must never stop the app
            log.info("Helios warm-up skipped: %s", getattr(exc, "message", str(exc))[:200])

    def _suggest_cloud_after(self, exc: ModuleError) -> bool:
        """True when the model on this computer timed out and a cloud model is set up to plan instead."""
        details = exc.details if isinstance(exc.details, dict) else {}
        return (
            exc.module == "front.llm"
            and exc.code == "timeout"
            and details.get("local") is True
            and self.planner_mode != "cloud"
            and self._cloud_model_default is not None
        )

    def _network_payload(self) -> dict[str, Any]:
        """Network state for the page (FIX44): mode, fallback, and whether Tor answered."""
        out: dict[str, Any] = {
            "mode": self.network.mode,
            "own_ip_fallback": self.network.own_ip_fallback,
            "socks": self.network.socks,
        }
        if self.tor_status is not None:
            out["tor_ok"] = bool(self.tor_status[0])
            out["tor_detail"] = self.tor_status[1]
        return out

    def _recheck_tor_async(self) -> None:
        """Probe Tor locally, then run the online Tor check in the background, publishing each result."""
        with self._setup_lock:
            self._tor_check_seq += 1
            seq = self._tor_check_seq

        def work() -> None:
            if net_transport.socks is None:
                status = net_transport.check_tor()
                self._set_tor_status(status, seq)
                log.warning("Tor: %s", status[1])
                return
            probe_status = net_transport.probe_socks()
            if not probe_status[0]:
                self._set_tor_status(probe_status, seq)
                log.info("Tor: %s", probe_status[1])
                return
            self._set_tor_status(probe_status, seq)
            log.info("Tor: %s", probe_status[1])
            online_status = net_transport.check_tor()
            self._set_tor_status(online_status, seq)
            log.info("Tor: %s", online_status[1])

        threading.Thread(target=work, daemon=True, name="tor-check").start()

    def _startup_rpc_note(self) -> str:
        """Check the RPC nodes at start-up without requiring any one network.

        One settings file covers Anvil, Sepolia and Mainnet, and each run uses the node that matches the
        wallet's chain. So a node that does not answer now (Anvil not started, say) is only a
        warning: runs on its chain fail with rpc_unreachable until it is up. The start-up fails
        only when no node answers and there is a single node (a one-network settings file).
        """
        answered: list[str] = []
        silent: list[str] = []
        tor_skipped: list[str] = []
        tor_mode = self.network.mode == "tor"
        impossible_hosts = self._tor_impossible_hosts()
        for opt in self._rpc_options:
            if opt.api_key_env and not opt.api_key:
                continue  # needs a key that is not set; the run reports missing_api_key
            host = _host_of(opt.url)
            if tor_mode and (opt.tor is False or (host and (host in impossible_hosts or net_transport.is_tor_impossible(host)))):
                name = format_host_name(host, label=opt.label)
                msg = f"{name} doesn't work over Tor; you'll be asked when a prompt needs it"
                tor_skipped.append(msg)
                log.info("RPC %s skipped at start-up: %s", opt.label, msg)
                self._write(f"Note: {msg}.")
                continue
            client = self._rpc_clients.get(opt.id)
            if client is None and opt.id == self._rpc_default:
                client = self.rpc
            if client is None:
                continue
            try:
                cid = check_rpc_chain_id(client)
            except ModuleError as exc:
                if exc.code == "tor_impossible":
                    name = format_host_name(host, label=opt.label)
                    msg = f"{name} doesn't work over Tor; you'll be asked when a prompt needs it"
                    tor_skipped.append(msg)
                    self._write(f"Note: {msg}.")
                    continue
                silent.append(opt.label)
                continue
            answered.append(f"{opt.label} chain_id={cid}")
        if not answered and not tor_skipped and len(self._rpc_options) <= 1:
            # Same error as before for a single-node settings file.
            check_rpc_chain_id(self.rpc)
        for label in silent:
            log.warning("RPC %s did not answer at start-up; runs on its chain will fail until it is up", label)
            self._write(f"Note: {label} is not answering. Runs on that network fail until it is up.")
        parts = [*answered, *tor_skipped]
        return "RPC: " + ("; ".join(parts) if parts else "none answering yet")

    def stop(self) -> None:
        self._pin_attempts.close()
        self._helios.stop()
        self.bridge.stop()

    def _record_approval_step(
        self,
        run_id: str,
        step_id: str,
        sign_request: SignRequest,
        receipt: Any,
        *,
        owner: Optional[str],
    ) -> Optional[dict[str, Any]]:
        """Write a confirmed approval / permit / Permit2 permission to the approvals record.

        Other signing steps (send, swap, ...) are ignored. Never raises: a record that cannot be
        written must not undo a step the wallet already confirmed.
        """
        if self._approval_record is None:
            return None
        try:
            summary = sign_request.display.get("summary") or {}
            return self._approval_record.record_signed(
                display=sign_request.display,
                chain_id=sign_request.chain_id,
                owner=owner,
                run_id=run_id,
                step_id=step_id,
                tx_hash=_extract_tx_hash(receipt),
                signed_message=sign_request.kind == "typed_data",
                auto_approved=bool(summary.get("auto_approved", False)) if isinstance(summary, dict) else False,
            )
        except Exception:  # noqa: BLE001
            log.warning("Could not add step %s to the approvals record", step_id)
            return None

    def _check_cancelled(self, run_id: str) -> None:
        reason = self.bridge.cancel_reason(run_id)
        if reason is not None:
            code, message = reason
            raise _err(code, message, run_id=run_id)

    def _await_plan_approval(self, run_id: str) -> None:
        """Block until the page approves the plan. Bridges without this hook keep going.

        The live page implements ``confirm_plan`` and shows Run / Don't run on the graph.
        Tests and the scripted attack page do not, so they are not asked.
        """
        confirm = getattr(self.bridge, "confirm_plan", None)
        if not callable(confirm):
            return
        try:
            answer = confirm(run_id)
        except ModuleError as exc:
            if exc.code == "timeout":
                answer = None
            else:
                raise
        self._check_cancelled(run_id)
        if answer == "Run this plan":
            return
        if answer is None:
            raise _err("timeout", "You did not approve the plan in time. Nothing was run.")
        raise _err("plan_declined", "Nothing was run: the plan was not approved.")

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

    def _known_contact_answers_for_unknown(
        self,
        prompt_text: str,
        tagged: Any,
        exc: ModuleError,
    ) -> list[dict[str, Any]]:
        """Build ordered contact-book answers when a pure contact question mixes known and unknown names."""
        if exc.code != "unknown_contact" or not isinstance(prompt_text, str):
            return []
        typed = re.sub(r"<paste>.*?</paste>", " ", prompt_text, flags=re.IGNORECASE | re.DOTALL)
        if re.search(
            r"\b(send|sending|pay|paying|transfer|transferring|swap|swapping|trade|trading|"
            r"exchange|convert|approve|approving|permit|revoke|revoking|allowance|balance|"
            r"buy|buying|sell|selling|stake|staking|bridge|bridging|mint|minting|deposit|withdraw)\b",
            typed,
            re.IGNORECASE,
        ):
            return []
        if not re.search(
            r"\b(contacts?|address\s+book|address(?:es)?|saved|registry)\b|"
            r"^\s*(?:is|are|do\s+i\s+have|check\s+(?:if|whether))\b",
            typed,
            re.IGNORECASE,
        ):
            return []

        exact_book = {
            k.strip().lower(): (k, v)
            for k, v in self.address_book.items()
            if isinstance(k, str) and k.strip()
        }
        if not exact_book:
            return []

        def _find_pos(needle: str) -> int:
            cleaned = needle.strip()
            if not cleaned:
                return len(typed)
            m = re.search(rf"(?<![A-Za-z0-9_]){re.escape(cleaned)}(?![A-Za-z0-9_])", typed, re.IGNORECASE)
            if m is not None:
                return m.start()
            idx = typed.lower().find(cleaned.lower())
            return idx if idx >= 0 else len(typed)

        known_items: list[tuple[int, int, str]] = []
        seen_names: set[str] = set()
        for entry in getattr(tagged, "entries", None) or ():
            ph = str(getattr(entry, "placeholder", "") or "")
            origins = getattr(entry, "origins", ()) or ()
            raw_val = str(getattr(entry, "value", "") or "").strip()
            if not ph.startswith("<name_") or "user" not in origins or not raw_val:
                continue
            hit = exact_book.get(raw_val.lower())
            if hit is None:
                continue
            canonical_name, addr = hit
            canon_key = canonical_name.lower()
            if canon_key in seen_names:
                continue
            seen_names.add(canon_key)
            pos = min(_find_pos(raw_val), _find_pos(canonical_name))
            known_items.append((pos, len(known_items) + 1, f"{canonical_name} is in your address book ({addr})."))

        if not known_items:
            return []

        details = exc.details if isinstance(exc.details, dict) else {}
        unknown_name = str(details.get("name") or "").strip()
        unknown_text = _scrub(exc.message, self._secret_values).strip()
        unknown_pos = _find_pos(unknown_name) if unknown_name else len(typed)

        ordered = [(unknown_pos, 0, unknown_text), *known_items]
        ordered.sort(key=lambda item: (item[0], item[1]))
        return [
            {
                "kind": "answer",
                "step": "contact",
                "text": text,
                "source": None,
                "untrusted": False,
            }
            for _pos, _tie, text in ordered
            if text
        ]

    def _build_done_detail(
        self,
        run_id: str,
        nodes: list[Node],
        report: RunReport,
        *,
        entries: Sequence[Any] = (),
        node_sources: Optional[dict[str, str]] = None,
        recorder: Optional[EgressRecorder] = None,
        wallet_address: Optional[str] = None,
        chain_id: Optional[int] = None,
        display_names: Optional[DisplayNames] = None,
    ) -> dict[str, Any]:
        tool_by_id = _node_tools(nodes)
        sources = _node_output_sources(nodes) if node_sources is None else node_sources
        errors_by_step = _map_errors_by_step(report)
        dn = display_names or DisplayNames.build(
            address_book=self.address_book,
            wallet_address=wallet_address,
            chain_id=chain_id,
            exchange_options=self._exchange_options,
            tokens=default_token_list(),
            ens_by_address={
                **{
                    str(getattr(e, "value", "")).strip(): str(getattr(e, "meta", {}).get("ens", "")).strip()
                    for e in entries
                    if isinstance(getattr(e, "meta", None), dict) and getattr(e, "meta", {}).get("ens")
                },
                **{
                    str(report.outputs.get(sid, "")).strip(): str(meta.get("ens", "")).strip()
                    for sid, meta in (report.output_meta or {}).items()
                    if isinstance(meta, dict) and meta.get("ens") and isinstance(report.outputs.get(sid), str)
                },
            },
        )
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
                row["friendly_error"] = _scrub(
                    friendly_error_message(
                        str(err.get("code") or ""),
                        str(err.get("message") or ""),
                        module=str(err.get("module") or ""),
                    ),
                    self._secret_values,
                )
            elif sid in report.outputs:
                row["output"] = _format_node_output(sid, tname, report)
                if sid in sources:
                    row["source"] = sources[sid]
            rows.append(row)
        out: dict[str, Any] = {
            "run_id": run_id,
            "rows": rows,
            "messages": build_messages(
                nodes,
                report,
                entries,
                self.address_book,
                secret_values=self._secret_values,
                display_names=dn,
                wallet_address=wallet_address,
                chain_id=chain_id,
                exchange_options=self._exchange_options,
            ),
            "display_names": dn.to_wire_map(),
        }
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
        # The same records the egress panel shows: Tor-routed hosts say "A Tor exit IP address (not yours)" and
        # their DNS lines are dropped (Tor resolved them), instead of the raw "User IP address" text (5 Dec).
        for rec in recorder.to_dict()["records"]:
            source_lbl = "leaked by wallet" if rec.get("source") == "wallet" else "sent by access layer"
            log.info(
                "Run %s egress item [%s]: %s host=%s route=%s disclosed=%s",
                run_id,
                source_lbl,
                rec.get("kind"),
                rec.get("host"),
                rec.get("route", "unknown"),
                rec.get("disclosed", rec.get("purpose", "")),
            )

    def run_once(self, timeout: Optional[float] = None) -> str:
        """Wait for one prompt from the page and execute it end-to-end."""
        prompt = self.bridge.next_prompt(timeout=timeout)
        run_id = self._run_id_factory()
        recorder = EgressRecorder(secrets=self._secret_values)
        capture = RunLogCapture(self._secret_values)
        log_logger = logging.getLogger("access_layer")
        log_logger.addHandler(capture)
        tracking = RunTracking(run_id=run_id, prompt=prompt, recorder=recorder, log_capture=capture)
        self.bridge.begin_run(run_id, account=prompt.account, chain_id=prompt.chain_id)
        from . import oa_tickets

        net_transport.new_run_isolation()  # FIX44: each run gets its own Tor circuit

        def _ask_own_ip(host: str, purpose: str) -> bool:
            # The user decides, never the model. Covers this host for the rest of this prompt only.
            self._check_cancelled(run_id)
            display_host = format_host_name(host)
            answer = _ask_without_timeout(
                self.bridge.ask_question,
                run_id,
                (
                    f"{display_host} ({purpose}) doesn't work over Tor. "
                    "Use your own IP address for it for the rest of this prompt? It will see your IP address."
                ),
                [OWN_IP_YES, OWN_IP_NO],
            )
            self._check_cancelled(run_id)
            return answer == OWN_IP_YES

        try:
            with (
                net_transport.run_scope(
                    _ask_own_ip,
                    recorder.note_route,
                    tor_impossible=self._tor_impossible_hosts(),
                ),
                oa_tickets.observe_station_calls(
                    lambda url, purpose: recorder.record_oa_station(url=url, purpose=purpose)
                ),
            ):
                self._execute_prompt(run_id, prompt, recorder=recorder, tracking=tracking)
        except ModuleError as exc:
            reason = self.bridge.cancel_reason(run_id)
            if reason is not None and not _is_broadcast_tx_error(exc):
                code, msg = reason
                scrubbed_msg = _scrub(msg, self._secret_values)
                detail = {
                    "module": MOD,
                    "code": code,
                    "message": scrubbed_msg,
                    "friendly_message": _scrub(
                        friendly_error_message(code, scrubbed_msg, module=MOD),
                        self._secret_values,
                    ),
                }
                tracking.outcome = "denied" if "denied" in code else "cancelled"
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
                    "friendly_message": _scrub(
                        friendly_error_message(exc.code, wire_message, module=exc.module),
                        self._secret_values,
                    ),
                }
                tx_hash = _extract_tx_hash(exc.details)
                if tx_hash is not None:
                    detail["hash"] = _scrub(tx_hash, self._secret_values, scan_secrets=False)
                if self._suggest_cloud_after(exc):
                    detail["suggest_cloud"] = True
                if reason is not None:
                    code, _msg = reason
                    tracking.outcome = "denied" if "denied" in code else "cancelled"
                elif exc.code == "denied":
                    tracking.outcome = "denied"
                elif exc.code in ("run_cancelled", "cancelled", "stopped", "run_stopped", "clarification_cancelled"):
                    tracking.outcome = "cancelled"
                else:
                    tracking.outcome = "error"
            if recorder.has_activity():
                detail["egress"] = recorder.to_dict()
                self._log_egress_summary(run_id, "error", recorder)
            prot_warnings = self._protection_off_warnings()
            for pw in prot_warnings:
                if pw not in tracking.warnings:
                    tracking.warnings.append(pw)
            if prot_warnings:
                detail["warnings"] = prot_warnings
            tracking.error = detail
            run_rec = finalize_and_save_run_record(
                tracking,
                address_book=self.address_book,
                secret_values=self._secret_values,
                account=prompt.account,
                protections_off=list(self._protections_off),
                run_record_dir=self.run_record_dir,
            )
            self.last_run_record = run_rec
            send_rec = getattr(self.bridge, "send_run_record", None)
            if callable(send_rec):
                send_rec(run_id, run_rec)
            wire_detail = dict(detail)
            if tracking.page_error_messages:
                wire_detail["messages"] = list(tracking.page_error_messages)
            self.bridge.send_status(run_id, "error", wire_detail)
        except Exception as exc:  # noqa: BLE001
            reason = self.bridge.cancel_reason(run_id)
            if reason is not None:
                code, msg = reason
                scrubbed_msg = _scrub(msg, self._secret_values)
                detail = {
                    "module": MOD,
                    "code": code,
                    "message": scrubbed_msg,
                    "friendly_message": _scrub(
                        friendly_error_message(code, scrubbed_msg, module=MOD),
                        self._secret_values,
                    ),
                }
                tracking.outcome = "denied" if "denied" in code else "cancelled"
            else:
                scrubbed_exc = _scrub(str(exc), self._secret_values)
                detail = {
                    "module": MOD,
                    "code": "internal_error",
                    "message": scrubbed_exc,
                    "friendly_message": _scrub(
                        friendly_error_message("internal_error", scrubbed_exc, module=MOD),
                        self._secret_values,
                    ),
                }
                tracking.outcome = "error"
            if recorder.has_activity():
                detail["egress"] = recorder.to_dict()
                self._log_egress_summary(run_id, "error", recorder)
            prot_warnings = self._protection_off_warnings()
            for pw in prot_warnings:
                if pw not in tracking.warnings:
                    tracking.warnings.append(pw)
            if prot_warnings:
                detail["warnings"] = prot_warnings
            tracking.error = detail
            run_rec = finalize_and_save_run_record(
                tracking,
                address_book=self.address_book,
                secret_values=self._secret_values,
                account=prompt.account,
                protections_off=list(self._protections_off),
                run_record_dir=self.run_record_dir,
            )
            self.last_run_record = run_rec
            send_rec = getattr(self.bridge, "send_run_record", None)
            if callable(send_rec):
                send_rec(run_id, run_rec)
            wire_detail = dict(detail)
            if tracking.page_error_messages:
                wire_detail["messages"] = list(tracking.page_error_messages)
            self.bridge.send_status(run_id, "error", wire_detail)
        finally:
            if self.network.mode == "tor":
                self._helios.stop()
            try:
                log_logger.removeHandler(capture)
            except Exception:
                pass
            try:
                self.bridge.forget_run(run_id)
            finally:
                self.bridge.end_run(run_id)
        return run_id

    def _permit2_expiry_for(self, prompt: Any) -> Optional[int]:
        """Settings -> Permits "Set every time": a prompt that names Permit2 must carry the expiry the user
        picked on the page (a deterministic word check, no model). Returns the Unix time to use, or None
        for the default expiry."""
        if getattr(self.policy, "permit_expiry_mode", "default") != "ask":
            return None
        raw = getattr(prompt, "permit2_expiry", None)
        if raw is None:
            if mentions_permit2(str(getattr(prompt, "text", "") or "")):
                raise _err(
                    "permit2_expiry_needed",
                    "Choose when this Permit2 permission ends (Settings -> Signing: Permit2 expiry is set every time).",
                )
            return None
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise _err("bad_prompt", "prompt permit2_expiry must be a whole number (Unix time)")
        now = int(time.time())
        longest = int(self.policy.max_permit_deadline_seconds)
        if raw <= now + 30:
            raise _err("bad_prompt", "The Permit2 expiry you picked has already passed. Pick a later time.")
        if raw - now > _LONG_PERMIT_EXPIRY_SECONDS:
            log.warning("Permit2 expiry picked for this request is more than 24 hours away")
        if raw > now + longest:
            raise _err(
                "bad_prompt",
                "The Permit2 expiry you picked is too far away to be stored by Permit2. Pick an earlier date.",
            )
        return raw

    def _execute_prompt(
        self,
        run_id: str,
        prompt: Any,
        *,
        recorder: Optional[EgressRecorder] = None,
        tracking: Optional[RunTracking] = None,
    ) -> None:
        if recorder is None:
            recorder = EgressRecorder(secrets=self._secret_values)
        self._check_cancelled(run_id)
        # Blocklist: checked only where a step would sign (dag/executor.py _check_blocklist), on the resolved
        # addresses in the transaction or typed data. A request that only reads about a blocked address
        # ("is 0x... valid?", a balance check) runs normally.
        self._use_address_book_for(getattr(prompt, "chain_id", None))

        raw_rpc_id = getattr(prompt, "rpc", None)
        if raw_rpc_id is None:
            rpc_id = self._rpc_default
        elif not isinstance(raw_rpc_id, str) or not raw_rpc_id.strip() or raw_rpc_id.strip() not in self._rpc_by_id:
            raise _err("bad_prompt", f"unknown or invalid rpc option: {raw_rpc_id!r}")
        else:
            rpc_id = raw_rpc_id.strip()
        selected_rpc_opt = self._rpc_by_id[rpc_id]
        # The page sent a node for another network (the wallet switched chains and the picker did not
        # follow): use the configured node for the wallet's network instead of failing the request.
        wallet_cid = getattr(prompt, "chain_id", None)
        if selected_rpc_opt.chain_id is not None and wallet_cid != selected_rpc_opt.chain_id:
            replacement = self._rpc_option_for_chain(wallet_cid)
            if replacement is not None:
                log.info(
                    "RPC %s is for chain %s but the wallet is on chain %s; using %s",
                    selected_rpc_opt.id, selected_rpc_opt.chain_id, wallet_cid, replacement.id,
                )
                selected_rpc_opt = replacement

        if selected_rpc_opt.api_key_env and not selected_rpc_opt.api_key:
            raise _err(
                "missing_api_key",
                (
                    f"The {selected_rpc_opt.label} node needs an API key in {selected_rpc_opt.api_key_env}, "
                    f"which is not set. Save it in the system keystore or add {selected_rpc_opt.api_key_env}=<your key> "
                    "to the .env file and start the app again, or choose another RPC node."
                ),
                api_key_env=selected_rpc_opt.api_key_env,
                rpc=selected_rpc_opt.id,
            )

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
            verify_with_helios = (selected_rpc_opt.helios if raw_rpc_verify is None else raw_rpc_verify)
            if verify_with_helios and not selected_rpc_opt.helios:
                raise _err(
                    "helios_unsupported_rpc",
                    (
                        f"{selected_rpc_opt.label} cannot be verified with Helios: it does not serve eth_getProof "
                        "for recent blocks (Helios needs those proofs). Choose a node marked for Helios, such as "
                        "PublicNode, or untick Verify with Helios to use this node without verification."
                    ),
                    rpc=selected_rpc_opt.id,
                )
            if verify_with_helios and self.helios_status is not None and not self.helios_status[0]:
                code = "helios_not_installed" if "not installed" in self.helios_status[1] else "helios_failed"
                raise _err(code, self.helios_status[1], rpc=selected_rpc_opt.id)
            if verify_with_helios and self.network.mode == "tor":
                self._helios_own_ip_consent(run_id, selected_rpc_opt)
            if verify_with_helios:
                exec_url = selected_rpc_opt.effective_url()
                if not self._helios.is_ready_for(exec_url, prompt.chain_id):
                    # Report at once: the page learns the run (so Stop works) and sees why it waits.
                    # The first Helios sync takes a few minutes; later requests reuse it.
                    self.bridge.send_status(
                        run_id,
                        "tagging",
                        {
                            "note": (
                                "Waiting for Helios to sync so it can verify the RPC node. A first start "
                                "takes a few minutes; catching up after a lag takes seconds."
                            )
                        },
                    )
                cancel_reason = getattr(self.bridge, "cancel_reason", None)
                try:
                    helios_url = self._helios.ensure_running(
                        exec_url,
                        prompt.chain_id,
                        self._helios_settings,
                        secrets=self._secret_values,
                        # Stop works during the sync; Helios keeps syncing for the next request.
                        cancelled=(lambda: cancel_reason(run_id) is not None) if callable(cancel_reason) else None,
                    )
                except HeliosWaitCancelled:
                    if self.network.mode == "tor":
                        self._helios.stop()
                    self._check_cancelled(run_id)
                    raise _err("run_stopped", "run stopped by user", run_id=run_id)
                selected_rpc_client = _HeliosProofErrors(
                    self._get_helios_rpc_client(helios_url), selected_rpc_opt.label
                )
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
            or self._model_by_id[raw_cloud_id.strip()].kind not in CLOUD_KINDS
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
        fallback_cloud_opt = (
            next((o for o in self._model_options if o.kind == "cloud" and bool(o.api_key)), None)
            if selected_cloud_opt is not None and selected_cloud_opt.kind == "oa"
            else None
        )
        if selected_cloud_opt is not None and selected_cloud_opt.kind == "oa" and fallback_cloud_opt is not None and selected_cloud_llm is not None:
            oa_inner = selected_cloud_llm
            fallback_inner = self._get_llm_client(fallback_cloud_opt)
            _oa_fallback_codes = frozenset({
                "oa_tickets_missing",
                "oa_tickets_unreadable",
                "oa_exhausted",
                "oa_key_rejected",
                "oa_unreachable",
                "oa_model_unavailable",
                "oa_failed",
            })
            _using_fallback = False
            _fallback_denied = False

            def _cloud_llm_with_fallback(messages: list[dict[str, str]]) -> str:
                nonlocal selected_cloud_opt, selected_cloud_url, _using_fallback, _fallback_denied
                if _using_fallback:
                    return fallback_inner(messages)
                try:
                    return oa_inner(messages)
                except ModuleError as exc:
                    if exc.code not in _oa_fallback_codes or _fallback_denied:
                        raise
                    # The OA chat path is unlinkable; the keyed provider is tied to the user's
                    # account. Never switch silently: ask first, default No (RT2 R2-D-1).
                    self._check_cancelled(run_id)
                    provider_reason = (
                        exc.details.get("provider_message") if isinstance(exc.details, dict) else None
                    )
                    q_text = (
                        f"The OA chat (anonymous) model failed "
                        f"({exc.code})."
                        + (
                            f"\nOpenRouter said: {provider_reason}"
                            if provider_reason
                            else ""
                        )
                        + f"\n\nSend this request to {fallback_cloud_opt.label} "
                        "with your personal API key instead? That provider can link the request "
                        "to your account.\n"
                        f"What will be sent: the same text the OA chat model was given (your request with "
                        "addresses, amounts and names replaced by placeholders, or document text when the "
                        "cloud model reads your documents)."
                    )
                    ans = _ask_without_timeout(
                        self.bridge.ask_question, run_id, q_text, ["Deny", "Use my key"]
                    )
                    self._check_cancelled(run_id)
                    if ans != "Use my key":
                        _fallback_denied = True
                        raise
                    log.warning(
                        "OA chat unavailable (%s); user approved %s",
                        exc.code,
                        fallback_cloud_opt.label,
                    )
                    _using_fallback = True
                    selected_cloud_opt = fallback_cloud_opt
                    selected_cloud_url = fallback_cloud_opt.base_url
                    recorder.cloud_model_label = fallback_cloud_opt.label
                    # The row already written for this call said "unlinkable"; add a true row.
                    recorder.record_model(
                        url=fallback_cloud_opt.base_url,
                        is_local=False,
                        purpose="cloud model call (OA chat failed, your own key)",
                        messages=messages,
                        label=fallback_cloud_opt.label,
                        unlinkable=False,
                        provider=None,
                    )
                    return fallback_inner(messages)

            selected_cloud_llm = _cloud_llm_with_fallback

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

        raw_search_id = getattr(prompt, "search", None)
        selected_search_opt: Optional[SearchOption] = None
        if self._has_explicit_search_options:
            if raw_search_id is None:
                selected_search_opt = self._search_by_id[self._search_default]
            elif (
                not isinstance(raw_search_id, str)
                or not raw_search_id.strip()
                or raw_search_id.strip() not in self._search_by_id
            ):
                raise _err("bad_prompt", f"unknown or invalid search option: {raw_search_id!r}")
            else:
                selected_search_opt = self._search_by_id[raw_search_id.strip()]
        elif raw_search_id is not None:
            raise _err("bad_prompt", f"unknown or invalid search option: {raw_search_id!r}")
        recorder.search_label = selected_search_opt.label if selected_search_opt is not None else None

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
        self._check_cancelled(run_id)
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

        permit2_expiry_run = self._permit2_expiry_for(prompt)

        raw_attachments = list(getattr(prompt, "attachments", ()) or ())
        front_attachments: list[Attachment] = []
        # FIX64: per "<doc_k>", what OCR read from the rendered pages (doc_search cross-checks with it).
        doc_views: dict[str, dict[str, Any]] = {}
        doc_warnings: list[str] = []
        for att in raw_attachments:
            if isinstance(att, Attachment):
                if att.kind != "doc":
                    raise _err("bad_prompt", "unsupported attachment kind")
                front_attachments.append(Attachment(kind="doc", text=_strip_doc_chars(att.text), mime=att.mime))
            else:
                kind = getattr(att, "kind", None)
                if kind == "doc":
                    att_name = getattr(att, "name", None)
                    if att_name and isinstance(att_name, str) and att_name.strip().lower().endswith((".md", ".markdown")):
                        raise _err("unsupported_attachment_type", f"unsupported attachment type: {att_name}")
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
                    doc_views[f"<doc_{len(front_attachments) + 1}>"] = doc_view_for(
                        extracted,
                        is_pdf=mime.split(";", 1)[0].strip().lower() == "application/pdf",
                    )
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
        if reader != "cloud" and raw_attachments and not selected_local_is_local and not self.allow_remote_extractor:
            warned_remote_extractor = True
            log.warning("Run %s warning: extractor_not_local", run_id)
            run_warnings.append("extractor_not_local")
        for pw in self._protection_off_warnings():
            if pw not in run_warnings:
                log.warning("Run %s warning: %s", run_id, pw)
                run_warnings.append(pw)
        emitted_warnings: set[str] = set(run_warnings)

        def _record_warning(code: str) -> None:
            if tracking is not None and code and code not in tracking.warnings:
                tracking.warnings.append(code)

        for w in run_warnings:
            _record_warning(w)
        run_display_names = DisplayNames.build(
            address_book=self.address_book,
            wallet_address=account,
            chain_id=prompt.chain_id,
            exchange_options=self._exchange_options,
            tokens=default_token_list(),
        )
        tagging_detail["display_names"] = run_display_names.to_wire_map()
        if run_warnings:
            tagging_detail["warnings"] = run_warnings
        def _run_tagging_stage(request_text: str, initial_detail: dict[str, Any]) -> Any:
            if tracking is not None:
                tracking.statuses.append("tagging")
            self.bridge.send_status(run_id, "tagging", initial_detail)
            tagged_res = _call_tagger(
                self.tagger,
                request_text,
                self.address_book,
                front_attachments,
                protections_off=self._protections_off,
            )
            if isinstance(tagged_res, TaggedRequest):
                tagged_res = resolve_tagged_ens(tagged_res, rpc, network=chain_name(prompt.chain_id))
                tagged_res = _with_app_info(tagged_res, app_info_text)
            if tracking is not None:
                tracking.dict_entries = list(getattr(tagged_res, "entries", []) or [])
                masked_text = getattr(tagged_res, "tagged_text", None)
                if isinstance(masked_text, str) and masked_text.strip():
                    tracking.masked_request = masked_text
            self._check_cancelled(run_id)
            new_tag_warnings: list[str] = []
            for raw_w in getattr(tagged_res, "warnings", None) or ():
                w = str(raw_w)
                if w and w not in emitted_warnings:
                    emitted_warnings.add(w)
                    _record_warning(w)
                    new_tag_warnings.append(w)
                    log.warning("Run %s warning: %s", run_id, w)
            manifest = [str(item) for item in (getattr(tagged_res, "manifest", None) or ())]
            manifest_detail: dict[str, Any] = {"manifest": manifest}
            if new_tag_warnings:
                manifest_detail["warnings"] = new_tag_warnings
            if tracking is not None:
                tracking.statuses.append("tagging")
            self.bridge.send_status(run_id, "tagging", manifest_detail)
            return tagged_res

        def _plan_choose(question: str, options: list[str]) -> Optional[str]:
            self._check_cancelled(run_id)
            if tracking is not None:
                tracking.asked_count += 1
            ans = _ask_without_timeout(self.bridge.ask_question, run_id, question, options)
            self._check_cancelled(run_id)
            return ans

        cloud_approved_for_run = False

        def _confirm_cloud(reason: str) -> bool:
            nonlocal cloud_approved_for_run
            self._check_cancelled(run_id)
            if cloud_approved_for_run:
                return True
            if reason == "complex" and not self.cloud_planner_ask:
                return True
            if reason == "complex":
                why = "This request is too complex for the model on this computer"
            elif reason == "local_unreachable":
                why = (
                    "The model on this computer is not running (nothing answered at its address; "
                    "start llama.cpp to stay local)"
                )
            elif reason == "local_timeout":
                why = "The model on this computer took too long to answer"
            elif reason == "local_runaway":
                why = "The model on this computer kept writing without finishing a plan (it reached its reply limit)"
            elif reason == "local_context":
                why = (
                    "The model on this computer refused the request (HTTP 400), most often because the "
                    "request is longer than its context size (restart llama-server with -c 32768 to stay local)"
                )
            elif reason == "local_error":
                why = "The model on this computer returned an error"
            else:
                why = "The model on this computer could not plan this request"
            q_text = (
                "Use the cloud model for this request?\n\n"
                f"{why}.\n"
                "What will be sent: your request with addresses, amounts and names replaced by "
                "placeholders, and one line per attached document giving counts only; no document text."
            )
            if tracking is not None:
                tracking.asked_count += 1
            ans = _ask_without_timeout(self.bridge.ask_question, run_id, q_text, ["Approve", "Deny"])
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
            if tracking is not None:
                tracking.model_inputs.append(json.dumps(messages, ensure_ascii=False))
            if slot == "cloud" or (slot is None and selected_cloud_opt and (url == selected_cloud_url or url == selected_cloud_opt.base_url)):
                is_local: bool | None = False
                resolved_url = url or selected_cloud_url
                label = selected_cloud_opt.label if selected_cloud_opt is not None else None
                is_unlinkable = bool(selected_cloud_opt and selected_cloud_opt.kind == "oa")
                provider_name = OA_PROVIDER_NAME if is_unlinkable else None
            elif slot == "local":
                is_local = selected_local_is_local
                resolved_url = url or selected_local_url
                label = selected_local_opt.label
                is_unlinkable = False
                provider_name = None
            else:
                is_local = None
                resolved_url = url
                label = None
                is_unlinkable = False
                provider_name = None
            recorder.record_model(
                url=resolved_url,
                is_local=is_local,
                purpose=purpose or "planning",
                messages=messages,
                label=label,
                unlinkable=is_unlinkable,
                provider=provider_name,
            )

        app_info_text, app_info_slots, static_app_info_text = self._app_info_bundle_for_run(
            account=account,
            chain_id=prompt.chain_id,
            rpc_opt=selected_rpc_opt,
            rpc_verified=(rpc_card_line.startswith("Chain data verified") if rpc_card_line else None),
            exchange_opt=selected_exchange_opt,
            search_opt=selected_search_opt,
            local_opt=selected_local_opt,
            cloud_opt=selected_cloud_opt,
            reader=reader,
            ask_before_every_signing=ask_before_every_run,
        )
        tagged = _run_tagging_stage(prompt.text, tagging_detail)
        clarification_lines: list[str] = []
        user_clarifications: list[str] = []
        round_num = 0

        while True:
            planning_start_detail: dict[str, Any] = (
                {"clarification_round": round_num} if 1 <= round_num <= MAX_CLARIFICATION_ROUNDS else {}
            )
            self.bridge.send_status(run_id, "planning", planning_start_detail)
            cloud_mode = self.planner_mode == "cloud"
            if cloud_mode and selected_cloud_llm is None:
                raise _err(
                    "cloud_unconfigured",
                    (
                        "The planner is set to Cloud, but no cloud model is configured. Open Settings -> "
                        "AI Model Engine, add a cloud model and its API key (or set the planner to Local), "
                        "save, and try again."
                    ),
                )
            if isinstance(tagged, TaggedRequest) and not cloud_mode:
                score = compute_complexity(tagged)
                if score >= self.cloud_threshold and selected_cloud_llm is None:
                    raise _err(
                        "cloud_unconfigured",
                        (
                            f"This request scores {score}, which is at least the cloud threshold "
                            f"of {self.cloud_threshold}, but no cloud model is configured. "
                            "Open setup, add the cloud model and its API key, save, and try again."
                        ),
                        complexity=score,
                        threshold=self.cloud_threshold,
                    )
            try:
                with observe_llm_calls(_on_planner_llm_call):
                    plan_res = _call_planner(
                        self.planner,
                        tagged,
                        self.address_book,
                        selected_local_llm,
                        _plan_choose,
                        cloud_llm=selected_cloud_llm,
                        # Cloud mode: threshold 0 sends every request to the cloud model, without
                        # asking (the user chose Cloud). Local mode: the cloud model at the
                        # threshold (asking when cloud_planner_ask is true), or after a local
                        # failure or unreachable local server (always asking Approve / Deny).
                        threshold=0 if cloud_mode else self.cloud_threshold,
                        confirm_cloud=None if cloud_mode else _confirm_cloud,
                        rpc=rpc,
                        fallback_to_cloud=not cloud_mode,
                        disabled_tools=(set(TOOLS.names()) - self.policy.enabled_tools) if self.policy.enabled_tools is not None else None,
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
                    if exc.code == "unknown_contact" and tracking is not None:
                        tracking.page_error_messages = self._known_contact_answers_for_unknown(
                            prompt.text, tagged, exc
                        )
                    raise
                missing_raw = exc.details.get("missing", "")
                current_entries = list(getattr(tagged, "entries", None) or ())
                question_text = build_clarification_question(missing_raw, current_entries)
                if round_num >= MAX_CLARIFICATION_ROUNDS:
                    prefix = "I need one more detail: "
                    if question_text is not None and question_text.startswith(prefix):
                        rendered_missing = question_text[len(prefix) :]
                        unclear_msg = f"Still unclear after {MAX_CLARIFICATION_ROUNDS} questions. Last thing missing: {rendered_missing}"
                    else:
                        unclear_msg = f"Still unclear after {MAX_CLARIFICATION_ROUNDS} questions."
                    raise ModuleError(
                        exc.module,
                        "still_unclear",
                        unclear_msg,
                        exc.details,
                    ) from None
                if question_text is None:
                    # The model's "missing" text is unfit to show (too long, a placeholder not in the request, a
                    # URL...). Ask a generic question that shows none of it, instead of ending the run (4 Dec).
                    question_text = "I need one more detail. What exactly should I do?"
                next_round = round_num + 1
                log.info("Run %s clarification round %d asked", run_id, next_round)
                self._check_cancelled(run_id)
                ask_text_fn = getattr(self.bridge, "ask_text", None)
                if callable(ask_text_fn):
                    raw_ans = _ask_without_timeout(ask_text_fn, run_id, question_text)
                else:
                    raw_ans = _ask_without_timeout(
                        self.bridge.ask_question, run_id, question_text, ["Cancel request"]
                    )
                self._check_cancelled(run_id)
                if raw_ans is None:
                    raise _err(
                        "clarification_timeout",
                        "You did not answer the question in time. Nothing was done.",
                    ) from None
                if raw_ans == "" or raw_ans == "Cancel request":
                    raise _err(
                        "clarification_cancelled",
                        "Cancelled. Nothing was done.",
                    ) from None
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
                if "secret_screening" not in self._protections_off:
                    sec_res = screening.screen_secrets(trimmed_ans, source="user")
                    ans_after_sec = sec_res.clean_text
                else:
                    ans_after_sec = trimmed_ans

                if "injection_screening" not in self._protections_off:
                    inj_res = screening.screen_injection(
                        ans_after_sec,
                        source="user",
                    )
                    if inj_res.suspicious_removed and "suspicious_text_removed" not in emitted_warnings:
                        emitted_warnings.add("suspicious_text_removed")
                        _record_warning("suspicious_text_removed")
                        log.warning("Run %s warning: suspicious_text_removed", run_id)
                        self.bridge.send_status(run_id, "planning", {"warnings": ["suspicious_text_removed"]})
                    final_ans = inj_res.clean_text
                else:
                    final_ans = ans_after_sec

                if not final_ans.strip():
                    raise _err(
                        "bad_clarification",
                        "Clarification answer was empty after screening.",
                    ) from None
                log.info("Run %s clarification round %d answered", run_id, next_round)
                # NFKC first: the tagger normalises later, and a fullwidth quote (U+FF02)
                # that survived the replace would turn into '"' there and break the line format.
                # Also replace curly/prime double quotes that screening can turn into '"'.
                def _sanitize_clarification_part(text: str) -> str:
                    norm = unicodedata.normalize("NFKC", text)
                    return re.sub(
                        r'["“”„‟″‶]',
                        "'",
                        re.sub(r"[\r\n]+", " ", norm),
                    )

                safe_q = _sanitize_clarification_part(question_text)
                safe_a = _sanitize_clarification_part(trimmed_ans)
                user_clarifications.append(final_ans.strip())
                if tracking is not None:
                    tracking.clarifications.append({"question": question_text, "answer": final_ans.strip()})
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
        if tracking is not None:
            tracking.proposed_nodes = dag_nodes
        planning_done_detail: dict[str, Any] = {
            "nodes": dag_nodes,
            "model": getattr(plan_res, "used", "local"),
            "complexity": getattr(plan_res, "complexity", 0),
        }
        if 1 <= round_num <= MAX_CLARIFICATION_ROUNDS:
            planning_done_detail["clarification_round"] = round_num
        if preview_run:
            planning_done_detail["preview"] = True
        if tracking is not None:
            tracking.statuses.append("planning")
        self.bridge.send_status(
            run_id,
            "planning",
            planning_done_detail,
        )

        tagged_attachments = dict(getattr(tagged, "attachments", None) or {})
        tagged_attachment_names = dict(getattr(tagged, "attachment_names", None) or {})
        if tracking is not None:
            tracking.statuses.append("checking")
        # The "What left" panel names the exchange only when this plan quotes or swaps.
        recorder.exchange_used = any(
            str(getattr(n, "call", "") or "").split("(", 1)[0].strip()
            in ("swap", "swap_and_send", "get_exchange_Rate")
            for n in plan_res.nodes
        )
        self.bridge.send_status(run_id, "checking", {})
        if "static_checks" not in self._protections_off:
            check_dag(
                plan_res.nodes,
                plan_res.entries,
                enabled_tools=self.policy.enabled_tools,
                attachments=set(tagged_attachments),
                allow_search_name=True,
                origin_rules=("origin_rules" not in self._protections_off),
            )
        user_text = "\n".join([prompt.text, *user_clarifications])
        if "plan_request_check" not in self._protections_off:
            check_plan_against_request(
                plan_res.nodes,
                plan_res.entries,
                user_text,
                policy=self.policy,
                address_book=self.address_book,
                origin_rules=("origin_rules" not in self._protections_off),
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
            if tracking is not None:
                tracking.asked_count += 1
            try:
                ans = _ask_without_timeout(
                    self.bridge.ask_question, run_id, q_text, ["Search anyway", "Don't search"]
                )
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
            selected_search_opt is not None
            and not selected_search_opt.available
            and _plan_uses_web_search(plan_res.nodes, plan_res.entries)
        ):
            env_name = selected_search_opt.api_key_env or "TAVILY_API_KEY"
            raise _err(
                "missing_api_key",
                (
                    f"Search provider {selected_search_opt.label!r} requires an API key ({env_name}). "
                    "Add your key in Settings -> Web Search, or switch to DuckDuckGo."
                ),
                search=selected_search_opt.id,
                api_key_env=env_name,
            )
        if (
            reader == "local"
            and not warned_remote_extractor
            and not selected_local_is_local
            and not self.allow_remote_extractor
            and any(tool in _EXTRACTOR_TOOLS for tool in tool_by_id.values())
        ):
            warned_remote_extractor = True
            emitted_warnings.add("extractor_not_local")
            _record_warning("extractor_not_local")
            log.warning("Run %s warning: extractor_not_local", run_id)
            self.bridge.send_status(run_id, "checking", {"warnings": ["extractor_not_local"]})
        self._check_cancelled(run_id)
        if dag_nodes:
            self._await_plan_approval(run_id)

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
            picked = _ask_without_timeout(self.bridge.ask_question, run_id, prompt_text, options)
            self._check_cancelled(run_id)
            return opt_map.get(picked) if picked is not None else None

        def _approve_noop(node: Node, summary: dict[str, Any], sign_request: SignRequest) -> bool:
            return True

        def _with_rpc_card_line(sr: SignRequest) -> SignRequest:
            copied = sr.model_copy(deep=True)
            summary_obj = copied.display.get("summary")
            if isinstance(summary_obj, dict):
                if isinstance(summary_obj.get("title"), str):
                    summary_obj["title"] = _enrich_text_addresses(summary_obj["title"], run_display_names)
                if isinstance(summary_obj.get("authorises"), str):
                    summary_obj["authorises"] = _enrich_text_addresses(summary_obj["authorises"], run_display_names)
                lines = summary_obj.get("lines")
                if isinstance(lines, list):
                    lines = _enrich_summary_lines(lines, run_display_names)
                    if rpc_card_line and rpc_card_line not in lines:
                        lines.append(rpc_card_line)
                    summary_obj["lines"] = lines
                elif rpc_card_line:
                    summary_obj["lines"] = [rpc_card_line]
            elif rpc_card_line:
                copied.display["rpc_verification"] = rpc_card_line
            copied.display["display_names"] = run_display_names.to_wire_map()
            return copied

        def _submit(step_id: str, sign_request: SignRequest) -> dict[str, Any]:
            self._check_cancelled(run_id)
            with_rpc = _with_rpc_card_line(sign_request)
            if with_rpc.kind == "transaction":
                recorder.record_wallet_rpc()
            receipt = self.bridge.submit(run_id, step_id, with_rpc)
            if _extract_tx_hash(receipt) is None:
                self._check_cancelled(run_id)
            st = receipt.get("status") if isinstance(receipt, dict) else "error"
            if st == "success":
                # Approvals, permits and Permit2 allowances outlive this request: write them down.
                self._record_approval_step(run_id, step_id, with_rpc, receipt, owner=prompt.account)
            if st == "success" and with_rpc.kind == "transaction":
                recorder.record_wallet_broadcast(tx_hash=receipt.get("hash"))
                if self.receipt_source == "wallet":
                    recorder.record_wallet_rpc(
                        purpose="watching transaction receipt",
                        sent="transaction hash receipt queries sent directly by browser wallet",
                    )
            if tracking is not None:
                summary_obj = with_rpc.display.get("summary") or {}
                card_lines = summary_obj.get("lines", [])
                sources = summary_obj.get("sources", {})
                is_auto = summary_obj.get("auto_approved", False)
                decision = ("auto" if is_auto else "approved") if st == "success" else ("denied" if st in ("denied", "rejected") else "error")
                tracking.authorised.append({
                    "step": step_id,
                    "card_lines": list(card_lines),
                    "sources": dict(sources),
                    "decision": decision,
                })
                if st == "success":
                    tracking.signed.append({
                        "step": step_id,
                        "kind": with_rpc.kind,
                        "chain_id": with_rpc.chain_id,
                        "tx": with_rpc.tx,
                        "typed_data": with_rpc.typed_data,
                        "decoded": {
                            "action": with_rpc.display.get("action"),
                            "to": with_rpc.display.get("recipient"),
                            "spender": with_rpc.display.get("spender"),
                            "token": with_rpc.display.get("token"),
                            "amount": with_rpc.display.get("amount"),
                        },
                        "wallet_result": receipt.get("status"),
                        "hash": receipt.get("hash"),
                    })
            if st == "success":
                if tracking is not None:
                    tracking.statuses.append("running")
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
                if tracking is not None:
                    tracking.statuses.append("running")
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
                _record_warning(code)
                self.bridge.send_status(run_id, "running", {"warnings": [code]})

        pending_extract_purpose: list[Optional[str]] = [None]
        active_extract_purpose: list[Optional[str]] = [None]
        raw_extractor_llm = (
            selected_cloud_llm
            if reader == "cloud"
            else _ReaderLocalLlm(selected_local_llm, cloud_ready=selected_cloud_llm is not None)
        )
        is_cloud_oa = bool(reader == "cloud" and selected_cloud_opt and selected_cloud_opt.kind == "oa")
        recorded_extractor_llm = _RecordedLlm(
            raw_extractor_llm,
            recorder=recorder,
            url=selected_cloud_url if reader == "cloud" else selected_local_url,
            is_local=False if reader == "cloud" else selected_local_is_local,
            get_purpose=lambda: active_extract_purpose[0] or "reading a document",
            label=selected_cloud_opt.label if reader == "cloud" and selected_cloud_opt else selected_local_opt.label,
            unlinkable=is_cloud_oa,
            provider=OA_PROVIDER_NAME if is_cloud_oa else None,
        )
        inner_extract_cb = self._extractor_factory(recorded_extractor_llm)

        app_info_stripped = app_info_text.strip()

        def _recorded_extract(*args: Any, **kwargs: Any) -> Any:
            if reader == "cloud":
                _on_runtime_warning("reader_cloud")
            purpose = pending_extract_purpose[0] or "reading a document"
            pending_extract_purpose[0] = None
            active_extract_purpose[0] = purpose
            if tracking is not None and args:
                raw_input = str(args[0])
                raw_stripped = raw_input.strip()
                is_live_app_info = bool(app_info_stripped) and (
                    raw_input == app_info_text
                    or raw_stripped == app_info_stripped
                    or (len(app_info_stripped) > 20_000 and raw_stripped and app_info_stripped.startswith(raw_stripped))
                )
                tracking.reader_inputs.append(
                    static_app_info_text if is_live_app_info else raw_input
                )
            try:
                return inner_extract_cb(*args, **kwargs)
            finally:
                active_extract_purpose[0] = None

        if self._fetch_url is None:
            fetch_url_cb = None
        else:
            def _recorded_fetch_url(url: str) -> str:
                recorder.record_web_page(url=url)
                if tracking is not None:
                    tracking.pages_fetched.append(url)
                pending_extract_purpose[0] = "reading a web page"
                return self._fetch_url(url)
            fetch_url_cb = _recorded_fetch_url

        if selected_search_opt is not None:
            active_search_fn: Optional[Callable[[str], str]] = self._search_providers.get(selected_search_opt.id)
            if active_search_fn is None:
                if selected_search_opt.kind == "searxng":
                    assert selected_search_opt.url is not None
                    active_search_fn = SearXNGProvider(selected_search_opt.url).search
                elif selected_search_opt.kind == "tavily":
                    active_search_fn = TavilyProvider(selected_search_opt.api_key).search
                else:
                    active_search_fn = _default_search()
        else:
            active_search_fn = self._search

        if active_search_fn is None:
            search_cb = None
        else:
            search_endpoint = _search_endpoint_url(active_search_fn)
            search_label = selected_search_opt.label if selected_search_opt is not None else None

            def _recorded_search(query: str) -> str:
                if selected_search_opt is not None and not selected_search_opt.available:
                    env_name = selected_search_opt.api_key_env or "TAVILY_API_KEY"
                    raise _err(
                        "missing_api_key",
                        (
                            f"Search provider {selected_search_opt.label!r} requires an API key ({env_name}). "
                            "Add your key in Settings -> Web Search, or switch to DuckDuckGo."
                        ),
                        search=selected_search_opt.id,
                        api_key_env=env_name,
                    )
                recorder.record_search(url=search_endpoint, query=query, label=search_label)
                if tracking is not None:
                    tracking.searches.append(query)
                pending_extract_purpose[0] = "reading a web page"
                return active_search_fn(query)
            search_cb = _recorded_search

        effective_exchange_router = _resolve_exchange_router(selected_exchange_opt, prompt.chain_id)
        exchange_choices, exchange_labels = _build_exchange_choices(self._exchange_options, prompt.chain_id)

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
            attachment_views=doc_views,
            extract=_recorded_extract,
            fetch_url=fetch_url_cb,
            search=search_cb,
            config={
                "auto_approver": self._auto_approver,
                "_screening_warn": _on_runtime_warning,
                "_masked_prompt": str(getattr(tagged, "text", "") or ""),
                "_user_text": user_text,
                "exchange_id": selected_exchange_opt.id if selected_exchange_opt is not None else None,
                "exchange_label": selected_exchange_opt.label if selected_exchange_opt is not None else None,
                "exchange_router": effective_exchange_router,
                "exchange_choices": exchange_choices,
                "exchange_labels": exchange_labels,
                "protections_off": self._protections_off,
                "approval_record": self._approval_record,
                "blocklist": list(self.blocklist),
                **({"permit2_expiry_ts": permit2_expiry_run} if permit2_expiry_run is not None else {}),
                "app_info_slots": app_info_slots,
                "app_info_not_found_reply": HELP_SECTION_GUIDANCE,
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
            with_rpc = _with_rpc_card_line(sign_request)
            if tracking is not None:
                summary_obj = with_rpc.display.get("summary") or {}
                card_lines = summary_obj.get("lines", [])
                sources = summary_obj.get("sources", {})
                tracking.authorised.append({
                    "step": step_id,
                    "card_lines": list(card_lines),
                    "sources": dict(sources),
                    "decision": "preview",
                })
                tracking.previews.append({
                    "turn": getattr(step_node, "turn", 0),
                    "call": "send_preview_card",
                    "step_id": step_id,
                    "card_lines": list(card_lines),
                })
            send_card = getattr(self.bridge, "send_preview_card", None)
            if callable(send_card):
                send_card(run_id, step_id, with_rpc, step_num)
            self._check_cancelled(run_id)

        node_sources = _node_output_sources(plan_res.nodes, plan_res.entries)

        def _on_node_live(nid: str, status: str, output: Any = None) -> None:
            detail: dict[str, Any] = {"id": nid, "status": status}
            if status != "running" and output is not None:
                detail["output"] = _json_safe(_page_node_output(output))
                if nid in node_sources:
                    detail["source"] = node_sources[nid]
            try:
                self.bridge.send_status(run_id, "running", detail)
            except Exception:
                log.warning("Run %s live graph update failed for %s", run_id, nid)
                return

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
            origin_rules=("origin_rules" not in self._protections_off),
            masked_prompt=str(getattr(tagged, "text", "") or ""),
            search_name_consent=search_name_nodes,
            ask_before_every=ask_before_every_run,
            on_node=_on_node_live,
            check_cancelled=lambda: self._check_cancelled(run_id),
        )
        for sid in (list(report.order) if report.order else list(report.status.keys())):
            meta = report.output_meta.get(sid)
            if isinstance(meta, dict):
                ex_lbl = meta.get("exchange_label")
                if isinstance(ex_lbl, str) and ex_lbl.strip():
                    recorder.record_exchange(ex_lbl)
            summary = report.summaries.get(sid)
            if isinstance(summary, dict):
                for line in summary.get("lines") or ():
                    if isinstance(line, str) and line.startswith("Exchange: "):
                        recorder.record_exchange(line.split(": ", 1)[1])
        tx_err = next((e for e in report.errors if _is_broadcast_tx_error(e)), None)
        if tx_err is None:
            self._check_cancelled(run_id)
        if preview_run and not (report.cancelled or report.errors) and report.preview_totals:
            if tracking is not None:
                tracking.previews.append({
                    "call": "send_preview_totals",
                    "totals": list(report.preview_totals),
                })
            send_totals = getattr(self.bridge, "send_preview_totals", None)
            if callable(send_totals):
                send_totals(run_id, report.preview_totals)
        self._emit_report_nodes(run_id, report, node_sources=node_sources, tool_by_id=tool_by_id)

        if report.cancelled or report.errors:
            if report.errors:
                first = tx_err if tx_err is not None else report.errors[0]
                if tracking is not None:
                    if first.get("code") == "denied":
                        tracking.outcome = "denied"
                    elif first.get("code") in ("run_cancelled", "cancelled", "stopped", "run_stopped"):
                        tracking.outcome = "cancelled"
                    else:
                        tracking.outcome = "error"
                    tracking.error = first
                raise ModuleError(
                    str(first.get("module", MOD)),
                    str(first.get("code", "run_cancelled")),
                    str(first.get("message", "run cancelled")),
                    first.get("details") if isinstance(first.get("details"), dict) else None,
                )
            if tracking is not None:
                tracking.outcome = "cancelled"
            raise _err(report.cancel_reason or "run_cancelled", "run cancelled", run_id=run_id)

        self._log_egress_summary(run_id, "done", recorder)
        done_detail = self._build_done_detail(
            run_id,
            plan_res.nodes,
            report,
            entries=plan_res.entries,
            node_sources=node_sources,
            recorder=recorder,
            wallet_address=account,
            chain_id=prompt.chain_id,
            display_names=run_display_names,
        )
        if tracking is not None:
            tracking.statuses.append("done")
            tracking.outcome = "preview" if preview_run else ("signed" if tracking.signed else "done")
            run_rec = finalize_and_save_run_record(
                tracking,
                address_book=self.address_book,
                secret_values=self._secret_values,
                account=prompt.account,
                protections_off=list(self._protections_off),
                run_record_dir=self.run_record_dir,
            )
            self.last_run_record = run_rec
            send_rec = getattr(self.bridge, "send_run_record", None)
            if callable(send_rec):
                send_rec(run_id, run_rec)
        self.bridge.send_status(
            run_id,
            "done",
            done_detail,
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
