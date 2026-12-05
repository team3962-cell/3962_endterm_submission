"""Stand-in anonymizing tagger for user requests and attachment manifests (no model, no network).

NOTE: This module is a deterministic code-only STAND-IN for the teammate's
real anonymizer so the end-to-end flow can run. It only tags the grammar
described below; anything outside that grammar (such as capitalized names
absent from the address book) stays as plain text.

Purpose:
    Replace sensitive spans in a user's plain-text request (which may include
    <paste>...</paste> blocks) with typed placeholders (<crypto_address_i>,
    <ens_i>, <url_i>, <email_i>, <phone_i>, <currency_i>, <amount_i>,
    <number_i>, <name_i>), strip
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
    - bad_paste_block: invalid, nested, empty, or >10 <paste>...</paste> blocks.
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
from ..dag import DictEntry

MOD = "front.tagger"
MAX_REQUEST_CHARS = 4000
MAX_PASTE_BLOCKS = 10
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
    r"(?<![A-Za-z0-9_.+-])[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?![A-Za-z0-9_.-])"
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
_RAW_ADDR_PREFIX_RE = re.compile(r"0[xX][0-9a-fA-F]{40}")
_TX_HASH_RE = re.compile(r"(?<![A-Za-z0-9_])0[xX][0-9a-fA-F]{64}(?![A-Za-z0-9_])")
_WORD_CHAR_RE = re.compile(r"\w")
_ENS_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:[A-Za-z0-9-]+\.)+eth(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])",
    re.IGNORECASE,
)
_NUM_RE = re.compile(r"(?<![\w.-])(?<!\d,)\d+(?:\.\d+)?(?![\w-])(?!\.\d)(?!,\d)")
_GROUPED_NUM_RE = re.compile(r"(?<![\w.-])(?<!\d,)\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\w-])(?!\.\d)(?!,\d)")
_LEADING_DOT_NUM_RE = re.compile(r"(?<![\w.-])(?<!\d,)\.\d+(?![\w-])(?!\.\d)(?!,\d)")
_CLARIFICATION_MARKER_RE = re.compile(r"\[clarification [12]\]")
_DOC_NUMBER_RE = re.compile(
    r"(?<!\w)(?:document|doc|file|attachment|pasted text) ?(\d{1,2})(?![\w-])(?!\.\d)(?!,\d)",
    re.IGNORECASE,
)


_MIME_TO_EXT: dict[str, str] = {
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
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
    tokens = default_token_list()
    symbols: list[str] = ["ETH"]
    for sym in _KNOWN_DEFAULT_SYMBOLS:
        try:
            tok = tokens.get(sym, 1)
        except ModuleError:
            continue
        if tok.symbol not in symbols:
            symbols.append(tok.symbol)
    return symbols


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
        normalized = "0x" + raw[2:] if raw.startswith(("0x", "0X")) else raw
        return normalized.lower(), normalized
    if ptype == "ens":
        return raw.lower(), raw
    if ptype == "amount":
        normalized = raw.replace(",", "")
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

    if reject_glued_addresses:
        tx_hash_spans = [(tm.start(), tm.end()) for tm in _TX_HASH_RE.finditer(text)]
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

    for m in _PHONE_RE.finditer(text):
        claim(m.start(), m.end(), "phone", m.group(0))

    for m in _ENS_RE.finditer(text):
        claim(m.start(), m.end(), "ens", m.group(0))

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

    clar_spans = [(cm.start(), cm.end()) for cm in _CLARIFICATION_MARKER_RE.finditer(text)]
    doc_num_spans = [(dm.start(1), dm.end(1)) for dm in _DOC_NUMBER_RE.finditer(text)]
    for m in _NUM_RE.finditer(text):
        s, e = m.start(), m.end()
        if _overlaps((s, e), claimed):
            continue
        if any(s >= cs and e <= ce for cs, ce in clar_spans):
            continue
        if not _is_adjacent_currency(s, e) and any(s == ds and e == de for ds, de in doc_num_spans):
            continue
        claim(s, e, "amount" if _is_adjacent_currency(s, e) else "number", m.group(0))

    for pat in (_GROUPED_NUM_RE, _LEADING_DOT_NUM_RE):
        for m in pat.finditer(text):
            s, e = m.start(), m.end()
            if _overlaps((s, e), claimed):
                continue
            if _is_adjacent_currency(s, e):
                claim(s, e, "amount", m.group(0))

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
) -> str:
    spans = _scan_spans(att_text, currency_re, name_re)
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
    paste_count = 0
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
            paste_count += 1
            if paste_count > MAX_PASTE_BLOCKS:
                raise ModuleError(
                    MOD,
                    "bad_paste_block",
                    f"at most {MAX_PASTE_BLOCKS} paste blocks allowed",
                    {"max_paste_blocks": MAX_PASTE_BLOCKS},
                )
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
) -> TaggedRequest:
    """Tag sensitive spans in typed/pasted `text`, assign attachment ids, and build manifest lines."""
    if not isinstance(text, str):
        raise ModuleError(MOD, "bad_request", f"request text must be a string, got {type(text).__name__}")
    if not isinstance(address_book, dict):
        raise ModuleError(MOD, "bad_address_book", "address_book must be a dict")
    if isinstance(attachments, (str, bytes, dict)) or not isinstance(attachments, Sequence):
        raise ModuleError(MOD, "bad_attachments", "attachments must be a sequence of Attachment objects")
    text = _strip_request_chars(text)
    segments = _split_paste_blocks(text)
    if len(text) > MAX_REQUEST_CHARS:
        raise ModuleError(
            MOD,
            "request_too_long",
            f"request text exceeds {MAX_REQUEST_CHARS} characters",
            {"length": len(text), "max_length": MAX_REQUEST_CHARS},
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

    screening.configure_vocab(address_book.keys())
    warnings: list[str] = []

    def _warn(code: str) -> None:
        if code not in warnings:
            warnings.append(code)

    screened_segments: list[tuple[bool, str]] = []
    last_idx = len(segments) - 1
    for idx, (is_paste, seg) in enumerate(segments):
        seg_source = "paste" if is_paste else "user"
        lead_ws, core, trail_ws = _BOUNDARY_WS_RE.match(seg).groups()  # type: ignore[union-attr]
        sec_res = screening.screen_secrets(seg, source=seg_source)
        inj_res = screening.screen_injection(
            sec_res.clean_text,
            source=seg_source,
            classifier=injection_classifier,
        )
        if inj_res.suspicious_removed:
            _warn("suspicious_text_removed")
        # Preserve whitespace only next to internal <paste>/</paste> boundaries;
        # outer leading/trailing whitespace of <user> stays trimmed by sanitize_unicode.
        keep_lead = not is_paste and idx > 0
        keep_trail = not is_paste and idx < last_idx
        if inj_res.clean_text:
            safe_lead = ("\n\n" if lead_ws.count("\n") >= 3 else re.sub(r"[ \t]+", " ", lead_ws)) if keep_lead else ""
            safe_trail = ("\n\n" if trail_ws.count("\n") >= 3 else re.sub(r"[ \t]+", " ", trail_ws)) if keep_trail else ""
            clean_seg = f"{safe_lead}{inj_res.clean_text}{safe_trail}"
        elif not core and not inj_res.suspicious_removed and keep_lead and keep_trail:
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
            classifier=injection_classifier,
            block_on_smuggling=True,
            warn_cb=_warn,
        )
        _ = att_warnings
        if not clean_att.strip():
            raise ModuleError(MOD, "empty_attachment", f"attachment {doc_idx} is empty")
        doc_name = _generated_doc_name(doc_idx, att.mime)
        att_items.append((doc_name, f"<doc_{doc_idx}>", clean_att))

    currency_re, name_re = _compile_recognisers(address_book)
    scanned = [
        (is_paste, seg, _scan_spans(seg, currency_re, name_re, reject_glued_addresses=True))
        for is_paste, seg in screened_segments
    ]
    typed_keys: set[tuple[str, str]] = {
        (ptype, _canon_key(ptype, raw)[0])
        for is_paste, _seg, claimed in scanned
        if not is_paste
        for _s, _e, ptype, raw in claimed
    }

    counters: dict[str, int] = {}
    placeholders: dict[tuple[str, str], str] = {}
    entries: list[DictEntry] = []
    parts: list[str] = []

    for is_paste, seg, claimed in scanned:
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
        _manifest_line(doc_name, att_id, att_text, currency_re, name_re)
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
