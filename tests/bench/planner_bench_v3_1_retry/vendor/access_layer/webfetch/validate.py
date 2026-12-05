"""Validate untrusted extractor answers against fetched page or attachment text in Python code.

Purpose:
    Strip delimiter tags and `<:word:...>` time markers to a fixed point (`strip_tags`) and enforce deterministic format
    and verbatim-presence checks on the local extractor model's answer before it can become
    the output of `websearch` or `doc_search`.

Inputs / Outputs:
    - strip_tags(text: str) -> str
    - clean_untrusted_text(text: str) -> str
    - validate_answer(answer: Any, qtype: str, page_text: str, tokens: TokenList | None = None)
      -> str | Decimal

Failure codes:
    - ModuleError("webfetch.validate", "bad_type", ...): unsupported extraction type.
    - ModuleError("webfetch.validate", "not_in_page", ...): address, amount, or currency missing
      or invalid relative to page_text.
    - ModuleError("webfetch.validate", "bad_answer", ...): answer is not a string, yes_no is not
      yes/no, or currency is not in tokens.
    - ModuleError("webfetch.validate", "no_evidence", ...): yes_no answer lacks a valid verbatim
      10..300 character quote in page_text.
"""
from __future__ import annotations
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Optional
import unicodedata

from ..core import ModuleError, TokenList, default_token_list

MODULE = "webfetch.validate"
MAX_TEXT_CHARS = 2000
_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
_AMOUNT_RE = re.compile(r"^(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?$")
_AMOUNT_WITH_SYMBOL_RE = re.compile(
    r"^((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)[ \t]*([A-Za-z][A-Za-z0-9]*)$"
)
_TAG = re.compile(
    r"</?\s*(?:user|paste|doc|web|registry|choice|(?:doc|paste|option)_[0-9]+)(?:\s[^>]*|/\s*)?>",
    re.IGNORECASE,
)
_MARKER_FORM = re.compile(r"<:[A-Za-z0-9_]+:[^>]*>")
_VALID_TYPES = ("address", "amount", "currency", "yes_no", "text")
_UNICODE_DASHES = "\u2212\u2010\u2011\u2012\u2013\u2014\u2015\uff0d\ufe63"
_MINUS_CHARS = frozenset("-" + _UNICODE_DASHES)
_CURRENCY_SIGNS = frozenset("$€£¥")
_PREFIX_SPACES = frozenset(" \t\u00a0\u2009\u202f")


def strip_tags(text: str) -> str:
    """Strip delimiter tags and `<:word:...>` time-marker forms repeatedly until a fixed point is reached."""
    prev = None
    while prev != text:
        prev, text = text, _MARKER_FORM.sub("", _TAG.sub("", text))
    return text


def clean_untrusted_text(text: str) -> str:
    """Remove invisible format/control characters (Cf, Cc except tab/LF/CR) and strip delimiter tags."""
    stripped_ctrl = "".join(
        ch
        for ch in text
        if unicodedata.category(ch) not in ("Cf", "Cc") or ch in ("\t", "\n", "\r")
    )
    return strip_tags(stripped_ctrl)


def _has_negative_prefix(text: str, start: int) -> bool:
    i = start - 1
    while i >= 0 and (text[i] in _PREFIX_SPACES or text[i] in _CURRENCY_SIGNS):
        i -= 1
    return i >= 0 and text[i] in _MINUS_CHARS


def _amount_pattern(cand: str) -> re.Pattern[str]:
    """Standalone-number match. Treats comma-grouped numbers (such as "1,500") as one
    number while leaving space-, NBSP-, thin-space-, and apostrophe-separated numbers
    as separate numbers.
    """
    return re.compile(
        rf"(?<![\w.,+\-{_UNICODE_DASHES}]){re.escape(cand)}"
        rf"(?![\w-])(?!\.\w)(?!,\w)"
    )


def normalize_amount_answer(cand: str, tokens: Optional[TokenList] = None) -> str:
    """If `cand` is `<number><optional spaces><SYMBOL>` for a known token symbol, return `<number>`."""
    cleaned = cand.strip()
    m = _AMOUNT_WITH_SYMBOL_RE.fullmatch(cleaned)
    if m is None:
        return cleaned
    tlist = tokens if tokens is not None else default_token_list()
    if tlist.find_symbol(m.group(2)) is not None:
        return m.group(1)
    return cleaned


def _validate_amount(cand: str, page_text: str) -> Decimal:
    if not _AMOUNT_RE.fullmatch(cand):
        raise ModuleError(MODULE, "not_in_page", "answer is not a plain positive decimal")
    try:
        dec = Decimal(cand.replace(",", ""))
    except InvalidOperation as e:
        raise ModuleError(MODULE, "not_in_page", f"invalid decimal: {e}") from e
    if not dec.is_finite() or dec <= 0:
        raise ModuleError(MODULE, "not_in_page", "amount must be positive")
    if not any(not _has_negative_prefix(page_text, m.start()) for m in _amount_pattern(cand).finditer(page_text)):
        raise ModuleError(MODULE, "not_in_page", "amount does not appear verbatim in page text")
    return dec


