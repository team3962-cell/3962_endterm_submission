"""websearch(source, type, description?): fetch a URL or run a search query, extract, and validate.

Purpose:
    Execute untrusted web reads via `ToolContext.fetch_url` (for URLs) or `ToolContext.search`
    (for questions), strip delimiter tags to a fixed point, invoke `ToolContext.extract`,
    and deterministically validate the answer via `webfetch.validate_answer`.

Inputs / Outputs:
    - args: {"source": str (URL or question), "type": "address"|"amount"|"yes_no"|"text",
             "description": optional str (max 80 chars)}
    - ToolResult(tool="websearch", value=<validated>, trusted=False, origins={"web"},
                 meta={"source", "type", "kind": "url"|"search", ...optional "description"})

Failure codes:
    - ModuleError("tool.websearch", "bad_arguments", ...): wrong argument keys.
    - ModuleError("tool.websearch", "bad_type", ...): type not in {address, amount, yes_no, text}.
    - ModuleError("tool.websearch", "bad_description", ...): description is not a non-empty string.
    - ModuleError("tool.websearch", "description_too_long", ...): description exceeds 80 chars after stripping.
    - ModuleError("tool.websearch", "bad_question", ...): empty or non-string source.
    - ModuleError("tool.websearch", "question_too_long", ...): search query exceeds 300 chars.
    - ModuleError("tool.websearch", "bad_url", ...): non-http/https scheme or malformed URL.
    - ModuleError("tool.websearch", "wallet_data_in_question", ...): 0x+40-hex address in query, URL query, or description.
    - ModuleError("tool.websearch", "name_in_query", ...): source carried a <name_k> placeholder or
      repeated a contact/Dict name literally present in the masked prompt.
    - ModuleError("tool.websearch", "missing_context", ...): required fetch_url/search/extract callback is None.
    - ModuleError("tool.websearch", "bad_backend_result", ...): fetch_url/search callback returned non-string.
    - ModuleError("tool.websearch", "bad_backend_result", ...): fetch/search/extract returned non-text.
    - ModuleError("tool.websearch", "not_in_page"|"bad_answer", ...): extractor returned not_found
      or validation failed (`details={"type", "reason"}`, never page text or raw reply).
"""
from __future__ import annotations
import logging
import re
from typing import Any, Iterable, Optional
import urllib.parse

from .. import screening
from ..core import ArgSpec, ModuleError, ToolContext, ToolResult, ToolSpec
from ..webfetch.validate import (
    TEXT_TRUNCATED_NOTE,
    cut_for_text_answer,
    clean_untrusted_text,
    strip_tags,
    validate_address_with_ens,
    validate_answer,
    validate_yes_no_with_quote,
)
from .base import TOOLS, Tool

log = logging.getLogger("access_layer.tools.websearch")

_ADDR_RE = re.compile(r"0[xX][0-9a-fA-F]{40}")
MAX_QUESTION = 300
MAX_DESCRIPTION = 80
VALID_TYPES = frozenset({"address", "amount", "yes_no", "text"})


_USER_BLOCK_RE = re.compile(r"<user>(.*?)</user>", re.IGNORECASE | re.DOTALL)


def _name_pattern(name: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.IGNORECASE)


def _masked_prompt_text(masked_prompt: Optional[str]) -> str:
    if not isinstance(masked_prompt, str) or not masked_prompt.strip():
        return ""
    blocks = _USER_BLOCK_RE.findall(masked_prompt)
    return "\n".join(blocks) if blocks else masked_prompt


def raise_name_in_query() -> None:
    """Raise the standard tool.websearch.name_in_query refusal."""
    raise ModuleError(
        "tool.websearch",
        "name_in_query",
        "A contact name cannot be sent to a search engine. Nothing was searched.",
    )


_URL_START_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
# Other URL schemes stay refused; any other "word:" is just text in a question.
_BAD_SCHEMES = frozenset({"data", "javascript", "vbscript", "file", "ftp", "blob", "about", "mailto", "tel", "ws", "wss", "gopher", "view-source"})


def _looks_like_url(text: str) -> bool:
    """Treat input as a URL only when it starts with http:// or https:// ("ETH: current price" is a question)."""
    return text[:8].lower().startswith(("http://", "https://"))


