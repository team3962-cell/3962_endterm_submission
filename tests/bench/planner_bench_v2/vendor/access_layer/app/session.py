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
    - chain_mismatch: wallet chain_id does not match local RPC eth_chainId.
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
import os
from pathlib import Path
import re
from typing import Any, Callable, Optional, Sequence
import unicodedata
from urllib.parse import urlsplit
import uuid

from .. import screening
from ..core import ModuleError, PolicyConfig, RpcClient, SignRequest, ToolContext, default_token_list
from ..core.abi import check_address
from ..core.tokens import format_amount
from ..dag import Node, RunReport, check_dag, parse_call, run_dag
from ..front import Attachment, make_extractor
from ..policy import AutoApprover
from ..runner import (
    check_rpc_chain_id,
    load_address_book_file,
    load_policy_file,
    validate_local_rpc_url,
)
from ..tools import PERMIT_DEADLINE_SECONDS
from ..visibility import PdfRejected, PdfTooManyPages, pdf_visible_text
from ..webfetch import SEARCH_PROVIDERS, make_fetcher

MOD = "app"
log = logging.getLogger("access_layer.app")

_UNSET: Any = object()
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_REQUIRED_SETTINGS_KEYS = frozenset({"rpc", "address_book", "policy", "llm"})
_OPTIONAL_SETTINGS_KEYS = frozenset(
    {"cloud_llm", "cloud_threshold", "allow_remote_extractor", "injection_classifier"}
)
_SETTINGS_KEYS = _REQUIRED_SETTINGS_KEYS | _OPTIONAL_SETTINGS_KEYS
_LLM_KEYS = frozenset({"base_url", "model", "api_key_env"})
_TEXT_DOC_MIMES = frozenset({"text/plain", "text/markdown", "text/csv"})
_EXTRACTOR_TOOLS = frozenset({"websearch", "doc_search"})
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
class LlmSettings:
    """Validated LLM endpoint settings (excluding the secret key itself)."""

    base_url: str
    model: str
    api_key_env: Optional[str] = None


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
    allow_remote_extractor: bool = False
    injection_classifier: Optional[str] = None

    def __repr__(self) -> str:
        key_state = "<set>" if self.api_key else "<unset>"
        cloud_key_state = "<set>" if self.cloud_api_key else "<unset>"
        return (
            f"AppSettings(rpc={self.rpc!r}, address_book_count={len(self.address_book)}, "
            f"llm={self.llm!r}, api_key={key_state}, cloud_llm={self.cloud_llm!r}, "
            f"cloud_api_key={cloud_key_state}, cloud_threshold={self.cloud_threshold}, "
            f"allow_remote_extractor={self.allow_remote_extractor}, "
            f"injection_classifier={self.injection_classifier!r})"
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

    return LlmSettings(base_url=base_url.strip(), model=model.strip(), api_key_env=env_name), api_key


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

    rpc_url = validate_local_rpc_url(data["rpc"])

    ab_raw = data["address_book"]
    pol_raw = data["policy"]
    if not isinstance(ab_raw, str) or not ab_raw.strip():
        raise _err("bad_settings", "address_book must be a non-empty path string")
    if not isinstance(pol_raw, str) or not pol_raw.strip():
        raise _err("bad_settings", "policy must be a non-empty path string")

    settings_dir = p.resolve().parent
    address_book = load_address_book_file(_resolve_rel_path(settings_dir, ab_raw))
    policy = load_policy_file(_resolve_rel_path(settings_dir, pol_raw))
    _validate_policy_deadline(policy)

    llm_settings, api_key = _parse_llm_entry(data["llm"], "llm")

    cloud_llm_settings: Optional[LlmSettings] = None
    cloud_api_key: Optional[str] = None
    if "cloud_llm" in data and data["cloud_llm"] is not None:
        cloud_llm_settings, cloud_api_key = _parse_llm_entry(data["cloud_llm"], "cloud_llm")

    cloud_threshold = 10
    if "cloud_threshold" in data:
        raw_thresh = data["cloud_threshold"]
        if isinstance(raw_thresh, bool) or not isinstance(raw_thresh, int) or raw_thresh < 1:
            raise _err("bad_settings", "cloud_threshold must be an integer >= 1")
        cloud_threshold = raw_thresh

    allow_remote_extractor = False
    if "allow_remote_extractor" in data:
        raw_allow = data["allow_remote_extractor"]
        if not isinstance(raw_allow, bool):
            raise _err("bad_settings", "allow_remote_extractor must be a boolean")
        allow_remote_extractor = raw_allow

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
        allow_remote_extractor=allow_remote_extractor,
        injection_classifier=injection_classifier,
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
) -> Any:
    try:
        sig = inspect.signature(planner)
    except (TypeError, ValueError):
        return planner(tagged, address_book, llm, choose, cloud_llm=cloud_llm, threshold=threshold)
    params = sig.parameters
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, Any] = {}
    if has_varkw or "cloud_llm" in params:
        kwargs["cloud_llm"] = cloud_llm
    if has_varkw or "threshold" in params:
        kwargs["threshold"] = threshold
    return planner(tagged, address_book, llm, choose, **kwargs)