def _validate_currency(cand: str, page_text: str, tokens: Optional[TokenList]) -> str:
    if not cand:
        raise ModuleError(MODULE, "bad_answer", "currency answer must not be empty")
    tlist = tokens if tokens is not None else default_token_list()
    canonical = tlist.find_symbol(cand)
    if canonical is None:
        raise ModuleError(MODULE, "bad_answer", "currency is not in the token list")
    pat = re.compile(rf"(?<!\w){re.escape(canonical)}(?!\w)(?!\.[A-Za-z])(?!-[A-Za-z0-9])", re.IGNORECASE)
    if not pat.search(page_text):
        raise ModuleError(MODULE, "not_in_page", "currency does not appear verbatim in page text")
    return canonical


def validate_answer(
    answer: Any,
    qtype: str,
    page_text: str,
    tokens: Optional[TokenList] = None,
) -> str | Decimal:
    """Validate `answer` for `qtype` against `page_text` and return the typed value."""
    if qtype not in _VALID_TYPES:
        raise ModuleError(MODULE, "bad_type", f"unsupported extraction type {qtype!r}", {"type": qtype})
    if not isinstance(answer, str):
        code = "not_in_page" if qtype in ("address", "amount") else "bad_answer"
        raise ModuleError(MODULE, code, f"extractor answer must be a string, got {type(answer).__name__}")

    if qtype == "address":
        cand = answer.strip()
        if not _ADDRESS_RE.fullmatch(cand):
            raise ModuleError(MODULE, "not_in_page", "answer is not a 0x+40-hex address")
        pat = re.compile(rf"(?<![0-9A-Za-z]){re.escape(cand)}(?![0-9A-Za-z])", re.IGNORECASE)
        if not pat.search(page_text):
            raise ModuleError(MODULE, "not_in_page", "address does not appear verbatim in page text")
        return cand

    if qtype == "amount":
        return _validate_amount(normalize_amount_answer(answer, tokens), page_text)

    if qtype == "currency":
        return _validate_currency(answer.strip(), page_text, tokens)

    if qtype == "yes_no":
        norm = answer.strip().lower()
        if norm not in ("yes", "no"):
            raise ModuleError(MODULE, "bad_answer", "yes_no answer must be 'yes' or 'no'")
        return norm

    return clean_untrusted_text(answer)[:MAX_TEXT_CHARS]


MIN_EVIDENCE_CHARS = 10
MAX_EVIDENCE_CHARS = 300
_YN_ANSWER_RE = re.compile(r"^\s*answer\s*:\s*(.+?)\s*$", re.IGNORECASE)
_YN_QUOTE_RE = re.compile(r"^\s*quote\s*:\s*(.*)\s*$", re.IGNORECASE)


def validate_yes_no_with_quote(answer: Any, page_text: str) -> tuple[str, str]:
    """Validate a `yes_no` extractor response plus its verbatim evidence quote in `page_text`."""
    if not isinstance(answer, str):
        raise ModuleError(MODULE, "bad_answer", f"extractor answer must be a string, got {type(answer).__name__}")
    raw = answer.strip()
    if raw.lower() == "not_found":
        raise ModuleError(MODULE, "not_in_page", "yes_no answer was not found", {"reason": "not_found"})

    ans_val: Optional[str] = None
    quote_lines: list[str] = []
    in_quote = False
    for line in raw.splitlines():
        m_ans = _YN_ANSWER_RE.match(line)
        if m_ans and ans_val is None and not in_quote:
            ans_val = m_ans.group(1).strip().strip("`").lower()
            continue
        m_q = _YN_QUOTE_RE.match(line)
        if m_q and not in_quote:
            in_quote = True
            quote_lines.append(m_q.group(1))
            continue
        if in_quote:
            quote_lines.append(line)

    if ans_val == "not_found":
        raise ModuleError(MODULE, "not_in_page", "yes_no answer was not found", {"reason": "not_found"})

    if ans_val is None:
        single = raw.strip("`").lower()
        if single in ("yes", "no"):
            raise ModuleError(MODULE, "no_evidence", "yes_no answer must include a verbatim quote")
        raise ModuleError(MODULE, "bad_answer", "yes_no answer must be 'yes' or 'no'")

    if ans_val not in ("yes", "no"):
        raise ModuleError(MODULE, "bad_answer", "yes_no answer must be 'yes' or 'no'")

    cleaned_page = clean_untrusted_text(page_text)
    cleaned_quote = clean_untrusted_text("\n".join(quote_lines)).strip()
    if not cleaned_quote:
        raise ModuleError(MODULE, "no_evidence", "yes_no evidence quote must not be empty")

    if (
        cleaned_quote not in cleaned_page
        and len(cleaned_quote) >= 2
        and cleaned_quote[0] == cleaned_quote[-1]
        and cleaned_quote[0] in ('"', "'")
    ):
        inner = cleaned_quote[1:-1].strip()
        if inner and inner in cleaned_page:
            cleaned_quote = inner

    if not (MIN_EVIDENCE_CHARS <= len(cleaned_quote) <= MAX_EVIDENCE_CHARS):
        raise ModuleError(
            MODULE,
            "no_evidence",
            f"yes_no evidence quote must be between {MIN_EVIDENCE_CHARS} and {MAX_EVIDENCE_CHARS} characters",
        )
    if cleaned_quote not in cleaned_page:
        raise ModuleError(MODULE, "no_evidence", "yes_no evidence quote does not appear verbatim in text")
    return ans_val, cleaned_quote
