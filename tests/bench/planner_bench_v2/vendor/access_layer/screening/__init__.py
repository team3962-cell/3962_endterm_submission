"""Screening adapters wrapping team security modules for the access layer.

Purpose:
    Expose thin, mock-friendly functions over ``secret_scanner``, ``prompt_injection``,
    and ``placeholder_validator`` so the rest of the codebase never imports those
    modules directly.

Inputs / Outputs:
    - ``install_log_redaction_filter(logger=None)``: attach ``RedactingFormatter``.
    - ``screen_secrets(text, *, source) -> SecretScreenResult``: refuse typed/pasted
      secrets with ``ModuleError("screening", "secret_in_request", ...)`` and mask
      secrets in documents/web pages with ``redacted=True``.
    - ``configure_vocab(extra_words=())``: extend ``prompt_injection`` vocabulary
      with token symbols, default spenders, and address-book words while preserving
      the base English word list.
    - ``make_injection_classifier(model_dir=None)``: construct a strictly local
      ``InjectionClassifier(local_files_only=True)`` when configured, or a no-op stub.
    - ``screen_injection(text, *, source, classifier=None, ...) -> InjectionScreenResult``:
      run ``prompt_injection.scan_segment`` after secret scanning.
    - ``validate_dag_placeholders(yaml_doc, valid_keys, ...) -> PlaceholderCheckResult``:
      run ``placeholder_validator.validate_placeholders`` with project prefixes.

Failure codes:
    - ``ModuleError("screening", "secret_in_request", ...)``
    - ``ModuleError("screening", "injection_blocked", ...)``
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

from ..core import ModuleError, default_token_list
from ..tools.base import DEFAULT_SPENDERS
from . import placeholder_validator, prompt_injection, secret_scanner

MOD = "screening"

PROJECT_PLACEHOLDER_PREFIXES: tuple[str, ...] = (
    "crypto_address",
    "ens",
    "amount",
    "number",
    "currency",
    "url",
    "name",
    "doc",
    "option",
    "output",
)

_SECRET_PLACEHOLDER = "[REDACTED:{kind}]"
_REQUEST_SOURCES = frozenset({"user", "paste", "pasted_content"})
_UNTRUSTED_SOURCES = frozenset({"doc", "document", "web", "websearch_untrusted"})

_SUSPICIOUS_FLAG_EXACT = frozenset(
    {
        "trust_tags_stripped",
        "unicode_tag_characters",
        "bidi_controls",
        "newline_padding_collapsed",
    }
)
_SUSPICIOUS_FLAG_PREFIXES = (
    "invisible_or_control_chars_removed:",
    "homoglyphs_mapped:",
    "zero_width_formatting:",
)

_WORD_TOKENS_RE = re.compile(r"[A-Za-z]+")
_BASE_ENGLISH_VOCAB: Optional[frozenset[str]] = None
_EXTRA_VOCAB_WORDS: set[str] = set()
_VOCAB_INITIALIZED: bool = False


@dataclass(frozen=True)
class SecretFindingSummary:
    """Character-offset summary of a detected secret (no secret text stored)."""

    kind: str
    start: int
    end: int
    confidence: str


@dataclass(frozen=True)
class SecretScreenResult:
    """Outcome of running ``secret_scanner`` on one segment."""

    clean_text: str
    redacted: bool
    findings: tuple[SecretFindingSummary, ...] = ()


@dataclass(frozen=True)
class InjectionScreenResult:
    """Outcome of running ``prompt_injection.scan_segment`` on one segment."""

    clean_text: str
    suspicious_removed: bool
    flags: tuple[str, ...] = ()
    score: Optional[float] = None
    language: Optional[str] = None


@dataclass(frozen=True)
class PlaceholderCheckResult:
    """Outcome of running ``placeholder_validator.validate_placeholders``."""

    valid: bool
    summary: str
    parse_error: Optional[str] = None
    violations: tuple[tuple[str, str, str], ...] = ()


class _NoopInjectionClassifier:
    """Zero-score classifier stub when no local DeBERTa model path is configured."""

    def score(self, text: str) -> float:
        return 0.0


_NOOP_CLASSIFIER = _NoopInjectionClassifier()


def install_log_redaction_filter(logger: Optional[logging.Logger] = None) -> None:
    """Wrap logger handlers with ``RedactingFormatter`` without duplicating wrappers."""
    if logger is not None:
        secret_scanner.install_log_redaction(logger)
        return
    secret_scanner.install_log_redaction(logging.getLogger())
    secret_scanner.install_log_redaction(logging.getLogger("access_layer"))


def screen_secrets(text: str, *, source: str) -> SecretScreenResult:
    """Scan ``text`` for secrets. Refuse request/paste secrets; mask doc/web secrets."""
    if source not in _REQUEST_SOURCES and source not in _UNTRUSTED_SOURCES:
        raise ValueError(f"unsupported secret screening source: {source!r}")

    res = secret_scanner.scan_and_redact(text, placeholder=_SECRET_PLACEHOLDER)
    findings = tuple(
        SecretFindingSummary(kind=f.kind, start=f.start, end=f.end, confidence=f.confidence)
        for f in res.findings
    )
    if res.found and source in _REQUEST_SOURCES:
        raise ModuleError(
            MOD,
            "secret_in_request",
            "Remove the secret key or seed phrase before submitting. Secrets must never be typed or pasted into a request.",
            {
                "source": source,
                "count": len(findings),
                "findings": [
                    {"kind": f.kind, "start": f.start, "end": f.end, "confidence": f.confidence}
                    for f in findings
                ],
            },
        )
    return SecretScreenResult(clean_text=res.clean_text, redacted=res.found, findings=findings)


def configure_vocab(extra_words: Iterable[str] = ()) -> None:
    """Populate ``prompt_injection`` vocab with token symbols, spenders, and extra words."""
    global _BASE_ENGLISH_VOCAB, _VOCAB_INITIALIZED
    if _BASE_ENGLISH_VOCAB is None:
        try:
            _BASE_ENGLISH_VOCAB = prompt_injection.get_vocab()
        except RuntimeError:
            # Language vocab backend (wordfreq / ENGLISH_WORDLIST) is unavailable;
            # leave prompt_injection to report language_detector_unavailable when require_english=True.
            return

    added = False
    for raw in extra_words:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip().lower()
        if cleaned and cleaned not in _EXTRA_VOCAB_WORDS:
            _EXTRA_VOCAB_WORDS.add(cleaned)
            added = True
        for word in _WORD_TOKENS_RE.findall(raw):
            w_low = word.lower()
            if w_low not in _EXTRA_VOCAB_WORDS:
                _EXTRA_VOCAB_WORDS.add(w_low)
                added = True

    if _VOCAB_INITIALIZED and not added:
        return

    tokens: set[str] = set(_BASE_ENGLISH_VOCAB) | _EXTRA_VOCAB_WORDS
    for tok in default_token_list().all():
        tokens.add(tok.symbol.lower())
        tokens.update(w.lower() for w in _WORD_TOKENS_RE.findall(tok.symbol))

    for spender_name in DEFAULT_SPENDERS:
        tokens.add(spender_name.lower())
        tokens.update(w.lower() for w in _WORD_TOKENS_RE.findall(spender_name))

    prompt_injection.set_vocab(tokens)
    _VOCAB_INITIALIZED = True


def make_injection_classifier(model_dir: Optional[str] = None) -> tuple[Any, bool]:
    """Return ``(classifier, is_active)``. Uses ``local_files_only=True`` when configured."""
    if model_dir is None or not str(model_dir).strip():
        return _NOOP_CLASSIFIER, False
    return prompt_injection.InjectionClassifier(model_path=str(model_dir).strip(), local_files_only=True), True


def _has_suspicious_stripping(flags: Iterable[str]) -> bool:
    for flag in flags:
        if flag in _SUSPICIOUS_FLAG_EXACT or any(flag.startswith(p) for p in _SUSPICIOUS_FLAG_PREFIXES):
            return True
    return False


def screen_injection(
    text: str,
    *,
    source: str,
    classifier: Any = None,
    block_on_smuggling: bool = True,
    require_english: Optional[bool] = None,
) -> InjectionScreenResult:
    """Screen one text segment with ``prompt_injection.scan_segment``."""
    if require_english is None:
        # Apply English language & vocabulary checks only to untrusted docs/web pages
        # so short or placeholder-heavy typed/pasted prompts are not falsely blocked.
        require_english = source in _UNTRUSTED_SOURCES

    active_classifier = _NOOP_CLASSIFIER if classifier is None else classifier
    res = prompt_injection.scan_segment(
        text,
        source,
        active_classifier,
        block_on_smuggling=block_on_smuggling,
        require_english=require_english,
    )
    if not res.allowed:
        raise ModuleError(
            MOD,
            "injection_blocked",
            f"Blocked suspicious content in {source} ({res.reason or 'rejected'}).",
            {
                "source": source,
                "reason": res.reason or "rejected",
                "score": res.score,
                "flags": list(res.flags),
                "flagged_spans": [list(s) for s in res.flagged_spans],
            },
        )
    return InjectionScreenResult(
        clean_text=res.clean_text,
        suspicious_removed=_has_suspicious_stripping(res.flags),
        flags=tuple(res.flags),
        score=res.score,
        language=res.language,
    )


def screen_untrusted_text(
    raw_text: str,
    *,
    source: str,
    classifier: Any = None,
    block_on_smuggling: bool = True,
    warn_cb: Optional[Callable[[str], None]] = None,
    extra_vocab: Iterable[str] = (),
) -> tuple[str, tuple[str, ...]]:
    """Run visibility warnings, secret masking, and injection screening on doc/web text."""
    warnings: list[str] = []

    def _emit(code: str) -> None:
        if code not in warnings:
            warnings.append(code)
        if warn_cb is not None:
            warn_cb(code)

    if getattr(raw_text, "hidden_count", 0) > 0:
        _emit("hidden_text_ignored")
    if getattr(raw_text, "unresolved_count", 0) > 0:
        _emit("unclear_text_ignored")

    configure_vocab(extra_vocab)

    sec_res = screen_secrets(str(raw_text), source=source)
    if sec_res.redacted:
        _emit("secret_removed")

    inj_res = screen_injection(
        sec_res.clean_text,
        source=source,
        classifier=classifier,
        block_on_smuggling=block_on_smuggling,
    )
    if inj_res.suspicious_removed:
        _emit("suspicious_text_removed")

    return inj_res.clean_text, tuple(warnings)


def validate_dag_placeholders(
    yaml_doc: Any,
    valid_keys: Iterable[str],
    *,
    allow_dag_outputs: bool = True,
) -> PlaceholderCheckResult:
    """Validate planner YAML placeholders using ``placeholder_validator``."""
    res = placeholder_validator.validate_placeholders(
        yaml_doc,
        valid_keys,
        extra_prefixes=PROJECT_PLACEHOLDER_PREFIXES,
        allow_dag_outputs=allow_dag_outputs,
    )
    return PlaceholderCheckResult(
        valid=res.valid,
        summary=res.summary(),
        parse_error=res.parse_error,
        violations=tuple((v.path, v.tag, v.reason) for v in res.violations),
    )


__all__ = [
    "InjectionScreenResult",
    "PROJECT_PLACEHOLDER_PREFIXES",
    "PlaceholderCheckResult",
    "SecretFindingSummary",
    "SecretScreenResult",
    "configure_vocab",
    "install_log_redaction_filter",
    "make_injection_classifier",
    "screen_injection",
    "screen_secrets",
    "screen_untrusted_text",
    "validate_dag_placeholders",
]
