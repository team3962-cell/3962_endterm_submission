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
from ..core.ens import ENS_REGISTRY, ENS_RE, resolve_ens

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
    as separate numbers. A comma right next to the match is checked by `_comma_neighbours_ok`.
    """
    return re.compile(
        rf"(?<![\w.+\-{_UNICODE_DASHES}]){re.escape(cand)}"
        rf"(?![\w-])(?!\.\w)"
    )


_LEFT_NUMBER_RE = re.compile(r"(?<![\d.])\d+(?:\.\d+)?$")
_RIGHT_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?(?![\w])(?!\.\d)")


def _int_digits(num: str) -> int:
    """Digits before the point (or before the first grouping comma) of a matched number."""
    return len(num.split(",", 1)[0].split(".", 1)[0])


def _comma_neighbours_ok(text: str, start: int, end: int) -> bool:
    """False when a comma touching text[start:end] could join it with the number on the other side.

    A CSV cell ("Logo design,1,0.04,0.04") puts a comma between separate values, but "1,500",
    "12,345.67" (thousands grouping), "1,5" and "1.234,56" (decimal comma) are ONE number: reading
    "500", "345.67", "5" or "56" out of them would be a different amount. So a comma is a field
    separator only when the values on both sides cannot be read together as one number:
    - the neighbour is not a number at all ("USDC,4.5", "0.04,0x3C44..."), or
    - both sides have their own decimal point ("0.04,0.04"), or
    - exactly one side has a decimal point and the other is not a 3-digit group ("1,0.04").
    """
    num = text[start:end]
    num_has_point = "." in num
    if start > 0 and text[start - 1] == ",":
        m = _LEFT_NUMBER_RE.search(text, 0, start - 1)
        if m is not None and not (m.start() > 0 and re.match(r"\w", text[m.start() - 1])):
            left = m.group(0)
            if not num_has_point:
                return False  # "1,500" / "1,5" / "1.234,56" read as the part after the comma
            if "." not in left and _int_digits(num) == 3:
                return False  # "12,345.67" read as "345.67"
    if end < len(text) and text[end] == ",":
        m = _RIGHT_NUMBER_RE.match(text, end + 1)
        if m is not None:
            right = m.group(0)
            if "." not in right:
                return False  # "1,500" / "1,5" / "1.234,56" read as the part before the comma
            if not num_has_point and _int_digits(right) == 3:
                return False  # "1,500.00" read as "1"
    return True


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
    if any(
        not _has_negative_prefix(page_text, m.start()) and _comma_neighbours_ok(page_text, m.start(), m.end())
        for m in _amount_pattern(cand).finditer(page_text)
    ):
        return dec
    # C17: the reader often drops thousands separators or trailing zeros ("1,500.00" -> "1500").
    # Accept the answer when a standalone number in the page has the same VALUE, reading only
    # well-formed comma grouping (1,500 / 12,345.67), never digits glued to other digits.
    for m in _PAGE_NUMBER_RE.finditer(page_text):
        if _has_negative_prefix(page_text, m.start()) or not _comma_neighbours_ok(page_text, m.start(), m.end()):
            continue
        frac = m.group(2) or ""
        # Only the C17 shapes: the page number has comma grouping or cents (1-2 decimals). A plain page
        # number must match verbatim, and "100.000" (3 decimals) may be European for 100000: never guess.
        if "," not in m.group(1) and not (1 <= len(frac) - 1 <= 2):
            continue
        if len(frac) - 1 > 2:
            continue
        try:
            page_dec = Decimal(m.group(1).replace(",", "") + (m.group(2) or ""))
        except InvalidOperation:
            continue
        if page_dec == dec:
            return dec
    raise ModuleError(MODULE, "not_in_page", "amount does not appear verbatim in page text")


# A standalone number in page text: plain digits or comma-grouped thousands, optional decimals (C17).
_PAGE_NUMBER_RE = re.compile(
    rf"(?<![\w.+\-{_UNICODE_DASHES}])(\d{{1,3}}(?:,\d{{3}})+|\d+)(\.\d+)?"
    rf"(?![\w-])(?!\.\w)"
)


def _validate_currency(cand: str, page_text: str, tokens: Optional[TokenList]) -> str:
    if not cand:
        raise ModuleError(MODULE, "bad_answer", "currency answer must not be empty")
    tlist = tokens if tokens is not None else default_token_list()
    canonical = tlist.find_symbol(cand)
    if canonical is None:
        raise ModuleError(MODULE, "bad_answer", "currency is not in the token list")
    # An underscore separates words here, so a CSV column name such as "total_eth" or "unit_price_eth" names the
    # token (LEG-M15, 4 Dec). Letters, digits, "." and "-" still join: "alice.eth", "USDCx", "100USDC" do not.
    pat = re.compile(rf"(?<![.\-])(?<![^\W_]){re.escape(canonical)}(?![^\W_])(?!\.[A-Za-z])(?!-[A-Za-z0-9])",
                     re.IGNORECASE)
    if not pat.search(page_text):
        raise ModuleError(MODULE, "not_in_page", "currency does not appear verbatim in page text")
    return canonical


def validate_address_with_ens(
    answer: Any,
    page_text: str,
    *,
    rpc: Any = None,
    ens_registry: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    """Validate an extracted `0x` address or verbatim ASCII ENS name (resolved via RPC)."""
    if not isinstance(answer, str):
        raise ModuleError(MODULE, "not_in_page", f"extractor answer must be a string, got {type(answer).__name__}")
    cand = answer.strip()
    if _ADDRESS_RE.fullmatch(cand):
        pat = re.compile(rf"(?<![0-9A-Za-z]){re.escape(cand)}(?![0-9A-Za-z])", re.IGNORECASE)
        if not pat.search(page_text):
            raise ModuleError(MODULE, "not_in_page", "address does not appear verbatim in page text")
        return cand, None
    if ENS_RE.fullmatch(cand):
        pat = re.compile(
            rf"(?<![A-Za-z0-9_@.-]){re.escape(cand)}(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])",
            re.IGNORECASE,
        )
        if not pat.search(page_text):
            raise ModuleError(MODULE, "not_in_page", "ENS name does not appear verbatim in page text")
        try:
            res = resolve_ens(cand, rpc, ens_registry=ens_registry or ENS_REGISTRY)
        except ModuleError as exc:
            if exc.code in ("no_resolver", "no_address"):
                norm = cand.lower()
                raise ModuleError(
                    MODULE,
                    "ens_not_found",
                    f"{norm} does not point to an address.",
                    {"ens": norm, "reason": exc.code},
                ) from exc
            raise
        return res.address, res.name
    raise ModuleError(MODULE, "not_in_page", "answer is not a 0x+40-hex address or ASCII ENS name")


def validate_answer(
    answer: Any,
    qtype: str,
    page_text: str,
    tokens: Optional[TokenList] = None,
    *,
    rpc: Any = None,
    ens_registry: Optional[str] = None,
) -> str | Decimal:
    """Validate `answer` for `qtype` against `page_text` and return the typed value."""
    if qtype not in _VALID_TYPES:
        raise ModuleError(MODULE, "bad_type", f"unsupported extraction type {qtype!r}", {"type": qtype})
    if not isinstance(answer, str):
        code = "not_in_page" if qtype in ("address", "amount") else "bad_answer"
        raise ModuleError(MODULE, code, f"extractor answer must be a string, got {type(answer).__name__}")

    if qtype == "address":
        return validate_address_with_ens(answer, page_text, rpc=rpc, ens_registry=ens_registry)[0]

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


# Text (explanation) answers only: a page or document longer than the reader's limit is cut instead of
# refused (lead, 29 Nov). Values that can feed a payment (address, amount, currency, yes_no) still refuse
# long sources, so nothing a later step uses is ever read from a partial page.
TEXT_SOURCE_LIMIT = 23_500
TEXT_TRUNCATED_NOTE = " (Based on the first part of a long page.)"


def cut_for_text_answer(text: str) -> tuple[str, bool]:
    """Return (text cut at a word boundary to TEXT_SOURCE_LIMIT, was_cut)."""
    if len(text) <= TEXT_SOURCE_LIMIT:
        return text, False
    cut = text[:TEXT_SOURCE_LIMIT]
    space = cut.rfind(" ", TEXT_SOURCE_LIMIT - 500)
    return (cut[:space] if space > 0 else cut), True
