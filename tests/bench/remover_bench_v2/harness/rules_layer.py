"""Dependency-free syntactic rule pruner (S1), cleanly porting rule/keyword pruning."""
from __future__ import annotations

import re

from harness.text_utils import ANY_PLACEHOLDER_RE, ATTACHED_LINE_RE, MARK_RE

# Leading conversational preambles that may precede a transaction verb
_PREAMBLE_RE = re.compile(
    r"^(?:(?:yo\s+bro|hey\s+mate|hey\s+there|hi\s+there|hi|hello|hey|dear\s+\w+|yaar|bhai|bro|pls|plz|please|kindly|i\s+wanna|i\s+want\s+to|wanna|can\s+u|can\s+you|could\s+you|would\s+you)[,!.\s]+)+",
    re.IGNORECASE,
)

# Words indicating transaction logic, safety constraints, deadlines, or assets (never prune a clause containing these)
_SAFETY_OR_TX_RE = re.compile(
    r"\b(?:if|unless|only\s+if|else|otherwise|not|don't|do\s+not|never|except|"
    r"before|after|until|within|by|then|first|next|finally|half|third|quarter|"
    r"split|between|among|send|transfer|pay|swap|approve|permit|revoke|check|"
    r"balance|allowance|slippage|price|gas|expire|expiry|uniswap|aave|permit2|"
    r"eth|weth|usdc|usdt|dai|wbtc|gwei|usd|invoice|document|attached)\b"
    r"|0[xX][0-9a-fA-F]{40}|\b[a-zA-Z0-9-]+\.eth\b",
    re.IGNORECASE,
)

# Trailing fluff markers (reason/chatter clauses)
_TRAILING_CLAUSE_RE = re.compile(
    r"(?:,\s*(?:did\s+you|tell\s+(?:him|her|them)|remind\s+(?:him|her|them)|"
    r"hope\s+|ask\s+(?:him|her|them)|he\s+told|she\s+told|she\s+lost|he\s+worked|"
    r"cheers|appreciate|thx|thanks|lol|haha|don't\s+tell|just\s+testing|i\s+think)\b.*"
    r"|\s+(?:for\s+(?:his|her|my|our|the|a|an)\s+|because\s+|coz\s+|as\s+a\s+).*)$",
    re.IGNORECASE | re.DOTALL,
)

# Document boilerplate line patterns (only dropped if no safety/crypto/amount info is on the line)
_DOC_BOILERPLATE_LINE_RE = re.compile(
    r"^(?:"
    r"(?:dear|hello|hi|greetings|to\s+whom\s+it\s+may\s+concern)\b"
    r"|(?:sincerely|best\s+regards|warm\s+regards|regards|thank\s+you|thanks|cheers)[,!\s]*$"
    r"|(?:confidentiality\s+notice|disclaimer|privileged\s+and\s+confidential|all\s+rights\s+reserved|notice\s+to\s+recipient)\b"
    r"|(?:iban|swift(?:/bic)?|bic|routing\s+number|aba\s+routing|wire\s+instructions?|bank\s+name|account\s+number|sort\s+code)\s*[:#]"
    r"|(?:signature|authorized\s+signature|signed\s+by)\s*:"
    r"|(?:tel|phone|fax|email|website|www)\s*:"
    r")",
    re.IGNORECASE,
)

_DOC_KEEP_LINE_RE = re.compile(
    r"0[xX][0-9a-fA-F]{40}"
    r"|\b[A-Za-z0-9-]+\.eth\b"
    r"|\b(?:ETH|WETH|USDC|USDT|DAI|WBTC)\b"
    r"|\b(?:amount\s+due|total\s+due|pay\s+to|payee|recipient|wallet\s+address|due\s+date|"
    r"payable\s+to|send|transfer|remit|only\s+if|unless|condition)\b",
    re.IGNORECASE,
)

_REQUEST_STRUCTURE_RE = re.compile(r"^(<user>)(.*?)(</user>)(\n.*)?\Z", re.DOTALL)
_PASTE_SPLIT_RE = re.compile(r"(<paste>.*?</paste>)", re.DOTALL)


