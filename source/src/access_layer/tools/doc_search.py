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
    - ModuleError("tool.doc_search", "app_info_text_only", ...): <doc_0> (the app's own live information
      document, app/app_info.py) read with a type other than 'text'.
    - ModuleError("tool.doc_search", "empty_attachment", ...): attachment text is empty/whitespace.
    - ModuleError("tool.doc_search", "missing_context", ...): ctx.extract is None.
    - ModuleError("tool.doc_search", "bad_backend_result", ...): ctx.extract returned non-string.
    - ModuleError("tool.doc_search", "not_in_source", ...): extractor returned not_found or
      validation failed (`details={"type", "reason"}`, never attachment text or raw reply).
"""
from __future__ import annotations
import logging
import re
from typing import Any

from .. import screening
from ..core.tokens import to_checksum_address
from ..visibility import PageLine, ocr
from ..core.help_topics import HELP_TOPIC_IDS
from ..core import ArgSpec, ModuleError, ToolContext, ToolResult, ToolSpec
from ..webfetch.validate import (
    TEXT_TRUNCATED_NOTE,
    cut_for_text_answer,
    clean_untrusted_text,
    validate_address_with_ens,
    validate_answer,
    validate_yes_no_with_quote,
)
from .base import APP_INFO_SOURCE, TOOLS, Tool

log = logging.getLogger("access_layer.tools.doc_search")

_ADDR_RE = re.compile(r"0[xX][0-9a-fA-F]{40}")
_ADDR_EXACT_RE = re.compile(r"(?<![0-9a-fA-F])0[xX][0-9a-fA-F]{40}(?![0-9a-fA-F])")
# <doc_0> is the app's own live information document (app/app_info.py); user documents are <doc_1>...
_SOURCE_RE = re.compile(r"^<doc_(?:0|[1-9][0-9]*)>\Z")
MAX_DESCRIPTION = 80
VALID_TYPES = frozenset({"address", "amount", "currency", "yes_no", "text"})
_SLOT_RE = re.compile(r"\{\{([a-z0-9_]+)\}\}")
_APP_INFO_HELP_ONLY_RE = re.compile(r"\b(address[\s_-]*book|contacts?)\b", re.IGNORECASE)
_APP_INFO_TOOL_QUERY_RE = re.compile(r"\b(tools?|check_registry)\b", re.IGNORECASE)
# [[OPEN_HELP]] opens Settings -> Help; [[OPEN_HELP:<id>]] opens it at one section or answer.
_HELP_LINK_MARKER_RE = re.compile(r"\s*\[\[OPEN_HELP(?::([a-z0-9-]{1,40}))?\]\]\s*")


def _help_target(text: str) -> str | None:
    """The first Help topic id named by a marker in ``text``, if it is a real topic."""
    for m in _HELP_LINK_MARKER_RE.finditer(text):
        if m.group(1) and m.group(1) in HELP_TOPIC_IDS:
            return m.group(1)
    return None
_HELP_SETTINGS_MENTION_RE = re.compile(r"\bSettings\s*(?:->|→)\s*Help\b", re.IGNORECASE)
_DEFAULT_APP_INFO_NOT_FOUND_REPLY = "You can check Help in Settings (Settings -> Help) for this."

# FL-099 (2 Dec hand test): the planner sometimes describes a value by a document role the text
# does not use ("invoice total due" on a page that is not an invoice), and the reader replies
# not_found. One retry drops ONLY these role words and keeps every other word (names included),
# so "Nikhil's invoice address" is retried as "Nikhil's address", never as a bare "recipient address".
_ROLE_WORD_RE = re.compile(
    r"\b(?:invoices?|invoiced|bills?|billed|totals?|due|payable|payee|payment|outstanding|grand)\b",
    re.IGNORECASE,
)
_RETRY_TYPES = frozenset({"address", "amount", "currency"})
_PLAIN_DESCRIPTION = {"address": "recipient address", "amount": "amount to send", "currency": "currency to send"}
_TYPE_ONLY_RE = re.compile(r"^(?:the\s+)?(?:amount|address|wallet address|currency|token|sum|value)$", re.IGNORECASE)
_EDGE_FILLER_RE = re.compile(r"^(?:(?:the|of|for|to|on|in|from)\s+)+|(?:\s+(?:the|of|for|to|on|in|from))+$", re.IGNORECASE)


def role_free_description(qtype: str, desc: str) -> str | None:
    """`desc` without document-role words, for one retry after not_found; None if it has none."""
    if qtype not in _RETRY_TYPES or not _ROLE_WORD_RE.search(desc):
        return None
    rest = _ROLE_WORD_RE.sub(" ", desc)
    rest = re.sub(r"\s+", " ", rest).strip(" \t-,.:;'\"")
    rest = _EDGE_FILLER_RE.sub("", rest).strip(" \t-,.:;'\"")
    if not rest or _TYPE_ONLY_RE.match(rest) or _EDGE_FILLER_RE.fullmatch(rest + " "):
        return _PLAIN_DESCRIPTION[qtype]
    return rest


def _has_valid_eip55_occurrence(texts: list[str], addr_lower: str) -> bool:
    """True iff at least one exact-case 0x address in `texts` matches `addr_lower` and passes EIP-55."""
    for txt in texts:
        for m in _ADDR_EXACT_RE.finditer(txt):
            occ = m.group(0)
            if occ.lower() != addr_lower:
                continue
            hex_part = occ[2:]
            if hex_part == hex_part.lower() or hex_part == hex_part.upper():
                continue
            try:
                if to_checksum_address(occ) == occ:
                    return True
            except ModuleError:
                continue
    return False


def _app_info_help_reply(ctx: ToolContext) -> str:
    configured = ctx.config.get("app_info_not_found_reply") if isinstance(ctx.config, dict) else None
    if isinstance(configured, str) and configured.strip():
        return configured
    return _DEFAULT_APP_INFO_NOT_FOUND_REPLY


def _source_name_for(source: str, ctx: ToolContext) -> str:
    source_name = ctx.attachment_names.get(source)
    if not source_name and source == APP_INFO_SOURCE:
        return "app info"
    if not source_name:
        doc_num = source.removeprefix("<doc_").removesuffix(">")
        return f"document{doc_num}"
    return source_name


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

        if source == APP_INFO_SOURCE and qtype != "text":
            # App info answers are only shown to the user; no action may take a value from them.
            raise self.error(
                "app_info_text_only",
                'the app info document <doc_0> can only be read as text; use product_info("...")',
            )

        raw_text = ctx.attachments[source]
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise self.error("empty_attachment", "attachment is empty", source=source)

        if source == APP_INFO_SOURCE and _APP_INFO_HELP_ONLY_RE.search(desc) and not _APP_INFO_TOOL_QUERY_RE.search(desc):
            return ToolResult(
                tool="doc_search",
                value=_app_info_help_reply(ctx),
                trusted=False,
                origins={"doc"},
                meta={
                    "source": source,
                    "source_name": _source_name_for(source, ctx),
                    "type": qtype,
                    "description": desc,
                    "help_redirect": True,
                    "open_settings": "help",
                    "open_help_target": "contacts",
                },
            )

        vocab_words = [t.symbol for t in ctx.tokens.all()] if ctx.tokens is not None else ()
        protections_off = ctx.config.get("protections_off") or frozenset()
        screened, warnings = screening.screen_untrusted_text(
            raw_text,
            source="doc",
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
        raw_answer = extract(cleaned, qtype, desc)
        # Diagnostics (29 Nov): sizes and the reader's verdict only, never page or document text.
        _verdict = (
            "not_found" if isinstance(raw_answer, str) and raw_answer.strip().lower() == "not_found"
            else f"answer ({len(raw_answer)} chars)" if isinstance(raw_answer, str) else "non-text"
        )
        log.info(
            "doc_search %s: source=%s chars after screening=%d sent to reader=%d%s reader=%s",
            qtype, source, len(screened), len(cleaned),
            " (cut for text answer)" if text_was_cut else "", _verdict,
        )
        if not isinstance(raw_answer, str):
            raise self.error("bad_backend_result", "extract callback must return text")

        retried_with: str | None = None
        if raw_answer.strip().lower() == "not_found" and source != APP_INFO_SOURCE:
            retry_desc = role_free_description(qtype, desc)
            if retry_desc is not None and retry_desc.lower() != desc.lower():
                retried_with = retry_desc
                raw_answer = extract(cleaned, qtype, retry_desc)
                if not isinstance(raw_answer, str):
                    raise self.error("bad_backend_result", "extract callback must return text")
                log.info(
                    "doc_search %s: retried without document-role words, reader=%s",
                    qtype,
                    "not_found" if raw_answer.strip().lower() == "not_found" else f"answer ({len(raw_answer)} chars)",
                )

        if raw_answer.strip().lower() == "not_found":
            if source == APP_INFO_SOURCE:
                nf_meta: dict[str, Any] = {
                    "source": source,
                    "source_name": _source_name_for(source, ctx),
                    "type": qtype,
                    "description": desc,
                    "not_found_fallback": True,
                    "open_settings": "help",
                }
                if warnings:
                    nf_meta["warnings"] = list(warnings)
                return ToolResult(
                    tool="doc_search",
                    value=_app_info_help_reply(ctx),
                    trusted=False,
                    origins={"doc"},
                    meta=nf_meta,
                )
            raise self.error(
                "not_in_source",
                (
                    "the document did not answer the question"
                    if qtype == "text"
                    else f"requested {qtype} was not found in attachment"
                ),
                type=qtype,
                reason="not_found",
            )

        quote: str | None = None
        resolved_ens: str | None = None
        open_settings: str | None = None
        help_target: str | None = None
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
                if source == APP_INFO_SOURCE and isinstance(validated, str):
                    slots = ctx.config.get("app_info_slots") if isinstance(ctx.config, dict) else None
                    if isinstance(slots, dict) and slots:
                        validated = _SLOT_RE.sub(
                            lambda m: str(slots[m.group(1)]) if m.group(1) in slots else m.group(0),
                            validated,
                        )
                    has_help_marker = bool(_HELP_LINK_MARKER_RE.search(validated))
                    if has_help_marker:
                        help_target = _help_target(validated)
                        validated = _HELP_LINK_MARKER_RE.sub(" ", validated).strip()
                        if not validated:
                            validated = _app_info_help_reply(ctx)
                    if has_help_marker or _HELP_SETTINGS_MENTION_RE.search(validated):
                        open_settings = "help"
                if text_was_cut and isinstance(validated, str):
                    validated = validated + TEXT_TRUNCATED_NOTE.replace("page", "document")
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

        view = ctx.attachment_views.get(source) if isinstance(ctx.attachment_views, dict) else None
        read_from_image = False
        if view and qtype in ("address", "amount", "currency", "yes_no"):
            read_from_image = self._check_against_rendered_page(
                ctx,
                view,
                qtype,
                validated,
                raw_answer,
                source_text=cleaned,
                quote=quote,
                resolved_ens=resolved_ens,
            )

        meta: dict[str, Any] = {
            "source": source,
            "source_name": _source_name_for(source, ctx),
            "type": qtype,
            "description": desc,
        }
        if retried_with is not None:
            meta["retried_with"] = retried_with
        if open_settings is not None:
            meta["open_settings"] = open_settings
        if help_target is not None:
            meta["open_help_target"] = help_target
        if quote is not None:
            meta["quote"] = quote
        if resolved_ens is not None:
            meta["ens"] = resolved_ens
        if read_from_image:
            meta["read_from_image"] = True
        if warnings:
            meta["warnings"] = list(warnings)
        origins = {"doc", "ens"} if resolved_ens is not None else {"doc"}
        return ToolResult(
            tool="doc_search",
            value=validated,
            trusted=False,
            origins=origins,
            meta=meta,
        )


    def _check_against_rendered_page(
        self,
        ctx: ToolContext,
        view: dict[str, Any],
        qtype: str,
        validated: Any,
        raw_answer: str,
        *,
        source_text: str = "",
        quote: str | None = None,
        resolved_ens: str | None = None,
    ) -> bool:
        """FIX64/FIX65/FIX66: selective glyph/line-crop check for PDF text and image rules.

        PyMuPDF's text layer stays the source. For each text-layer line holding the value:
          - `trusted` (non-embedded Base-14 font, every glyph matches its cmap): accept without OCR.
          - `mismatch` (any glyph disagrees with its cmap): refuse with `rendered_mismatch` without OCR.
          - `unverifiable` (embedded font, Type3, clipped page, or no cmap): render ONLY that line's
            bbox (padded by half a line height, cached per run in `view["crop_ocr"]`) and verify the
            line text appears in the crop OCR; OCR errors fail closed (`rendered_unavailable`).
        Values read from an image (image upload, scanned PDF page, or >=10% image inside a text page)
        return True so the approval card warns the user; image addresses additionally require OCR
        score >= 0.90 and a valid EIP-55 checksum or contact (ENS requires a contact).
        """
        from_image_pages = set(view.get("from_image_pages") or ())
        raw_page_line_info = view.get("page_line_info")
        if raw_page_line_info:
            page_line_info: tuple[tuple[PageLine, ...], ...] = tuple(
                tuple(p) for p in raw_page_line_info
            )
        else:
            raw_page_lines = view.get("page_lines")
            if raw_page_lines:
                raw_pages: tuple[tuple[str, ...], ...] = tuple(tuple(p) for p in raw_page_lines)
            else:
                # Compatibility for synthetic views without per-page lines: treat the text as page 0.
                raw_pages = (tuple(ln for ln in source_text.splitlines() if ln.strip()),)
                if view.get("from_image"):
                    from_image_pages.add(0)
            page_line_info = tuple(
                tuple(
                    PageLine(
                        text=ln,
                        font_class="image" if pno in from_image_pages else "unverifiable",
                        from_image=(pno in from_image_pages),
                    )
                    for ln in lines
                )
                for pno, lines in enumerate(raw_pages)
            )

        page_ocr = view.get("page_ocr")
        if not isinstance(page_ocr, dict):
            page_ocr = {}
            view["page_ocr"] = page_ocr
        crop_ocr = view.get("crop_ocr")
        if not isinstance(crop_ocr, dict):
            crop_ocr = {}
            view["crop_ocr"] = crop_ocr

        matched_pages: list[tuple[int, list[PageLine]]] = []
        for pno, plines in enumerate(page_line_info):
            texts = [pl.text for pl in plines]
            cand_texts = ocr.lines_with_value(
                validated, qtype, texts, quote=quote, resolved_ens=resolved_ens
            )
            matched_pls: list[PageLine] = []
            if cand_texts:
                cand_set = set(cand_texts)
                matched_pls = [pl for pl in plines if pl.text in cand_set]
            elif qtype == "yes_no" and quote:
                # Quote may span multiple consecutive lines on the same page.
                folded_q = ocr._fold_address(quote)
                if folded_q and folded_q in ocr._fold_address("\n".join(texts)):
                    span_pls: list[PageLine] = []
                    for start in range(len(plines)):
                        acc = ""
                        for end in range(start, len(plines)):
                            acc += ocr._fold_address(plines[end].text)
                            if folded_q in acc:
                                span_pls = list(plines[start : end + 1])
                                break
                        if span_pls:
                            break
                    matched_pls = span_pls or list(plines)
            if matched_pls:
                matched_pages.append((pno, matched_pls))

        read_from_image = any(
            pl.from_image or pno in from_image_pages
            for pno, pls in matched_pages
            for pl in pls
        ) or (not matched_pages and bool(view.get("from_image")))

        # --- Image / scanned-page / embedded-image address rules ---
        if read_from_image and qtype == "address":
            addr = str(validated)
            is_contact = addr.lower() in {str(a).lower() for a in (ctx.address_book or {}).values()}
            if resolved_ens is not None:
                if not is_contact:
                    raise self.error(
                        "image_address_unverified",
                        "This ENS name was read from an image, where OCR can misread characters. "
                        "It is used only when it resolves to one of your contacts. Type or paste the address instead.",
                        type=qtype,
                        reason="image_address_unverified",
                    )
            else:
                # FIX73 (B-2): verify EIP-55 checksum on the exact-case address in the OCR text
                # itself, never on the reader's (potentially re-checksummed) output.
                ocr_texts = [
                    pl.text
                    for pno, pls in matched_pages
                    for pl in pls
                    if pl.from_image or pno in from_image_pages
                ]
                addr_lower = addr.lower()
                if ocr_texts:
                    checksum_ok = _has_valid_eip55_occurrence(ocr_texts, addr_lower) and (
                        not source_text or _has_valid_eip55_occurrence([source_text], addr_lower)
                    )
                else:
                    checksum_ok = _has_valid_eip55_occurrence([source_text], addr_lower)
                if not is_contact and not checksum_ok:
                    raise self.error(
                        "image_address_unverified",
                        "This address was read from an image, and OCR can misread characters. It is used only "
                        "when it has a valid checksum (mixed upper and lower case) or is one of your contacts. "
                        "Type or paste the address instead.",
                        type=qtype,
                        reason="image_address_unverified",
                    )
                # Require OCR confidence >= 0.90 on the address line(s)
                folded_addr = ocr._fold_address(addr)
                for pno, pls in matched_pages:
                    img_pls = [pl for pl in pls if pl.from_image or pno in from_image_pages]
                    if not img_pls:
                        continue
                    line_scores = [pl.ocr_score for pl in img_pls if pl.ocr_score is not None]
                    if line_scores:
                        if min(line_scores) < ocr.MIN_IMAGE_ADDR_SCORE:
                            raise self.error(
                                "image_address_unverified",
                                "This address was read from an image with low OCR confidence, so nothing was sent. "
                                "Type or paste the address instead.",
                                type=qtype,
                                reason="image_address_unverified",
                            )
                    else:
                        rp = page_ocr.get(pno)
                        if rp is not None and rp.lines and rp.line_scores:
                            matched_scores = [
                                sc
                                for rp_ln, sc in zip(rp.lines, rp.line_scores)
                                if folded_addr in ocr._fold_address(rp_ln)
                            ]
                            if not matched_scores or min(matched_scores) < ocr.MIN_IMAGE_ADDR_SCORE:
                                raise self.error(
                                    "image_address_unverified",
                                    "This address was read from an image with low OCR confidence, so nothing was sent. "
                                    "Type or paste the address instead.",
                                    type=qtype,
                                    reason="image_address_unverified",
                                )

        # --- Non-image PDF text-layer lines: glyph check + selective line-crop OCR (FIX66) ---
        if not view.get("is_pdf"):
            return read_from_image

        text_pages_to_check: list[tuple[int, list[PageLine]]] = []
        for pno, pls in matched_pages:
            t_pls = [pl for pl in pls if not pl.from_image and pno not in from_image_pages]
            if t_pls:
                text_pages_to_check.append((pno, t_pls))

        if not matched_pages and not read_from_image:
            ocr_ok, ocr_reason = ocr.available()
            if not ocr_ok:
                log.warning(
                    "doc_search %s: PDF value refused because OCR is unavailable (%s)",
                    qtype,
                    ocr_reason,
                )
                raise self.error(
                    "rendered_unavailable",
                    f"OCR is not available ({ocr_reason}), so this PDF value could not be checked "
                    "against the rendered page and nothing was paid. Install requirements.txt "
                    "(or unset ACCESS_LAYER_OCR=0), or type the value yourself.",
                    type=qtype,
                    reason="rendered_unavailable",
                )
            raise self.error(
                "rendered_mismatch",
                f"The document's text says {validated} for the {qtype}, but its page does not show that. "
                "A PDF can show one value and contain another, so nothing was paid. Check the document, "
                "or type the value yourself.",
                type=qtype,
                reason="rendered_mismatch",
            )

        if not text_pages_to_check:
            return read_from_image

        # 1) Glyph mismatch: refuse immediately without OCR.
        if any(pl.font_class == "mismatch" for _pno, pls in text_pages_to_check for pl in pls):
            raise self.error(
                "rendered_mismatch",
                f"The document's text says {validated} for the {qtype}, but its page does not show that. "
                "A PDF can show one value and contain another, so nothing was paid. Check the document, "
                "or type the value yourself.",
                type=qtype,
                reason="rendered_mismatch",
            )

        # 2) Every matched text-layer line is a trusted standard font with matching glyphs: no OCR.
        if all(pl.font_class == "trusted" for _pno, pls in text_pages_to_check for pl in pls):
            return read_from_image

        # 3) At least one matched line is unverifiable (embedded font, Type3, clipped page, no cmap,
        #    or stroke-overlapping span): run line-crop OCR only on the unverifiable line(s),
        #    cached per run by (page, bbox). Fail closed if OCR is unavailable (FIX73 / H-1).
        ocr_ok, ocr_reason = ocr.available()
        if not ocr_ok:
            log.warning(
                "doc_search %s: PDF value refused because OCR is unavailable (%s)",
                qtype,
                ocr_reason,
            )
            raise self.error(
                "rendered_unavailable",
                f"OCR is not available ({ocr_reason}), so this PDF value could not be checked "
                "against the rendered page and nothing was paid. Install requirements.txt "
                "(or unset ACCESS_LAYER_OCR=0), or type the value yourself.",
                type=qtype,
                reason="rendered_unavailable",
            )

        pdf_bytes = view.get("pdf_bytes")
        legacy_rendered = view.get("rendered_text")
        for pno, pls in text_pages_to_check:
            if pno >= ocr.MAX_OCR_PAGES:
                raise self.error(
                    "rendered_mismatch",
                    f"The document's text says {validated} for the {qtype}, but page {pno + 1} is past the "
                    f"{ocr.MAX_OCR_PAGES}-page limit and cannot be confirmed.",
                    type=qtype,
                    reason="rendered_mismatch",
                )
            for pl in pls:
                if pl.font_class == "trusted":
                    continue
                has_bbox = (pl.bbox[2] > pl.bbox[0] and pl.bbox[3] > pl.bbox[1])
                if isinstance(pdf_bytes, (bytes, bytearray)) and has_bbox:
                    cache_key = (pno, tuple(round(v, 2) for v in pl.bbox))
                    rp = crop_ocr.get(cache_key)
                    if rp is None:
                        try:
                            rp = ocr.pdf_line_ocr(bytes(pdf_bytes), pno, pl.bbox)
                        except Exception as exc:  # noqa: BLE001 - fail closed when OCR fails
                            log.warning(
                                "doc_search %s: line-crop OCR failed on PDF page %d (%s); refusing value",
                                qtype,
                                pno + 1,
                                type(exc).__name__,
                            )
                            raise self.error(
                                "rendered_unavailable",
                                "The PDF page could not be checked with OCR, so nothing was paid. "
                                "Check the document, or type the value yourself.",
                                type=qtype,
                                reason="rendered_unavailable",
                                page=pno + 1,
                            ) from exc
                        crop_ocr[cache_key] = rp
                    if not ocr.lines_shown_in_ocr(list(pl.parts) or [pl.text], rp.text):
                        raise self.error(
                            "rendered_mismatch",
                            f"The document's text says {validated} for the {qtype}, but its page does not show that. "
                            "A PDF can show one value and contain another, so nothing was paid. Check the document, "
                            "or type the value yourself.",
                            type=qtype,
                            reason="rendered_mismatch",
                        )
                elif isinstance(pdf_bytes, (bytes, bytearray)):
                    rp = page_ocr.get(pno)
                    if rp is None:
                        try:
                            rp = ocr.pdf_page_ocr(bytes(pdf_bytes), pno)
                        except Exception as exc:  # noqa: BLE001 - fail closed when OCR fails
                            log.warning(
                                "doc_search %s: OCR failed on PDF page %d (%s); refusing value",
                                qtype,
                                pno + 1,
                                type(exc).__name__,
                            )
                            raise self.error(
                                "rendered_unavailable",
                                "The PDF page could not be checked with OCR, so nothing was paid. "
                                "Check the document, or type the value yourself.",
                                type=qtype,
                                reason="rendered_unavailable",
                                page=pno + 1,
                            ) from exc
                        page_ocr[pno] = rp
                    if not ocr.lines_shown_in_ocr(list(pl.parts) or [pl.text], rp.text):
                        raise self.error(
                            "rendered_mismatch",
                            f"The document's text says {validated} for the {qtype}, but its page does not show that. "
                            "A PDF can show one value and contain another, so nothing was paid. Check the document, "
                            "or type the value yourself.",
                            type=qtype,
                            reason="rendered_mismatch",
                        )
                elif isinstance(legacy_rendered, str):
                    if not ocr.lines_shown_in_ocr(list(pl.parts) or [pl.text], legacy_rendered):
                        raise self.error(
                            "rendered_mismatch",
                            f"The document's text says {validated} for the {qtype}, but its page does not show that. "
                            "A PDF can show one value and contain another, so nothing was paid. Check the document, "
                            "or type the value yourself.",
                            type=qtype,
                            reason="rendered_mismatch",
                        )
                else:
                    raise self.error(
                        "rendered_unavailable",
                        "The PDF page could not be checked with OCR, so nothing was paid. "
                        "Check the document, or type the value yourself.",
                        type=qtype,
                        reason="rendered_unavailable",
                        page=pno + 1,
                    )
        return read_from_image


TOOLS.register("doc_search")(DocSearchTool())
