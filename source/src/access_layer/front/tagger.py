"""Stand-in anonymizing tagger for user requests and attachment manifests (no model, no network).

NOTE: This module is a deterministic code-only STAND-IN for the teammate's
real anonymizer so the end-to-end flow can run. It only tags the grammar
described below; anything outside that grammar (such as capitalized names
absent from the address book) stays as plain text.

Purpose:
    Separate a known currency symbol glued to an amount (``1ETH`` becomes
    ``1 ETH``) before scanning, then replace sensitive spans in a user's
    plain-text request (which may include <paste>...</paste> blocks) with
    typed placeholders (<crypto_address_i>, <ens_i>, <url_i>, <email_i>,
    <phone_i>, <currency_i>, <amount_i>, <number_i>, <name_i>), strip
    invisible formatting/control characters (including U+FFFC), record
    typed-text values as DictEntry objects with origins={"user"} and
    paste-only values with origins={"paste"}, preserve <paste>...</paste>
    around pasted text, wrap the full request in <user>...</user>, and append
    one manifest line per document attachment with distinct-value counts only
    (never attachment contents).

Inputs / Outputs:
    - Attachment(kind: Literal["doc"], text: str, mime: str | None = None)
    - TaggedRequest(text: str, entries: list[DictEntry],
                    attachments: dict[str, str], manifest: list[str])
    - tag_request(text: str, address_book: dict[str, str],
                  attachments: Sequence[Attachment] = ()) -> TaggedRequest

Failure codes (ModuleError with module="front.tagger"):
    - bad_request: input text is not a string.
    - bad_address_book: address_book is not a dict or has non-string/blank keys.
    - bad_attachments: attachments is not a sequence of Attachment objects.
    - bad_paste_block: invalid, nested or empty <paste>...</paste> blocks (no limit on how many).
    - empty_request: input text is empty or whitespace-only (when no attachments).
    - document_needs_explanation: attachments are present but the request text (typed and pasted together, marks removed) is empty/whitespace-only.
    - request_too_long: input text exceeds 4000 characters.
    - malformed_address: 0x/0X address is attached to an adjacent word character.
    - too_many_attachments: more than 2 attachments provided.
    - empty_attachment: an attachment's text is empty or whitespace-only.
    - attachment_too_long: an attachment's text exceeds 200,000 characters.
    - unsupported_attachment_type: an explicit attachment MIME type is not one of PDF/plain/markdown/CSV.
    - Retired: angle_bracket_in_input (replaced by HTML-style escaping).
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Literal, Sequence
import unicodedata

from pydantic import BaseModel, Field

from .. import screening
from ..core import ModuleError, default_token_list
from ..core.ens import ENS_RE as _ENS_RE
from ..dag import DictEntry

MOD = "front.tagger"
MAX_REQUEST_CHARS = 4000
MAX_ATTACHMENTS = 2
MAX_ATTACHMENT_CHARS = 200_000
MAX_MANIFEST_COUNT = 20
_PASTE_TAG_RE = re.compile(r"</?paste>")
_ESCAPE_AMP_RE = re.compile(r"&(?=(?:lt|gt);)")
_BOUNDARY_WS_RE = re.compile(r"^([ \t\r\n]*)(.*?)([ \t\r\n]*)\Z", re.DOTALL)
_STRIP_REQUEST_CHARS: dict[int, None] = {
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
        0xFFFC,
    )
}
MANIFEST_TYPE_ORDER: tuple[str, ...] = (
    "crypto_address",
    "ens",
    "amount",
    "number",
    "currency",
    "url",
    "email",
    "phone",
    "name",
)
_KNOWN_DEFAULT_SYMBOLS = ("ETH", "WETH", "USDC", "USDT", "DAI")

_URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_EMAIL_RE = re.compile(
    # A sentence's full stop may follow the address ("...@example.com."); a dot followed by more of
    # the domain may not. Before 4 Dec any trailing dot stopped the match, so a contact name inside
    # the address was masked on its own and the rest of the address reached the model (PSN-42).
    r"(?<![A-Za-z0-9_.+-])[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
    r"(?![A-Za-z0-9_-])(?!\.[A-Za-z0-9_-])"
)
_PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:"
    r"\+\d{1,3}[\s.-]?(?:(?:\(\d{2,4}\)[\s.-]?|\d{2,5}[\s.-])\d{3,5}[\s.-]\d{4,5}|\d{5}[\s.-]\d{5})"
    r"|\(\d{2,4}\)\s*\d{3,4}[\s.-]\d{4}"
    r"|\b\d{3}[-.]\d{3}[-.]\d{4}\b"
    r")"
    r"(?![A-Za-z0-9_])"
)
_ADDR_RE = re.compile(r"\b0[xX][0-9a-fA-F]{40}\b")
# Hex without 0x (red team 3 Dec, R2-E-2): a run of 8+ with letters and digits, or spaced groups that join to 32+.
_BARE_HEX_RE = re.compile(r"(?<![A-Za-z0-9_])(?=[0-9a-fA-F]*[a-fA-F])(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{8,}(?![A-Za-z0-9_])")
_SPACED_HEX_RE = re.compile(
    r"(?<![A-Za-z0-9_])[0-9a-fA-F]{2,}(?:[ \t]+[0-9a-fA-F]{2,})+(?![A-Za-z0-9_])"
)
_RAW_ADDR_PREFIX_RE = re.compile(r"0[xX][0-9a-fA-F]{40}")
_TX_HASH_RE = re.compile(r"(?<![A-Za-z0-9_])0[xX][0-9a-fA-F]{64}(?![A-Za-z0-9_])")
_WORD_CHAR_RE = re.compile(r"\w")
_ANY_ENS_RE = re.compile(
    r"(?<![\w-])(?:[\w-]+\.)+eth(?![\w-]|\.[A-Za-z0-9_-])",
    re.IGNORECASE,
)
_NUM_RE = re.compile(r"(?<![\w.-])(?<!\d,)\d+(?:\.\d+)?(?![\w-])(?!\.\d)(?!,\d)")
_GROUPED_NUM_RE = re.compile(r"(?<![\w.-])(?<!\d,)\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\w-])(?!\.\d)(?!,\d)")
_LEADING_DOT_NUM_RE = re.compile(r"(?<![\w.-])(?<!\d,)\.\d+(?![\w-])(?!\.\d)(?!,\d)")
_EXTRA_AMOUNT_RE = re.compile(
    r"(?<![\w.-])(?<!\d,)(?P<fiat>[$€£₹])?\d(?:[\d.,]*\d)?(?:[kKmM]|bn)?(?![\w-])"
)
_LEFTOVER_DIGIT_RE = re.compile(r"(?<![\w.-])(?<!\d,)[$€£₹]?\d(?:[\w.,:/-]*[\w])?")
_CSV_NUM_RE = re.compile(r"(?<![\w.-])\d+(?:\.\d+)?(?![\w-])(?!\.\d)")
_CSV_LEADING_DOT_NUM_RE = re.compile(r"(?<![\w.-])\.\d+(?![\w-])(?!\.\d)")
_CSV_LEFTOVER_DIGIT_RE = re.compile(r"(?<![\w.-])[$€£₹]?\d(?:[\w.:/-]*[\w])?")
_CLARIFICATION_MARKER_RE = re.compile(r"\[clarification [1-5]\]")
_CLARIFICATION_LINE_RE = re.compile(
    r'(?m)^\[clarification [1-5]\] The assistant asked: "(?P<q>[^"]*)" The user answered: "(?P<a>[^"]*)"$'
)
_CLARIFICATION_ANY_LINE_RE = re.compile(r"(?m)^\[clarification [1-5]\][^\n]*")
# The session turns any double quote the user typed around the answer into "'", so allow one
# pair of single quotes around the whole answer ("0.01" -> '0.01').
_BARE_CLARIFICATION_NUM_RE = re.compile(
    r"^\s*'?\s*(?P<num>\d+(?:\.\d+)?|\.\d+)(?:\s+(?P<rest>[^\s']+))?\s*'?\s*$"
)
_DOC_NUMBER_RE = re.compile(
    r"(?<!\w)(?:document|doc|file|attachment|pasted text) ?(\d{1,2})(?![\w-])(?!\.\d)(?!,\d)",
    re.IGNORECASE,
)
# 3 Dec hand test ("Pay the 2 people and amounts in this doc"): a small count the user typed in front of
# one of these words stays visible, so the planner knows how many payments the USER asked for (its rule
# refuses to let a document decide that). A fixed word list: other phrasings ("split it 3 ways", "the
# first 2 rows of the table") are still masked; see failure_analysis.md section 3.1.
# 4 Dec: "times" added ("send 3 times 20 DAI"), so a repeat count is visible like a count of people.
_COUNT_NOUNS = (
    "people", "persons", "person", "recipients", "recipient", "payees", "payee", "payments", "payment",
    "transfers", "transfer", "sends", "transactions", "addresses", "address", "wallets", "wallet",
    "contacts", "friends", "names", "rows", "entries", "lines", "invoices", "accounts", "times",
)
# 3 Dec: a number typed as words is turned into digits, so it is masked like any typed number
# ("send two ETH" -> "send 2 ETH" -> <amount_1> <currency_1>). Only when the words stand directly
# before a token symbol or a count word above; other number words ("one of them") are left alone.
_UNIT_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS_WORDS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALE_WORDS = {"hundred": 100, "thousand": 1000}
_NUM_WORD_ALT = "|".join(sorted([*_UNIT_WORDS, *_TENS_WORDS, *_SCALE_WORDS], key=len, reverse=True))


def _parse_small(tokens: list[str], i: int) -> tuple[int | None, int]:
    """Parse 1..99 ('seven', 'twenty', 'twenty five') at tokens[i]; (None, i) if there is none."""
    if i < len(tokens) and tokens[i] in _TENS_WORDS:
        value = _TENS_WORDS[tokens[i]]
        if i + 1 < len(tokens) and tokens[i + 1] in _UNIT_WORDS and 1 <= _UNIT_WORDS[tokens[i + 1]] <= 9:
            return value + _UNIT_WORDS[tokens[i + 1]], i + 2
        return value, i + 1
    if i < len(tokens) and tokens[i] in _UNIT_WORDS:
        return _UNIT_WORDS[tokens[i]], i + 1
    return None, i


def _parse_below_thousand(tokens: list[str], i: int) -> tuple[int | None, int]:
    """Parse '[small hundred] [and] [small]' at tokens[i]."""
    small, j = _parse_small(tokens, i)
    if small is None:
        return None, i
    if j < len(tokens) and tokens[j] == "hundred":
        if not 1 <= small <= 9:
            return None, i
        value, j = small * 100, j + 1
        k = j + 1 if j < len(tokens) and tokens[j] == "and" else j
        rest, k2 = _parse_small(tokens, k)
        if rest is not None:
            return value + rest, k2
        return value, j
    return small, j


def _number_phrase_value(phrase: str) -> int | None:
    """Value of one well-formed number phrase ('two', 'twenty-five', 'two hundred and fifty',
    'two thousand five hundred'), or None if the words are not exactly one number."""
    tokens = [w for w in re.split(_NUM_SEP, phrase.lower()) if w]
    value, i = _parse_below_thousand(tokens, 0)
    if value is None:
        return None
    if i < len(tokens) and tokens[i] == "thousand":
        value, i = value * 1000, i + 1
        k = i + 1 if i < len(tokens) and tokens[i] == "and" else i
        rest, k2 = _parse_below_thousand(tokens, k)
        if rest is not None:
            value, i = value + rest, k2
    return value if i == len(tokens) else None


# Unicode hyphens and dashes (U+2010..U+2015) and the minus sign (U+2212), built with chr() so the
# source stays ASCII.
_DASH_CHARS = "".join(chr(c) for c in range(0x2010, 0x2016)) + chr(0x2212)
# Separators between number words: spaces, the ASCII hyphen and the dashes above.
_NUM_SEP = r"[\s\-" + _DASH_CHARS + r"]+"
_DECIMAL_WORDS = frozenset({"point", "dot", "decimal", "comma"})
# The last word (letters or digits, with . and , inside numbers) before a position, ignoring any
# spaces, hyphens, dashes or other punctuation in between.
_PREV_TOKEN_RE = re.compile(r"([\w.,]+)[^\w\n]*\Z")
_NUM_WORD = rf"(?:{_NUM_WORD_ALT})(?![A-Za-z])"
# One run of number words, consumed whole (possessive), so a long run is scanned once.
_NUM_RUN_RE = re.compile(
    rf"(?<![\w\-{_DASH_CHARS}])(?P<num>{_NUM_WORD}(?:{_NUM_SEP}(?:and{_NUM_SEP})?{_NUM_WORD})*+)",
    re.IGNORECASE,
)


def _continues_a_number(
    text: str, end: int, *, allow_and: bool = True, digit_names: tuple[str, ...] = ()
) -> bool:
    """True if the word before `end` is part of a number: a number word, a digit, or a decimal word.

    "one point five ETH" or "1 point five ETH" must not become "one point 5 ETH" (a masked amount
    of 5), so a run of number words is converted only when it starts the number.
    """
    before = _PREV_TOKEN_RE.search(text, max(0, end - 80), end)
    if before is None:
        return False
    prev = before.group(1).lower().rstrip(".,")
    if not prev:
        return False
    if prev in _UNIT_WORDS or prev in _TENS_WORDS or prev in _SCALE_WORDS or prev in _DECIMAL_WORDS:
        return True
    # Only a whole number ("1", "0.5", "1,") continues the number; a name that ends in a digit
    # ("Permit2", "v3", "uniswapv3") does not (3 Dec hand test: "swap on uniswap v3 two ETH").
    if _NUMERIC_TOKEN_RE.fullmatch(prev):
        # ...unless that digit ends a contact name ("Bob 2" in "pay Bob 2 two USDC")...
        head = text[: before.end(1)].lower()
        if any(head.endswith(n) and (len(head) == len(n) or not head[-len(n) - 1].isalnum()) for n in digit_names):
            return False
        # ...or a protocol name ("Uniswap v 3 two ETH").
        window_start = max(0, before.start(1) - 20)
        return not any(
            pm.end(1) == before.end(1)
            for pm in _PROTOCOL_NUMBER_RE.finditer(text, window_start, before.end(1) + 1)
        )
    # "one hundred and five" is one run already; "five and two ETH" is not one number.
    if prev == "and" and allow_and:
        return _continues_a_number(text, before.start(), allow_and=False, digit_names=digit_names)
    return False


def _number_words_to_digits(text: str, names: Sequence[str] = ()) -> str:
    """Rewrite a run of number words directly before a token symbol or a count word as digits.

    The whole run must read as exactly one number and must start the number; otherwise ("one and
    two ETH", "one point five ETH") it is left as typed, so a partly converted amount can never be
    masked as the wrong value.
    """
    # Contact names that end in a digit ("Bob 2"): that digit is part of the name, not the number.
    digit_names = tuple(n.strip().lower() for n in names if isinstance(n, str) and n.strip()[-1:].isdigit())
    followers = sorted({*(_default_currency_symbols()), *_COUNT_NOUNS}, key=len, reverse=True)
    follow_re = re.compile(
        r"\s+(?:" + "|".join(re.escape(f) for f in followers) + r")(?!\w)",
        re.IGNORECASE,
    )
    out: list[str] = []
    last = 0
    for m in _NUM_RUN_RE.finditer(text):
        if follow_re.match(text, m.end()) is None:
            continue
        if _continues_a_number(text, m.start(), digit_names=digit_names):
            continue
        value = _number_phrase_value(m.group("num"))
        if value is None:
            continue
        out.append(text[last:m.start()])
        out.append(str(value))
        last = m.end()
    out.append(text[last:])
    return "".join(out)


# 3 Dec hand test: the digit in a protocol name typed with a space ("Permit 2", "Uniswap v 3") is part
# of the name, not a number. Next to a token symbol it is still an amount ("permit 2 USDC").
_PROTOCOL_NUMBER_RE = re.compile(
    r"(?<!\w)(?:permit|(?:uni|sushi) ?swap ?v) ?(\d)(?![\w.,])",
    re.IGNORECASE,
)
_NUMERIC_TOKEN_RE = re.compile(r"\d[\d.,]*")


_COUNT_NUMBER_RE = re.compile(
    r"(?<![\w.,])(\d{1,2})(?![\w.,]) (?:" + "|".join(_COUNT_NOUNS) + r")\b",
    re.IGNORECASE,
)


_MIME_TO_EXT: dict[str, str] = {
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "image/png": ".png",
    "image/jpeg": ".jpg",
}


class Attachment(BaseModel):
    kind: Literal["doc"]
    text: str
    mime: str | None = None


def _strip_request_chars(text: str) -> str:
    if not text:
        return text
    stripped = text.translate(_STRIP_REQUEST_CHARS)
    return "".join(
        ch for ch in stripped
        if ch in ("\t", "\n", "\r") or unicodedata.category(ch) not in ("Cf", "Cc")
    )


def strip_request_chars(text: str) -> str:
    """Strip invisible, bidirectional, object-replacement, and control characters from user text."""
    return _strip_request_chars(text)


def _escape_brackets(text: str) -> str:
    if not text:
        return text
    return _ESCAPE_AMP_RE.sub("&amp;", text).replace("<", "&lt;").replace(">", "&gt;")


class TaggedRequest(BaseModel):
    text: str
    entries: list[DictEntry] = Field(default_factory=list)
    attachments: dict[str, str] = Field(default_factory=dict)
    attachment_names: dict[str, str] = Field(default_factory=dict)
    manifest: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _default_currency_symbols() -> list[str]:
    """Token symbols the tagger marks as <currency_i>: the built-ins plus tokens the user added.

    Read on every request, so a token added in Settings (LINK on Sepolia, say) is recognised at once.
    """
    tokens = default_token_list()
    symbols: list[str] = ["ETH"]
    for sym in _KNOWN_DEFAULT_SYMBOLS:
        try:
            tok = tokens.get(sym, 1)
        except ModuleError:
            continue
        if tok.symbol not in symbols:
            symbols.append(tok.symbol)
    seen = {s.upper() for s in symbols}
    for tok in tokens.all():
        if tok.symbol.upper() not in seen:
            seen.add(tok.symbol.upper())
            symbols.append(tok.symbol)
    return symbols


_GLUED_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"


def _separate_glued_amounts(text: str, symbols: Sequence[str]) -> str:
    """Insert one space between a known currency symbol and an amount written against it.

    ``1ETH`` and ``ETH1`` become ``1 ETH`` and ``ETH 1``. Spans that are already
    a URL, an ENS name, or a wallet address are left unchanged, and a symbol
    that is not in *symbols* (such as ``100LINK``) is left unchanged.
    """
    if not text or not symbols:
        return text
    protected: list[tuple[int, int]] = []
    for m in _URL_RE.finditer(text):
        start, end, _raw = _trim_url_match(m.start(), m.group(0))
        protected.append((start, end))
    protected.extend((m.start(), m.end()) for m in _ENS_RE.finditer(text))
    protected.extend((m.start(), m.end()) for m in _ADDR_RE.finditer(text))
    symbol = "|".join(re.escape(s) for s in sorted(set(symbols), key=len, reverse=True))
    glued = re.compile(
        rf"(?<![\w.-])(?<!\d,)(?P<amount>{_GLUED_AMOUNT})(?P<symbol>{symbol})(?!\w)"
        rf"|(?<!\w)(?P<symbol2>{symbol})(?P<amount2>{_GLUED_AMOUNT})(?![\w.-])(?!\.\d)(?!,\d)",
        re.IGNORECASE,
    )

    def _repl(match: re.Match[str]) -> str:
        if any(start <= match.start() and match.end() <= end for start, end in protected):
            return match.group(0)
        if match.group("amount") is not None:
            return f"{match.group('amount')} {match.group('symbol')}"
        return f"{match.group('symbol2')} {match.group('amount2')}"

    return glued.sub(_repl, text)


def _trim_url_match(start: int, raw: str) -> tuple[int, int, str]:
    end = start + len(raw)
    while raw:
        ch = raw[-1]
        if ch in ".,;:!?":
            raw = raw[:-1]
            end -= 1
        elif ch == ")" and raw.count(")") > raw.count("("):
            raw = raw[:-1]
            end -= 1
        elif ch == "]" and raw.count("]") > raw.count("["):
            raw = raw[:-1]
            end -= 1
        else:
            break
    return start, end, raw


def _overlaps(span: tuple[int, int], claimed: Iterable[tuple[int, int, str, str]]) -> bool:
    s, e = span
    return any(s < ce and cs < e for cs, ce, _, _ in claimed)


def _canon_key(ptype: str, raw: str) -> tuple[str, str]:
    if ptype == "crypto_address":
        normalized = "0x" + raw[2:] if raw.startswith(("0x", "0X")) else re.sub(r"\s+", "", raw)
        return normalized.lower(), normalized
    if ptype == "ens":
        return raw.lower(), raw
    if ptype == "amount":
        normalized = raw.replace(",", "") if _GROUPED_NUM_RE.fullmatch(raw) else raw
        if normalized.startswith("."):
            normalized = "0" + normalized
        return normalized, normalized
    if ptype == "currency":
        up = raw.upper()
        return up, up
    if ptype == "name":
        return raw.strip().lower(), raw
    if ptype == "email":
        cleaned = raw.strip()
        return cleaned.lower(), cleaned
    if ptype == "phone":
        cleaned = raw.strip()
        return re.sub(r"[^\d+]", "", cleaned), cleaned
    return raw, raw


def _compile_recognisers(address_book: dict[str, str]) -> tuple[re.Pattern[str], re.Pattern[str] | None]:
    names: list[str] = []
    seen_names: set[str] = set()
    for raw_name in address_book:
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ModuleError(MOD, "bad_address_book", f"address_book key must be a non-empty string, got {raw_name!r}")
        trimmed = raw_name.strip()
        low = trimmed.lower()
        if low not in seen_names:
            seen_names.add(low)
            names.append(trimmed)
    names.sort(key=len, reverse=True)

    currency_symbols = _default_currency_symbols()
    currency_re = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(s) for s in sorted(currency_symbols, key=len, reverse=True)) + r")(?!\w)",
        re.IGNORECASE,
    )
    name_re = (
        re.compile(r"(?<!\w)(?:" + "|".join(re.escape(n) for n in names) + r")(?!\w)", re.IGNORECASE)
        if names
        else None
    )
    return currency_re, name_re


def _scan_spans(
    text: str,
    currency_re: re.Pattern[str],
    name_re: re.Pattern[str] | None,
    pre_claimed: Sequence[tuple[int, int, str, str]] = (),
    *,
    reject_glued_addresses: bool = False,
    csv_mode: bool = False,
    mask_leftover_digits: bool = True,
    bare_amount_spans: Sequence[tuple[int, int]] = (),
    question_spans: Sequence[tuple[int, int]] = (),
) -> list[tuple[int, int, str, str]]:
    claimed: list[tuple[int, int, str, str]] = list(pre_claimed)

    def claim(start: int, end: int, ptype: str, raw: str) -> None:
        if start < end and not _overlaps((start, end), claimed):
            claimed.append((start, end, ptype, raw))

    for m in _URL_RE.finditer(text):
        s, e, raw = _trim_url_match(m.start(), m.group(0))
        claim(s, e, "url", raw)

    for m in _EMAIL_RE.finditer(text):
        claim(m.start(), m.end(), "email", m.group(0))

    tx_hash_spans = [(tm.start(), tm.end()) for tm in _TX_HASH_RE.finditer(text)]
    if reject_glued_addresses:
        for m in _RAW_ADDR_PREFIX_RE.finditer(text):
            s, e = m.start(), m.end()
            if _overlaps((s, e), claimed):
                continue
            if any(s < te and ts < e for ts, te in tx_hash_spans):
                continue
            before_glued = s > 0 and bool(_WORD_CHAR_RE.match(text[s - 1]))
            after_glued = e < len(text) and bool(_WORD_CHAR_RE.match(text[e]))
            if before_glued or after_glued:
                raise ModuleError(
                    MOD,
                    "malformed_address",
                    "wallet address cannot be attached to an adjacent word character",
                )

    for m in _ADDR_RE.finditer(text):
        claim(m.start(), m.end(), "crypto_address", m.group(0))

    for m in _SPACED_HEX_RE.finditer(text):
        joined = re.sub(r"\s+", "", m.group(0))
        if len(joined) >= 32 and re.search(r"[a-fA-F]", joined) and re.search(r"\d", joined):
            claim(m.start(), m.end(), "crypto_address", m.group(0))
    for m in _BARE_HEX_RE.finditer(text):
        claim(m.start(), m.end(), "crypto_address", m.group(0))

    for m in _PHONE_RE.finditer(text):
        claim(m.start(), m.end(), "phone", m.group(0))

    for m in _ENS_RE.finditer(text):
        claim(m.start(), m.end(), "ens", m.group(0))

    if reject_glued_addresses:
        for m in _ANY_ENS_RE.finditer(text):
            s, e = m.start(), m.end()
            if _overlaps((s, e), claimed):
                continue
            raise ModuleError(
                MOD,
                "bad_ens",
                f"{m.group(0)!r} is not an ASCII ENS name (non-ASCII names are rejected)",
                {"ens": m.group(0)},
            )

    currency_spans: list[tuple[int, int]] = []
    for m in currency_re.finditer(text):
        s, e = m.start(), m.end()
        if not _overlaps((s, e), claimed):
            claimed.append((s, e, "currency", m.group(0)))
            currency_spans.append((s, e))

    if name_re is not None:
        for m in name_re.finditer(text):
            claim(m.start(), m.end(), "name", m.group(0))

    def _is_adjacent_currency(s: int, e: int) -> bool:
        return any(
            (e < cs and text[e:cs].isspace()) or (ce < s and text[ce:s].isspace())
            for cs, ce in currency_spans
        )

    bare_set = set(bare_amount_spans)

    def _in_question(s: int, e: int) -> bool:
        return any(s < qe and qs < e for qs, qe in question_spans)

    clar_spans = [(cm.start(), cm.end()) for cm in _CLARIFICATION_MARKER_RE.finditer(text)]
    doc_num_spans = [(dm.start(1), dm.end(1)) for dm in _DOC_NUMBER_RE.finditer(text)]
    count_spans = [(cm.start(1), cm.end(1)) for cm in _COUNT_NUMBER_RE.finditer(text)]
    doc_num_spans += count_spans
    doc_num_spans += [(pm.start(1), pm.end(1)) for pm in _PROTOCOL_NUMBER_RE.finditer(text)]

    def _token_follows(e: int) -> bool:
        return any(e < cs and text[e:cs].isspace() for cs, _ce in currency_spans)

    def _visible_count(s: int, e: int) -> bool:
        # 4 Dec: "send 20 DAI 3 times": a count word right after the number makes it a count even
        # when a token stands just before it; a token right after it ("3 ETH people") still wins.
        return (s, e) in count_spans and not _token_follows(e)
    num_re =_CSV_NUM_RE if csv_mode else _NUM_RE
    for m in num_re.finditer(text):
        s, e = m.start(), m.end()
        if _overlaps((s, e), claimed):
            continue
        if any(s >= cs and e <= ce for cs, ce in clar_spans):
            continue
        if not _is_adjacent_currency(s, e) and any(s == ds and e == de for ds, de in doc_num_spans):
            continue
        if _visible_count(s, e):
            continue
        is_amt = (not _in_question(s, e)) and ((s, e) in bare_set or _is_adjacent_currency(s, e))
        claim(s, e, "amount" if is_amt else "number", m.group(0))

    amount_only_pats = (_CSV_LEADING_DOT_NUM_RE,) if csv_mode else (_GROUPED_NUM_RE, _LEADING_DOT_NUM_RE)
    for pat in amount_only_pats:
        for m in pat.finditer(text):
            s, e = m.start(), m.end()
            if _overlaps((s, e), claimed):
                continue
            if not _in_question(s, e) and ((s, e) in bare_set or _is_adjacent_currency(s, e)):
                claim(s, e, "amount", m.group(0))
            elif _in_question(s, e) and _is_adjacent_currency(s, e):
                claim(s, e, "number", m.group(0))

    if mask_leftover_digits:
        if not csv_mode:
            for m in _EXTRA_AMOUNT_RE.finditer(text):
                s, e = m.start(), m.end()
                if _overlaps((s, e), claimed):
                    continue
                if any(s < te and ts < e for ts, te in tx_hash_spans):
                    continue
                if any(s >= cs and e <= ce for cs, ce in clar_spans):
                    continue
                if not _is_adjacent_currency(s, e) and any(s < de and ds < e for ds, de in doc_num_spans):
                    continue
                if _visible_count(s, e):
                    continue
                is_amt = (
                    m.group("fiat") is None
                    and (not _in_question(s, e))
                    and ((s, e) in bare_set or _is_adjacent_currency(s, e))
                )
                claim(s, e, "amount" if is_amt else "number", m.group(0))

        leftover_re = _CSV_LEFTOVER_DIGIT_RE if csv_mode else _LEFTOVER_DIGIT_RE
        for m in leftover_re.finditer(text):
            s, e = m.start(), m.end()
            if _overlaps((s, e), claimed):
                continue
            if any(s < te and ts < e for ts, te in tx_hash_spans):
                continue
            if any(s >= cs and e <= ce for cs, ce in clar_spans):
                continue
            if not _is_adjacent_currency(s, e) and any(s < de and ds < e for ds, de in doc_num_spans):
                continue
            if _visible_count(s, e):
                continue
            claim(s, e, "number", m.group(0))

    claimed.sort(key=lambda item: (item[0], item[1]))
    return claimed


def _generated_doc_name(doc_idx: int, mime: str | None) -> str:
    if mime is None:
        ext = ".txt"
    else:
        base_mime = mime.split(";", 1)[0].strip().lower()
        ext = _MIME_TO_EXT.get(base_mime)
        if ext is None:
            raise ModuleError(
                MOD,
                "unsupported_attachment_type",
                f"unsupported attachment MIME type: {mime!r}",
                {"mime": mime},
            )
    return f"document{doc_idx}{ext}"


def _manifest_line(
    doc_name: str,
    att_id: str,
    att_text: str,
    currency_re: re.Pattern[str],
    name_re: re.Pattern[str] | None,
    *,
    csv_mode: bool = False,
) -> str:
    spans = _scan_spans(att_text, currency_re, name_re, csv_mode=csv_mode, mask_leftover_digits=False)
    distinct: dict[str, set[str]] = {t: set() for t in MANIFEST_TYPE_ORDER}
    for _s, _e, ptype, raw in spans:
        ckey, _ = _canon_key(ptype, raw)
        distinct[ptype].add(ckey)

    parts: list[str] = []
    for ptype in MANIFEST_TYPE_ORDER:
        count = len(distinct[ptype])
        if count > 0:
            label = f"{MAX_MANIFEST_COUNT}+" if count > MAX_MANIFEST_COUNT else str(count)
            parts.append(f"{label} {ptype}")
    if not parts:
        return f"[attached: {doc_name} ({att_id}) contains no values]"
    return f"[attached: {doc_name} ({att_id}) contains {', '.join(parts)}]"


def _split_paste_blocks(text: str) -> list[tuple[bool, str]]:
    """Validate and split `text` into `(is_paste, segment)` pieces."""
    segments: list[tuple[bool, str]] = []
    cursor = 0
    in_paste = False
    for m in _PASTE_TAG_RE.finditer(text):
        tag = m.group(0)
        if tag == "<paste>":
            if in_paste:
                raise ModuleError(MOD, "bad_paste_block", "paste blocks must not nest")
            if m.start() > cursor:
                segments.append((False, text[cursor:m.start()]))
            in_paste = True
            cursor = m.end()
        else:
            if not in_paste:
                raise ModuleError(MOD, "bad_paste_block", "unmatched '</paste>' closing tag")
            block = text[cursor:m.start()]
            if not block.strip():
                raise ModuleError(MOD, "bad_paste_block", "paste block must not be empty")
            segments.append((True, block))
            in_paste = False
            cursor = m.end()
    if in_paste:
        raise ModuleError(MOD, "bad_paste_block", "unclosed '<paste>' opening tag")
    if cursor < len(text):
        segments.append((False, text[cursor:]))
    return segments


def tag_request(
    text: str,
    address_book: dict[str, str],
    attachments: Sequence[Attachment] = (),
    *,
    injection_classifier: Any = None,
    protections_off: frozenset[str] = frozenset(),
) -> TaggedRequest:
    """Tag sensitive spans in typed/pasted `text`, assign attachment ids, and build manifest lines."""
    if not isinstance(text, str):
        raise ModuleError(MOD, "bad_request", f"request text must be a string, got {type(text).__name__}")
    if not isinstance(address_book, dict):
        raise ModuleError(MOD, "bad_address_book", "address_book must be a dict")
    if isinstance(attachments, (str, bytes, dict)) or not isinstance(attachments, Sequence):
        raise ModuleError(MOD, "bad_attachments", "attachments must be a sequence of Attachment objects")
    # Split on the raw text first, then strip inside each piece. A paste tag that only appears
    # after stripping (red team 3 Dec, T-C1) stays plain text inside its block (escaped later),
    # so it cannot end the paste block early.
    segments = [(is_paste, _strip_request_chars(seg)) for is_paste, seg in _split_paste_blocks(text)]
    text = "".join(
        f"<paste>{seg}</paste>" if is_paste else seg for is_paste, seg in segments
    )
    # The limit is on what the user typed: clarification lines the session appended (up to five
    # questions with answers of at most 500 characters each) do not count towards it.
    typed_len = len(_CLARIFICATION_LINE_RE.sub("", text).rstrip("\n"))
    if typed_len > MAX_REQUEST_CHARS:
        raise ModuleError(
            MOD,
            "request_too_long",
            f"request text exceeds {MAX_REQUEST_CHARS} characters",
            {"length": typed_len, "max_length": MAX_REQUEST_CHARS},
        )

    if len(attachments) > MAX_ATTACHMENTS:
        raise ModuleError(
            MOD,
            "too_many_attachments",
            f"at most {MAX_ATTACHMENTS} attachments allowed, got {len(attachments)}",
            {"count": len(attachments), "max_attachments": MAX_ATTACHMENTS},
        )

    whole_request = "".join(seg for _is_paste, seg in segments).strip()
    if attachments:
        if not whole_request:
            raise ModuleError(
                MOD,
                "document_needs_explanation",
                "request with attachments must say what each document is and what to do with it",
            )
    elif not whole_request:
        raise ModuleError(MOD, "empty_request", "request text must not be empty")

    for doc_idx, att in enumerate(attachments, start=1):
        if not isinstance(att, Attachment):
            raise ModuleError(MOD, "bad_attachments", f"attachment at index {doc_idx - 1} must be an Attachment")
        if not att.text.strip():
            raise ModuleError(MOD, "empty_attachment", f"attachment {doc_idx} is empty")
        if len(att.text) > MAX_ATTACHMENT_CHARS:
            raise ModuleError(
                MOD,
                "attachment_too_long",
                f"attachment {doc_idx} exceeds {MAX_ATTACHMENT_CHARS} characters",
                {"length": len(att.text), "max_length": MAX_ATTACHMENT_CHARS},
            )

    # Tokens added in Settings (LINK, say) count as known words, like the built-in symbols.
    screening.configure_vocab([*address_book.keys(), *(t.symbol for t in default_token_list().all())])
    warnings: list[str] = []

    def _warn(code: str) -> None:
        if code not in warnings:
            warnings.append(code)

    screened_segments: list[tuple[bool, str]] = []
    last_idx = len(segments) - 1
    for idx, (is_paste, seg) in enumerate(segments):
        seg_source = "paste" if is_paste else "user"
        lead_ws, core, trail_ws = _BOUNDARY_WS_RE.match(seg).groups()  # type: ignore[union-attr]
        if "secret_screening" not in protections_off:
            sec_res = screening.screen_secrets(seg, source=seg_source)
            text_after_sec = sec_res.clean_text
        else:
            text_after_sec = seg
        # Number words become digits only AFTER the secret check: a seed phrase with "six person" in
        # it must still be caught as a seed phrase, not read as "6 person" (red team 3 Dec, T-C4).
        text_after_sec = _number_words_to_digits(text_after_sec, list(address_book))

        if "injection_screening" not in protections_off:
            inj_res = screening.screen_injection(
                text_after_sec,
                source=seg_source,
                classifier=injection_classifier,
            )
            if inj_res.suspicious_removed:
                _warn("suspicious_text_removed")
            inj_clean = inj_res.clean_text
            suspicious_removed = inj_res.suspicious_removed
        else:
            inj_clean = text_after_sec
            suspicious_removed = False

        # Preserve whitespace only next to internal <paste>/</paste> boundaries;
        # outer leading/trailing whitespace of <user> stays trimmed by sanitize_unicode.
        keep_lead = not is_paste and idx > 0
        keep_trail = not is_paste and idx < last_idx
        if inj_clean:
            safe_lead = ("\n\n" if lead_ws.count("\n") >= 3 else re.sub(r"[ \t]+", " ", lead_ws)) if keep_lead else ""
            safe_trail = ("\n\n" if trail_ws.count("\n") >= 3 else re.sub(r"[ \t]+", " ", trail_ws)) if keep_trail else ""
            clean_seg = f"{safe_lead}{inj_clean}{safe_trail}"
        elif not core and not suspicious_removed and keep_lead and keep_trail:
            clean_seg = "\n\n" if seg.count("\n") >= 3 else re.sub(r"[ \t]+", " ", seg)
        else:
            clean_seg = ""
        screened_segments.append((is_paste, _escape_brackets(clean_seg)))

    whole_after = "".join(seg for _is_paste, seg in screened_segments).strip()
    if attachments:
        if not whole_after:
            raise ModuleError(
                MOD,
                "document_needs_explanation",
                "request with attachments must say what each document is and what to do with it",
            )
    elif not whole_after:
        raise ModuleError(MOD, "empty_request", "request text must not be empty")

    att_items: list[tuple[str, str, str]] = []
    for doc_idx, att in enumerate(attachments, start=1):
        clean_att, att_warnings = screening.screen_untrusted_text(
            att.text,
            source="doc",
            classifier=injection_classifier if "injection_screening" not in protections_off else None,
            block_on_smuggling=True,
            warn_cb=_warn,
            protections_off=protections_off,
        )
        _ = att_warnings
        if not clean_att.strip():
            raise ModuleError(MOD, "empty_attachment", f"attachment {doc_idx} is empty")
        doc_name = _generated_doc_name(doc_idx, att.mime)
        att_items.append((doc_name, f"<doc_{doc_idx}>", clean_att))

    currency_re, name_re = _compile_recognisers(address_book)
    symbols = _default_currency_symbols()
    separated_segments = [
        (is_paste, _separate_glued_amounts(seg, symbols))
        for is_paste, seg in screened_segments
    ]
    scanned: list[tuple[bool, str, list[tuple[int, int]], list[tuple[int, int, str, str]]]] = []
    for is_paste, seg in separated_segments:
        q_spans: list[tuple[int, int]] = []
        bare_spans: list[tuple[int, int]] = []
        if not is_paste:
            parsed_line_starts: set[int] = set()
            for cm in _CLARIFICATION_LINE_RE.finditer(seg):
                parsed_line_starts.add(cm.start())
                q_spans.append((cm.start("q"), cm.end("q")))
                ans_text = cm.group("a")
                bm = _BARE_CLARIFICATION_NUM_RE.fullmatch(ans_text)
                if bm is not None:
                    rest = bm.group("rest")
                    if rest is None or currency_re.fullmatch(rest) is not None:
                        a_base = cm.start("a")
                        bare_spans.append((a_base + bm.start("num"), a_base + bm.end("num")))
            # Fail closed: a clarification line that does not parse cannot be split into the
            # model's question and the user's answer, so the whole line counts as question text
            # (no amount promotion, no upgrade to user origin).
            for lm in _CLARIFICATION_ANY_LINE_RE.finditer(seg):
                if lm.start() not in parsed_line_starts:
                    q_spans.append((lm.start(), lm.end()))
        claimed = _scan_spans(
            seg,
            currency_re,
            name_re,
            reject_glued_addresses=True,
            bare_amount_spans=bare_spans,
            question_spans=q_spans,
        )
        scanned.append((is_paste, seg, q_spans, claimed))

    typed_keys: set[tuple[str, str]] = {
        (ptype, _canon_key(ptype, raw)[0])
        for is_paste, _seg, q_spans, claimed in scanned
        if not is_paste
        for s, e, ptype, raw in claimed
        if not any(qs < e and s < qe for qs, qe in q_spans)
    }

    counters: dict[str, int] = {}
    placeholders: dict[tuple[str, str], str] = {}
    entries: list[DictEntry] = []
    parts: list[str] = []

    for is_paste, seg, _q_spans, claimed in scanned:
        seg_parts: list[str] = []
        cursor = 0
        for s, e, ptype, raw in claimed:
            seg_parts.append(seg[cursor:s])
            ckey, stored_val = _canon_key(ptype, raw)
            ph = placeholders.get((ptype, ckey))
            if ph is None:
                idx = counters.get(ptype, 0) + 1
                counters[ptype] = idx
                ph = f"<{ptype}_{idx}>"
                placeholders[(ptype, ckey)] = ph
                origins = {"user"} if (ptype, ckey) in typed_keys else {"paste"}
                entries.append(DictEntry(placeholder=ph, value=stored_val, origins=origins))
            seg_parts.append(ph)
            cursor = e
        seg_parts.append(seg[cursor:])
        rendered = "".join(seg_parts)
        parts.append(f"<paste>{rendered}</paste>" if is_paste else rendered)

    user_block = f"<user>{''.join(parts)}</user>"

    att_map = {att_id: att_text for _doc_name, att_id, att_text in att_items}
    att_names = {att_id: doc_name for doc_name, att_id, _att_text in att_items}
    manifest = [
        _manifest_line(doc_name, att_id, att_text, currency_re, name_re, csv_mode=doc_name.endswith(".csv"))
        for doc_name, att_id, att_text in att_items
    ]
    full_text = f"{user_block}\n" + "\n".join(manifest) if manifest else user_block

    return TaggedRequest(
        text=full_text,
        entries=entries,
        attachments=att_map,
        attachment_names=att_names,
        manifest=manifest,
        warnings=warnings,
    )