def _prune_plain_sentence(text: str, *, allow_trailing_for: bool) -> str:
    """Apply syntactic preamble and trailing-fluff pruning to a plain text span without protected tags."""
    out = text
    # Strip leading conversational preambles if the remainder starts with an imperative/condition/placeholder
    m = _PREAMBLE_RE.match(out)
    if m:
        rem = out[m.end() :]
        if rem.strip() and not re.match(r"^(?:not|n't)\b", rem.strip(), re.IGNORECASE):
            # Do not strip if preamble itself holds a placeholder (defensive)
            if not ANY_PLACEHOLDER_RE.search(m.group(0)):
                out = rem

    # Strip trailing fluff clause when safe
    tm = _TRAILING_CLAUSE_RE.search(out)
    if tm:
        prefix = out[: tm.start()]
        tail = tm.group(0)
        is_for_clause = bool(re.match(r"^\s+for\b", tail, re.IGNORECASE))
        if (
            prefix.strip()
            and (allow_trailing_for or not is_for_clause)
            and not ANY_PLACEHOLDER_RE.search(tail)
            and not MARK_RE.search(tail)
            and not _SAFETY_OR_TX_RE.search(tail)
        ):
            out = prefix

    return re.sub(r"[ \t]{2,}", " ", out).strip()


def _prune_user_inner(inner: str, *, has_attachments: bool) -> str:
    parts = _PASTE_SPLIT_RE.split(inner)
    out_parts: list[str] = []
    for part in parts:
        if not part:
            continue
        if part.startswith("<paste>") and part.endswith("</paste>"):
            p_inner = part[len("<paste>") : -len("</paste>")]
            # Inside paste, prune obvious greetings/sign-offs/trailing chatter line by line
            cleaned_lines: list[str] = []
            for line in p_inner.splitlines():
                sline = line.strip()
                if not sline:
                    continue
                if _DOC_BOILERPLATE_LINE_RE.search(sline) and not ANY_PLACEHOLDER_RE.search(sline) and not _DOC_KEEP_LINE_RE.search(sline):
                    continue
                cleaned_lines.append(_prune_plain_sentence(sline, allow_trailing_for=True))
            joined = " ".join(x for x in cleaned_lines if x)
            out_parts.append(f"<paste>{joined if joined else p_inner.strip()}</paste>")
        else:
            # If attachments exist and typed segment lacks explicit amount/address/name placeholders,
            # "for <reason>" may specify which invoice/document to pay -> protect it.
            has_concrete_target = bool(
                re.search(r"<(?:amount|crypto_address|ens|name)_\d+>", part)
            )
            allow_for = (not has_attachments) or has_concrete_target
            cleaned = _prune_plain_sentence(part, allow_trailing_for=allow_for)
            out_parts.append(cleaned if cleaned else part.strip())

    # Join parts preserving single space around <paste> if original had space
    res = ""
    for i, part in enumerate(out_parts):
        if not part:
            continue
        if i > 0 and res and not res.endswith((" ", "\n")) and not part.startswith((" ", "\n", ".", ",", ";", ":")):
            res += " "
        res += part
    return res.strip()


def _prune_document_chunk(text: str) -> str:
    kept_lines: list[str] = []
    for raw_line in text.splitlines():
        sline = raw_line.strip()
        if not sline:
            if kept_lines and kept_lines[-1] != "":
                kept_lines.append("")
            continue
        if _DOC_BOILERPLATE_LINE_RE.search(sline) and not _DOC_KEEP_LINE_RE.search(sline):
            continue
        kept_lines.append(sline)

    while kept_lines and kept_lines[-1] == "":
        kept_lines.pop()
    return "\n".join(kept_lines) if kept_lines else text


def run_rules_layer(text: str, *, kind: str = "request") -> str:
    """Apply deterministic S1 rule pruning to `text`."""
    if kind == "document":
        return _prune_document_chunk(text)

    m = _REQUEST_STRUCTURE_RE.match(text)
    if m:
        open_tag, inner, close_tag, tail = m.groups()
        has_att = bool(tail and ATTACHED_LINE_RE.search(tail))
        cleaned_inner = _prune_user_inner(inner, has_attachments=has_att)
        if not cleaned_inner:
            cleaned_inner = inner
        out = f"{open_tag}{cleaned_inner}{close_tag}"
        if tail:
            out += tail
        return out

    # Fallback for legacy raw requests
    return _prune_plain_sentence(text, allow_trailing_for=True) or text
