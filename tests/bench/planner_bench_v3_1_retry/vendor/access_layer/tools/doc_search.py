"""doc_search(source, type, description): extract and validate answers from attached text.

Purpose:
    Read one document attachment from `ToolContext.attachments` (`<doc_i>`), strip
    delimiter tags to a fixed point, invoke `ToolContext.extract`, and deterministically
    validate the reply via `webfetch.validate_answer` without making any network calls.

Inputs / Outputs:
    - args: {"source": str (<doc_i>),
             "type": "address"|"amount"|"currency"|"yes_no"|"text",
             "description": str (1..80 chars after stripping)}
    - ToolResult(tool="doc_search", value=<validated>, trusted=False,
                 origins={"doc"},
                 meta={"source", "type", "description"})

Failure codes:
    - ModuleError("tool.doc_search", "bad_arguments", ...): missing or extra argument keys.
    - ModuleError("tool.doc_search", "bad_type", ...): type not in VALID_TYPES.
    - ModuleError("tool.doc_search", "bad_description", ...): description not a non-empty string.
    - ModuleError("tool.doc_search", "description_too_long", ...): description over 80 chars.
    - ModuleError("tool.doc_search", "wallet_data_in_question", ...): 0x+40-hex address in description.
    - ModuleError("tool.doc_search", "unknown_attachment", ...): source not in ctx.attachments.
    - ModuleError("tool.doc_search", "empty_attachment", ...): attachment text is empty/whitespace.
    - ModuleError("tool.doc_search", "missing_context", ...): ctx.extract is None.
    - ModuleError("tool.doc_search", "bad_backend_result", ...): ctx.extract returned non-string.
    - ModuleError("tool.doc_search", "not_in_source", ...): extractor returned not_found or
      validation failed (`details={"type", "reason"}`, never attachment text or raw reply).
"""
from __future__ import annotations
import re
from typing import Any

from .. import screening
from ..core import ArgSpec, ModuleError, ToolContext, ToolResult, ToolSpec
from ..webfetch.validate import (
    clean_untrusted_text,
    validate_answer,
    validate_yes_no_with_quote,
)
from .base import TOOLS, Tool

_ADDR_RE = re.compile(r"0[xX][0-9a-fA-F]{40}")
_SOURCE_RE = re.compile(r"^<doc_[1-9][0-9]*>\Z")
MAX_DESCRIPTION = 80
VALID_TYPES = frozenset({"address", "amount", "currency", "yes_no", "text"})


class DocSearchTool(Tool):
    spec = ToolSpec(
        name="doc_search",
        exec_class="read",
        output_trusted=False,
        description="Extract and validate an answer from an attached document.",
        args=[
            ArgSpec(name="source", accepted=["doc"], description="Document attachment id (<doc_i>)"),
            ArgSpec(
                name="type",
                accepted=["string"],
                description="Expected answer type: address|amount|currency|yes_no|text",
            ),
            ArgSpec(
                name="description",
                accepted=["string"],
                description="Short description of what to extract (max 80 chars)",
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

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)

        qtype = args["type"]
        if not isinstance(qtype, str) or qtype not in VALID_TYPES:
            raise self.error("bad_type", f"type must be one of {sorted(VALID_TYPES)}, got {qtype!r}")

        desc = self._check_description(args["description"])

        source = args["source"]
        if not isinstance(source, str) or not _SOURCE_RE.match(source) or source not in ctx.attachments:
            raise self.error("unknown_attachment", "requested attachment is not available")

        raw_text = ctx.attachments[source]
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise self.error("empty_attachment", "attachment is empty", source=source)

        vocab_words = [t.symbol for t in ctx.tokens.all()] if ctx.tokens is not None else ()
        screened, warnings = screening.screen_untrusted_text(
            raw_text,
            source="doc",
            classifier=ctx.config.get("_injection_classifier"),
            block_on_smuggling=True,
            warn_cb=ctx.config.get("_screening_warn"),
            extra_vocab=vocab_words,
        )
        cleaned = clean_untrusted_text(screened)
        extract = self.require(ctx.extract, "extract callback")
        raw_answer = extract(cleaned, qtype, desc)
        if not isinstance(raw_answer, str):
            raise self.error("bad_backend_result", "extract callback must return text")

        if raw_answer.strip().lower() == "not_found":
            raise self.error(
                "not_in_source",
                f"requested {qtype} was not found in attachment",
                type=qtype,
                reason="not_found",
            )

        quote: str | None = None
        try:
            if qtype == "yes_no":
                validated, quote = validate_yes_no_with_quote(raw_answer, cleaned)
            else:
                validated = validate_answer(raw_answer, qtype, cleaned, ctx.tokens)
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
                    "not_in_source",
                    f"requested {qtype} was not found in attachment"
                    if reason == "not_found"
                    else f"extracted {qtype} answer failed validation ({e.code})",
                    type=qtype,
                    reason=reason,
                ) from e
            raise

        source_name = ctx.attachment_names.get(source)
        if not source_name:
            doc_num = source.removeprefix("<doc_").removesuffix(">")
            source_name = f"document{doc_num}"
        meta: dict[str, Any] = {
            "source": source,
            "source_name": source_name,
            "type": qtype,
            "description": desc,
        }
        if quote is not None:
            meta["quote"] = quote
        if warnings:
            meta["warnings"] = list(warnings)
        return ToolResult(
            tool="doc_search",
            value=validated,
            trusted=False,
            origins={"doc"},
            meta=meta,
        )


TOOLS.register("doc_search")(DocSearchTool())