def check_no_names_in_source(
    source: str,
    names: Iterable[str],
    *,
    masked_prompt: Optional[str] = None,
) -> None:
    """Refuse if a search query or URL query string contains a name literally present in the masked prompt."""
    if not isinstance(source, str) or not source.strip():
        return
    prompt_text = _masked_prompt_text(masked_prompt)
    if not prompt_text.strip():
        return
    cleaned_names = [n.strip() for n in names if isinstance(n, str) and n.strip()]
    if not cleaned_names:
        return
    trimmed = source.strip()
    if _looks_like_url(trimmed):
        # The whole URL (host, path, query, fragment), raw and percent-decoded.
        targets = (trimmed, urllib.parse.unquote(trimmed), urllib.parse.unquote_plus(trimmed))
    else:
        targets = (source,)
    for name in cleaned_names:
        pat = _name_pattern(name)
        if pat.search(prompt_text) and any(pat.search(t) for t in targets if t):
            raise_name_in_query()


class WebSearchTool(Tool):
    spec = ToolSpec(
        name="websearch",
        exec_class="read",
        output_trusted=False,
        description="Fetch a URL or search the web and validate an extracted answer of the requested type.",
        args=[
            ArgSpec(name="source", accepted=["url", "string"], description="URL to fetch or search question"),
            ArgSpec(name="type", accepted=["string"], description="Expected answer type: address|amount|yes_no|text"),
            ArgSpec(
                name="description",
                accepted=["string"],
                optional=True,
                description="Optional short description of what to extract (max 80 chars)",
            ),
        ],
    )

    def _check_description(self, raw_desc: Any) -> str:
        if not isinstance(raw_desc, str) or not raw_desc.strip():
            raise self.error("bad_description", "description must be a non-empty string")
        desc = raw_desc.strip()
        if len(desc) > MAX_DESCRIPTION:
            raise self.error("description_too_long", f"description is over {MAX_DESCRIPTION} characters")
        if _ADDR_RE.search(desc):
            raise self.error("wallet_data_in_question", "an address must not appear in a description")
        return desc

    def _classify_source(
        self,
        source: Any,
        *,
        address_book: Optional[dict[str, str]] = None,
        masked_prompt: Optional[str] = None,
    ) -> tuple[str, str]:
        if not isinstance(source, str) or not source.strip():
            raise self.error("bad_question", "source must be a non-empty string")
        trimmed = source.strip()
        parsed = urllib.parse.urlsplit(trimmed)

        if _looks_like_url(trimmed) or _URL_START_RE.match(trimmed) or parsed.scheme.lower() in _BAD_SCHEMES:
            scheme = parsed.scheme.lower()
            if scheme not in ("http", "https"):
                raise self.error("bad_url", f"unsupported URL scheme {parsed.scheme!r}", url=trimmed)
            if any(ch.isspace() or ord(ch) < 0x20 for ch in trimmed):
                raise self.error("bad_url", "URL contains whitespace or control characters", url=trimmed)
            try:
                host = parsed.hostname
                _ = parsed.port
            except ValueError as e:
                raise self.error("bad_url", f"malformed URL: {e}", url=trimmed) from e
            if not host:
                raise self.error("bad_url", "URL must include a host", url=trimmed)
            decoded_query = urllib.parse.unquote(parsed.query)
            if _ADDR_RE.search(parsed.query) or _ADDR_RE.search(decoded_query):
                raise self.error("wallet_data_in_question", "an address must not appear in a URL query string")
            check_no_names_in_source(trimmed, (address_book or {}).keys(), masked_prompt=masked_prompt)
            return "url", trimmed

        if parsed.netloc:
            raise self.error("bad_url", "protocol-relative URLs are not allowed", url=trimmed)

        if len(source) > MAX_QUESTION:
            raise self.error("question_too_long", f"question is over {MAX_QUESTION} characters")
        if _ADDR_RE.search(source):
            raise self.error("wallet_data_in_question", "an address must not be sent to a search engine")
        check_no_names_in_source(source, (address_book or {}).keys(), masked_prompt=masked_prompt)
        return "search", source

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        qtype = args["type"]
        if not isinstance(qtype, str) or qtype not in VALID_TYPES:
            raise self.error("bad_type", f"type must be one of {sorted(VALID_TYPES)}, got {qtype!r}")
        desc: Optional[str] = self._check_description(args["description"]) if "description" in args else None

        masked_prompt = ctx.config.get("_masked_prompt") if isinstance(ctx.config, dict) else None
        kind, target = self._classify_source(
            args["source"],
            address_book=ctx.address_book,
            masked_prompt=masked_prompt if isinstance(masked_prompt, str) else None,
        )
        if kind == "url":
            fetch = self.require(ctx.fetch_url, "fetch_url callback")
            raw = fetch(target)
            question = desc if desc is not None else ""
        else:
            search = self.require(ctx.search, "search callback")
            raw = search(target)
            question = desc if desc is not None else target

        if not isinstance(raw, str):
            raise self.error("bad_backend_result", "web backend must return text")

        vocab_words = [t.symbol for t in ctx.tokens.all()] if ctx.tokens is not None else ()
        protections_off = ctx.config.get("protections_off") or frozenset()
        screened, warnings = screening.screen_untrusted_text(
            raw,
            source="web",
            block_on_smuggling=True,
            warn_cb=ctx.config.get("_screening_warn"),
            extra_vocab=vocab_words,
            protections_off=protections_off,
        )
        cleaned = clean_untrusted_text(screened)
        text_was_cut = False
        if qtype == "text":
            cleaned, text_was_cut = cut_for_text_answer(cleaned)
        extract = self.require(ctx.extract, "extract callback")
        raw_answer = extract(cleaned, qtype, question)
        # Diagnostics (29 Nov): sizes and the reader's verdict only, never page or document text.
        _verdict = (
            "not_found" if isinstance(raw_answer, str) and raw_answer.strip().lower() == "not_found"
            else f"answer ({len(raw_answer)} chars)" if isinstance(raw_answer, str) else "non-text"
        )
        log.info(
            "websearch %s: source=%s chars after screening=%d sent to reader=%d%s reader=%s",
            qtype, kind, len(screened), len(cleaned),
            " (cut for text answer)" if text_was_cut else "", _verdict,
        )
        if not isinstance(raw_answer, str):
            raise self.error("bad_backend_result", "extract callback must return text")
        if raw_answer.strip().lower() == "not_found":
            raise self.error(
                "not_in_page",
                (
                    "the search results or page did not answer the question"
                    if qtype == "text"
                    else f"requested {qtype} was not found in page"
                ),
                type=qtype,
                reason="not_found",
            )
        quote: str | None = None
        resolved_ens: str | None = None
        try:
            if qtype == "yes_no":
                validated, quote = validate_yes_no_with_quote(raw_answer, cleaned)
            elif qtype == "address":
                ens_reg = ctx.config.get("ens_registry") if isinstance(ctx.config, dict) else None
                validated, resolved_ens = validate_address_with_ens(
                    raw_answer,
                    cleaned,
                    rpc=ctx.rpc,
                    ens_registry=ens_reg if isinstance(ens_reg, str) else None,
                )
            else:
                validated = validate_answer(raw_answer, qtype, cleaned, ctx.tokens)
                if text_was_cut and isinstance(validated, str):
                    validated = validated + TEXT_TRUNCATED_NOTE.replace("page", "page")
        except ModuleError as e:
            if e.code == "no_evidence":
                raise self.error(
                    "no_evidence",
                    e.message,
                    type=qtype,
                    reason="no_evidence",
                ) from e
            if e.code in ("not_in_page", "bad_answer"):
                reason = e.details.get("reason", e.code) if isinstance(e.details, dict) else e.code
                raise self.error(
                    e.code,
                    f"requested {qtype} was not found in page"
                    if reason == "not_found"
                    else f"extracted {qtype} answer failed validation ({e.code})",
                    type=qtype,
                    reason=reason,
                ) from e
            raise

        source_name = (
            (urllib.parse.urlsplit(target).hostname or target)
            if kind == "url"
            else "web search"
        )
        meta: dict[str, Any] = {
            "source": args["source"],
            "source_name": source_name,
            "type": qtype,
            "kind": kind,
        }
        if quote is not None:
            meta["quote"] = quote
        if resolved_ens is not None:
            meta["ens"] = resolved_ens
        if desc is not None:
            meta["description"] = desc
        if warnings:
            meta["warnings"] = list(warnings)
        origins = {"web", "ens"} if resolved_ens is not None else {"web"}
        return ToolResult(
            tool="websearch",
            value=validated,
            trusted=False,
            origins=origins,
            meta=meta,
        )


TOOLS.register("websearch")(WebSearchTool())