def _default_search() -> Optional[Callable[[str], str]]:
    provider = SEARCH_PROVIDERS.get("duckduckgo")
    if provider is None:
        return None
    return provider.search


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
        allow_remote_extractor: bool = False,
        llm_is_local: bool = False,
        doc_text: Optional[Callable[[bytes, str], str]] = None,
        extractor_factory: Optional[Callable[[Any], Any]] = None,
        fetch_url: Any = _UNSET,
        search: Any = _UNSET,
        connect_timeout: float = 300.0,
        run_id_factory: Optional[Callable[[], str]] = None,
        write_line: Optional[Callable[[str], None]] = None,
        secret_values: tuple[str, ...] = (),
        injection_classifier: Any = None,
    ) -> None:
        if isinstance(cloud_threshold, bool) or not isinstance(cloud_threshold, int) or cloud_threshold < 1:
            raise _err("bad_settings", "cloud_threshold must be an integer >= 1")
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
        self.allow_remote_extractor = bool(allow_remote_extractor)
        self._llm_is_local = bool(llm_is_local)
        self._doc_text = doc_text if doc_text is not None else default_doc_text
        self._extractor_factory = extractor_factory if extractor_factory is not None else make_extractor
        self._fetch_url = make_fetcher() if fetch_url is _UNSET else fetch_url
        self._search = _default_search() if search is _UNSET else search
        self.connect_timeout = connect_timeout
        self._run_id_factory = run_id_factory or (lambda: f"run-{uuid.uuid4().hex[:12]}")
        self._write = write_line or print
        self._secret_values = tuple(s for s in secret_values if s)
        self._auto_approver = AutoApprover(policy)
        if injection_classifier is None or isinstance(injection_classifier, (str, Path)):
            self._injection_classifier, self._injection_classifier_active = screening.make_injection_classifier(
                None if injection_classifier is None else str(injection_classifier)
            )
        else:
            self._injection_classifier = injection_classifier
            self._injection_classifier_active = True

    def start(self) -> str:
        """Verify local RPC, start the bridge, print the page URL, and wait for hello."""
        rpc_chain_id = check_rpc_chain_id(self.rpc)
        self.bridge.start()
        url = self.bridge.page_url()
        self._write(f"Open wallet bridge page: {url}")
        self._write(f"Waiting up to {self.connect_timeout:g}s for wallet hello (RPC chain_id={rpc_chain_id})...")
        account = self.bridge.wait_connected(timeout=self.connect_timeout)
        self._write(f"Wallet connected: {account} (chain_id={self.bridge.chain_id})")
        return account

    def stop(self) -> None:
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

    def _build_done_detail(
        self,
        run_id: str,
        nodes: list[Node],
        report: RunReport,
        *,
        node_sources: Optional[dict[str, str]] = None,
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
            if err is not None:
                row["error"] = _scrub(f"{err['module']}.{err['code']}: {err['message']}", self._secret_values)
            elif sid in report.outputs:
                row["output"] = _format_node_output(sid, tname, report)
                if sid in sources:
                    row["source"] = sources[sid]
            rows.append(row)
        return {"run_id": run_id, "rows": rows}

    def run_once(self, timeout: Optional[float] = None) -> str:
        """Wait for one prompt from the page and execute it end-to-end."""
        prompt = self.bridge.next_prompt(timeout=timeout)
        run_id = self._run_id_factory()
        self.bridge.begin_run(run_id, account=prompt.account, chain_id=prompt.chain_id)
        try:
            self._execute_prompt(run_id, prompt)
        except ModuleError as exc:
            reason = self.bridge.cancel_reason(run_id)
            if reason is not None:
                code, msg = reason
                detail = {"module": MOD, "code": code, "message": _scrub(msg, self._secret_values)}
            else:
                if exc.code in _REDACTED_DETAIL_CODES and exc.details:
                    log.warning(
                        "Run %s failed (%s.%s): details=%s",
                        run_id,
                        exc.module,
                        exc.code,
                        _scrub(str(exc.details), self._secret_values),
                    )
                detail = {
                    "module": exc.module,
                    "code": exc.code,
                    "message": _scrub(exc.message, self._secret_values),
                }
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
            self.bridge.send_status(run_id, "error", detail)
        finally:
            try:
                self.bridge.forget_run(run_id)
            finally:
                self.bridge.end_run(run_id)
        return run_id

    def _execute_prompt(self, run_id: str, prompt: Any) -> None:
        self._check_cancelled(run_id)
        account = check_address(prompt.account, "wallet account")
        rpc_chain_id = check_rpc_chain_id(self.rpc)
        if prompt.chain_id != rpc_chain_id:
            raise _err(
                "chain_mismatch",
                f"wallet chain_id {prompt.chain_id} does not match RPC chain_id {rpc_chain_id}",
                wallet_chain_id=prompt.chain_id,
                rpc_chain_id=rpc_chain_id,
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
        if raw_attachments and not self._llm_is_local and not self.allow_remote_extractor:
            warned_remote_extractor = True
            log.warning("Run %s warning: extractor_not_local", run_id)
            run_warnings.append("extractor_not_local")
        emitted_warnings: set[str] = set(run_warnings)
        if run_warnings:
            tagging_detail["warnings"] = run_warnings
        self.bridge.send_status(run_id, "tagging", tagging_detail)
        tagged = _call_tagger(
            self.tagger,
            prompt.text,
            self.address_book,
            front_attachments,
            injection_classifier=self._injection_classifier,
        )
        self._check_cancelled(run_id)
        tag_warnings: list[str] = []
        for raw_w in getattr(tagged, "warnings", None) or ():
            w = str(raw_w)
            if w and w not in emitted_warnings:
                emitted_warnings.add(w)
                tag_warnings.append(w)
                log.warning("Run %s warning: %s", run_id, w)
        manifest = [str(item) for item in (getattr(tagged, "manifest", None) or ())]
        manifest_detail: dict[str, Any] = {"manifest": manifest}
        if tag_warnings:
            manifest_detail["warnings"] = tag_warnings
        self.bridge.send_status(run_id, "tagging", manifest_detail)

        self.bridge.send_status(run_id, "planning", {})

        def _plan_choose(question: str, options: list[str]) -> Optional[str]:
            self._check_cancelled(run_id)
            ans = self.bridge.ask_question(run_id, question, options)
            self._check_cancelled(run_id)
            return ans

        plan_res = _call_planner(
            self.planner,
            tagged,
            self.address_book,
            self.llm,
            _plan_choose,
            cloud_llm=self.cloud_llm,
            threshold=self.cloud_threshold,
        )
        self._log_transcript(run_id, getattr(plan_res, "transcript", []))
        self._check_cancelled(run_id)

        dag_nodes = [
            {"id": n.id, "type": n.type, "call": n.call, "parents": list(n.parents)}
            for n in plan_res.nodes
        ]
        self.bridge.send_status(
            run_id,
            "planning",
            {
                "nodes": dag_nodes,
                "model": getattr(plan_res, "used", "local"),
                "complexity": getattr(plan_res, "complexity", 0),
            },
        )

        tagged_attachments = dict(getattr(tagged, "attachments", None) or {})
        self.bridge.send_status(run_id, "checking", {})
        check_dag(
            plan_res.nodes,
            plan_res.entries,
            enabled_tools=self.policy.enabled_tools,
            attachments=set(tagged_attachments),
        )
        tool_by_id = _node_tools(plan_res.nodes)
        if (
            not warned_remote_extractor
            and not self._llm_is_local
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

        def _submit(step_id: str, sign_request: SignRequest) -> dict[str, Any]:
            self._check_cancelled(run_id)
            receipt = self.bridge.submit(run_id, step_id, sign_request)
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
                self.bridge.send_status(
                    run_id,
                    "running",
                    {"id": step_id, "status": str(st or "error"), "error": str(err_msg or f"status={st}")},
                )
            return receipt

        def _on_runtime_warning(code: str) -> None:
            if code and code not in emitted_warnings:
                emitted_warnings.add(code)
                log.warning("Run %s warning: %s", run_id, code)
                self.bridge.send_status(run_id, "running", {"warnings": [code]})

        extract_cb = self._extractor_factory(self.llm)
        ctx = ToolContext(
            rpc=self.rpc,
            chain_id=prompt.chain_id,
            account=account,
            tokens=default_token_list(),
            address_book=self.address_book,
            ask_user=_ask_user,
            run_id=run_id,
            policy=self.policy,
            attachments=tagged_attachments,
            extract=extract_cb,
            fetch_url=self._fetch_url,
            search=self._search,
            config={
                "auto_approver": self._auto_approver,
                "_injection_classifier": self._injection_classifier,
                "_screening_warn": _on_runtime_warning,
            },
        )
        report = run_dag(
            plan_res.nodes,
            plan_res.entries,
            ctx,
            approve=_approve_noop,
            submit=_submit,
            choose=_preflight_choose,
            verify_receipt=True,
            check=True,
        )
        self._check_cancelled(run_id)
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

        self.bridge.send_status(
            run_id,
            "done",
            self._build_done_detail(run_id, plan_res.nodes, report, node_sources=node_sources),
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
