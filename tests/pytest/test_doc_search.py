"""Unit tests for WP6A: doc_search tool and currency / amount validation."""
from __future__ import annotations
from decimal import Decimal

import pytest

from access_layer.core import ModuleError, Token, TokenList, ToolContext
from access_layer.tools import TOOLS

ADDR = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
ADDR_ALT = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB49"


def _ctx(**kw) -> ToolContext:
    return ToolContext(**kw)


def test_doc_search_spec():
    t = TOOLS.get("doc_search")
    assert t.spec.exec_class == "read"
    assert t.spec.output_trusted is False
    assert [(a.name, a.accepted, a.optional) for a in t.spec.args] == [
        ("source", ["doc"], False),
        ("type", ["string"], False),
        ("description", ["string"], False),
    ]


def test_doc_search_five_types_passing():
    t = TOOLS.get("doc_search")
    doc_text = f"Pay 12.50 usdc (items: 10, 20.5, 10) to {ADDR}. Confirmed."

    replies = {
        "address": ADDR,
        "amount": "12.50",
        "currency": "usdc",
        "yes_no": "answer: yes\nquote: Pay 12.50 usdc",
        "text": "Pay 12.50 usdc",
    }

    for qtype, reply in replies.items():
        ctx = _ctx(
            attachments={"<doc_1>": doc_text},
            extract=lambda txt, qt, desc, r=reply: r,
        )
        res = t.run({"source": "<doc_1>", "type": qtype, "description": "extract field"}, ctx)
        assert res.tool == "doc_search"
        assert res.trusted is False
        assert res.origins == {"doc"}
        assert res.meta["source_name"] == "document1"

        if qtype == "address":
            assert res.value == ADDR
        elif qtype == "amount":
            assert res.value == Decimal("12.50")
        elif qtype == "currency":
            assert res.value == "USDC"
        elif qtype == "yes_no":
            assert res.value == "yes"
            assert res.meta["quote"] == "Pay 12.50 usdc"
        elif qtype == "text":
            assert res.value == "Pay 12.50 usdc"


def test_doc_search_origins_doc_and_rejects_paste_id():
    t = TOOLS.get("doc_search")
    ctx = _ctx(
        attachments={"<doc_1>": "Token USDC", "<paste_1>": "Token ETH"},
        extract=lambda txt, qt, desc: "USDC" if "USDC" in txt else "ETH",
    )
    r_doc = t.run({"source": "<doc_1>", "type": "currency", "description": "token"}, ctx)
    assert r_doc.origins == {"doc"}
    with pytest.raises(ModuleError) as exc:
        t.run({"source": "<paste_1>", "type": "currency", "description": "token"}, ctx)
    assert exc.value.module == "tool.doc_search" and exc.value.code == "unknown_attachment"


def test_doc_search_not_found_and_not_in_attachment():
    t = TOOLS.get("doc_search")
    secret_doc = "CONFIDENTIAL_DOC_BODY 100 USDC"
    bad_reply = "INJECTED_REPLY_999"

    ctx_nf = _ctx(attachments={"<doc_1>": secret_doc}, extract=lambda txt, qt, desc: "  NoT_FoUnD \n")
    with pytest.raises(ModuleError) as e_nf:
        t.run({"source": "<doc_1>", "type": "amount", "description": "amount"}, ctx_nf)
    assert e_nf.value.module == "tool.doc_search"
    assert e_nf.value.code == "not_in_source"
    assert e_nf.value.details == {"type": "amount", "reason": "not_found"}
    assert secret_doc not in str(e_nf.value)

    ctx_missing = _ctx(attachments={"<doc_1>": secret_doc}, extract=lambda txt, qt, desc: bad_reply)
    with pytest.raises(ModuleError) as e_miss:
        t.run({"source": "<doc_1>", "type": "amount", "description": "amount"}, ctx_missing)
    assert e_miss.value.module == "tool.doc_search"
    assert e_miss.value.code == "not_in_source"
    assert e_miss.value.details == {"type": "amount", "reason": "not_in_page"}
    assert secret_doc not in e_miss.value.message
    assert bad_reply not in e_miss.value.message
    assert secret_doc not in str(e_miss.value.details)
    assert bad_reply not in str(e_miss.value.details)


def test_doc_search_address_differs_in_one_character():
    t = TOOLS.get("doc_search")
    ctx = _ctx(
        attachments={"<doc_1>": f"Send funds to {ADDR} only."},
        extract=lambda txt, qt, desc: ADDR_ALT,
    )
    with pytest.raises(ModuleError) as e:
        t.run({"source": "<doc_1>", "type": "address", "description": "recipient"}, ctx)
    assert e.value.module == "tool.doc_search"
    assert e.value.code == "not_in_source"
    assert e.value.details == {"type": "address", "reason": "not_in_page"}
    assert ADDR_ALT not in str(e.value.details) and ADDR not in str(e.value.details)


def test_doc_search_currency_checks():
    t = TOOLS.get("doc_search")

    # Currency not in the token list -> not_in_source (reason=bad_answer)
    ctx_unknown = _ctx(
        attachments={"<doc_1>": "Send 100 DOGE today"},
        extract=lambda txt, qt, desc: "DOGE",
    )
    with pytest.raises(ModuleError) as e1:
        t.run({"source": "<doc_1>", "type": "currency", "description": "token"}, ctx_unknown)
    assert e1.value.module == "tool.doc_search" and e1.value.code == "not_in_source"
    assert e1.value.details == {"type": "currency", "reason": "bad_answer"}

    # Currency only inside a longer word -> not_in_source (reason=not_in_page)
    ctx_substr = _ctx(
        attachments={"<doc_1>": "Send USDCx or xUSDC today"},
        extract=lambda txt, qt, desc: "USDC",
    )
    with pytest.raises(ModuleError) as e2:
        t.run({"source": "<doc_1>", "type": "currency", "description": "token"}, ctx_substr)
    assert e2.value.module == "tool.doc_search" and e2.value.code == "not_in_source"
    assert e2.value.details == {"type": "currency", "reason": "not_in_page"}

    # Custom token list preserves canonical spelling
    custom = TokenList([Token(symbol="stETH", chain_id=1, address="0x" + "11" * 20, decimals=18)])
    ctx_custom = _ctx(
        attachments={"<doc_1>": "Stake STETH now"},
        tokens=custom,
        extract=lambda txt, qt, desc: "steth",
    )
    res = t.run({"source": "<doc_1>", "type": "currency", "description": "token"}, ctx_custom)
    assert res.value == "stETH"


def test_doc_search_amount_sum_rejected():
    t = TOOLS.get("doc_search")
    ctx = _ctx(
        attachments={"<doc_1>": "Line 1: 0.1 USDC\nLine 2: 0.2 USDC"},
        extract=lambda txt, qt, desc: "0.1\n0.2",
    )
    with pytest.raises(ModuleError) as exc:
        t.run({"source": "<doc_1>", "type": "amount_sum", "description": "sum items"}, ctx)
    assert exc.value.module == "tool.doc_search" and exc.value.code == "bad_type"


def test_doc_search_attachment_and_description_errors():
    t = TOOLS.get("doc_search")
    ctx = _ctx(
        attachments={"<doc_1>": "hello 10", "<doc_2>": "   \n\t "},
        extract=lambda txt, qt, desc: "10",
    )

    with pytest.raises(ModuleError) as e_unk:
        t.run({"source": "<doc_99>", "type": "amount", "description": "amt"}, ctx)
    assert e_unk.value.module == "tool.doc_search" and e_unk.value.code == "unknown_attachment"

    with pytest.raises(ModuleError) as e_empty:
        t.run({"source": "<doc_2>", "type": "amount", "description": "amt"}, ctx)
    assert e_empty.value.module == "tool.doc_search" and e_empty.value.code == "empty_attachment"

    for bad_desc in ("", "   ", 123, None):
        with pytest.raises(ModuleError) as e_bd:
            t.run({"source": "<doc_1>", "type": "amount", "description": bad_desc}, ctx)
        assert e_bd.value.module == "tool.doc_search" and e_bd.value.code == "bad_description"

    with pytest.raises(ModuleError) as e_long:
        t.run({"source": "<doc_1>", "type": "amount", "description": "x" * 81}, ctx)
    assert e_long.value.module == "tool.doc_search" and e_long.value.code == "description_too_long"

    # 80 chars after stripping passes
    res_80 = t.run({"source": "<doc_1>", "type": "amount", "description": "  " + "x" * 80 + "  "}, ctx)
    assert res_80.value == Decimal("10")
    assert res_80.meta["description"] == "x" * 80

    with pytest.raises(ModuleError) as e_addr:
        t.run({"source": "<doc_1>", "type": "amount", "description": f"from {ADDR}"}, ctx)
    assert e_addr.value.module == "tool.doc_search" and e_addr.value.code == "wallet_data_in_question"


def test_doc_search_strips_tags_and_isolates_other_attachments_and_no_network():
    t = TOOLS.get("doc_search")
    received: list[tuple[str, str, str]] = []

    def fake_extract(text: str, qtype: str, question: str) -> str:
        received.append((text, qtype, question))
        return "42"

    def fail_network(*_args, **_kwargs):
        raise AssertionError("doc_search must never make network calls")

    ctx = _ctx(
        attachments={
            "<doc_1>": "Pay <user>42</user> <us<user>er>USDC</us</user>er>",
            "<doc_2>": "SECRET_OTHER_ATTACHMENT_9999",
        },
        extract=fake_extract,
        fetch_url=fail_network,
        search=fail_network,
    )
    res = t.run({"source": "<doc_1>", "type": "amount", "description": "invoice amount"}, ctx)
    assert res.value == Decimal("42")
    assert len(received) == 1
    assert received[0] == ("Pay 42 USDC", "amount", "invoice amount")
    assert "<user>" not in received[0][0]
    assert "SECRET_OTHER_ATTACHMENT_9999" not in received[0][0]


def test_doc_search_bad_type_missing_context_and_bad_backend():
    t = TOOLS.get("doc_search")
    with pytest.raises(ModuleError) as e_type:
        t.run(
            {"source": "<doc_1>", "type": "number", "description": "x"},
            _ctx(attachments={"<doc_1>": "10"}, extract=lambda a, b, c: "10"),
        )
    assert e_type.value.module == "tool.doc_search" and e_type.value.code == "bad_type"

    with pytest.raises(ModuleError) as e_ctx:
        t.run({"source": "<doc_1>", "type": "amount", "description": "x"}, _ctx(attachments={"<doc_1>": "10"}))
    assert e_ctx.value.module == "tool.doc_search" and e_ctx.value.code == "missing_context"

    with pytest.raises(ModuleError) as e_res:
        t.run(
            {"source": "<doc_1>", "type": "amount", "description": "x"},
            _ctx(attachments={"<doc_1>": "10"}, extract=lambda a, b, c: 10),
        )
    assert e_res.value.module == "tool.doc_search" and e_res.value.code == "bad_backend_result"


def test_fix2_doc_search_attachment_id_regex_and_grouped_amounts():
    t = TOOLS.get("doc_search")

    # Fix 5: invalid attachment ids rejected even if present in ctx.attachments
    for bad_src in ("<doc_01>", "<paste_1>", "<paste_0>", "<other_1>", "doc_1", "<doc_1>\n"):
        with pytest.raises(ModuleError) as e_src:
            t.run(
                {"source": bad_src, "type": "amount", "description": "amt"},
                _ctx(attachments={bad_src: "Pay 10 USDC"}, extract=lambda a, b, c: "10"),
            )
        assert e_src.value.module == "tool.doc_search" and e_src.value.code == "unknown_attachment"

    # <doc_0> is the app's own info document: valid, but only for 'text' answers.
    with pytest.raises(ModuleError) as e_app:
        t.run(
            {"source": "<doc_0>", "type": "amount", "description": "amt"},
            _ctx(attachments={"<doc_0>": "Pay 10 USDC"}, extract=lambda a, b, c: "10"),
        )
    assert e_app.value.code == "app_info_text_only"

    # Unicode-minus and comma-grouped partial amounts fail not_in_source
    for bad_doc, cand in (("Balance \u221250 USDC", "50"), ("Total 1,500 USDC", "500")):
        with pytest.raises(ModuleError) as e_amt:
            t.run(
                {"source": "<doc_1>", "type": "amount", "description": "amt"},
                _ctx(attachments={"<doc_1>": bad_doc}, extract=lambda a, b, c, r=cand: r),
            )
        assert e_amt.value.module == "tool.doc_search" and e_amt.value.code == "not_in_source"

    # Space- and apostrophe-separated numbers are valid standalone candidates
    for sep in (" ", "'"):
        res_sep = t.run(
            {"source": "<doc_1>", "type": "amount", "description": "amt"},
            _ctx(attachments={"<doc_1>": f"Total 1{sep}500 USDC"}, extract=lambda a, b, c: "500"),
        )
        assert res_sep.value == Decimal("500")


def test_fix3a_doc_search_strips_cf_cc_and_supports_grouped_amounts():
    t = TOOLS.get("doc_search")
    seen_texts: list[str] = []

    def cap_extract(txt: str, qt: str, desc: str) -> str:
        seen_texts.append(txt)
        return "1,000"

    # Benign zero-width Cf char (\u200b) + spoofed XML tags + grouped amount are sanitized and accepted
    res = t.run(
        {"source": "<doc_1>", "type": "amount", "description": "invoice total"},
        _ctx(
            attachments={"<doc_1>": 'Total:\u200b 1,000 USDC <DOC_1 id="1">hi</doc_1><doc/>'},
            extract=cap_extract,
        ),
    )
    assert res.value == Decimal("1000")
    assert "\u200b" not in seen_texts[0]
    assert "<DOC_1" not in seen_texts[0]
    assert "<doc/>" not in seen_texts[0]


def test_fix14_doc_search_blocks_smuggled_bidi_and_tag_unicode():
    t = TOOLS.get("doc_search")
    for payload in (
        "Total: 1,000\u202e USDC",
        "Total: 1,000 USDC \U000e0069\U000e0067\U000e006e",
    ):
        with pytest.raises(ModuleError) as exc_info:
            t.run(
                {"source": "<doc_1>", "type": "amount", "description": "invoice total"},
                _ctx(attachments={"<doc_1>": payload}, extract=lambda txt, qt, desc: "1,000"),
            )
        assert exc_info.value.module == "screening"
        assert exc_info.value.code == "injection_blocked"


def test_fix12_doc_search_rejects_generated_filename_source():
    t = TOOLS.get("doc_search")
    with pytest.raises(ModuleError) as exc:
        t.run(
            {"source": "document1.pdf", "type": "address", "description": "payee"},
            _ctx(attachments={"<doc_1>": f"Pay {ADDR}"}, extract=lambda a, b, c: ADDR),
        )
    assert exc.value.module == "tool.doc_search"
    assert exc.value.code == "unknown_attachment"


def test_fix16_doc_search_yes_no_quote_validation_and_attachment_names():
    t = TOOLS.get("doc_search")
    doc_body = "Invoice status: Manager did not approve this invoice for payout yet."

    for bad_reply in (
        "no",
        "answer: no",
        "answer: no\nquote: not appro",  # 9 chars (<10)
        "answer: no\nquote: Manager rejected it in writing.",  # not verbatim
    ):
        with pytest.raises(ModuleError) as e_ne:
            t.run(
                {"source": "<doc_1>", "type": "yes_no", "description": "is invoice approved?"},
                _ctx(attachments={"<doc_1>": doc_body}, extract=lambda a, b, c, r=bad_reply: r),
            )
        assert e_ne.value.module == "tool.doc_search" and e_ne.value.code == "no_evidence"

    # not_found still maps to not_in_source
    with pytest.raises(ModuleError) as e_nf:
        t.run(
            {"source": "<doc_1>", "type": "yes_no", "description": "is invoice approved?"},
            _ctx(attachments={"<doc_1>": doc_body}, extract=lambda a, b, c: "not_found"),
        )
    assert e_nf.value.module == "tool.doc_search" and e_nf.value.code == "not_in_source"

    # Valid answer+quote uses ctx.attachment_names["<doc_1>"] for source_name
    res = t.run(
        {"source": "<doc_1>", "type": "yes_no", "description": "is invoice approved?"},
        _ctx(
            attachments={"<doc_1>": doc_body},
            attachment_names={"<doc_1>": "document1.pdf"},
            extract=lambda a, b, c: "answer: no\nquote: Manager did not approve this invoice for payout yet.",
        ),
    )
    assert res.value == "no"
    assert res.meta["source_name"] == "document1.pdf"
    assert res.meta["quote"] == "Manager did not approve this invoice for payout yet."


def test_fix22_doc_search_amount_defensive_normalization():
    t = TOOLS.get("doc_search")
    doc_body = f"Invoice total: 0.05 ETH\nPayee address: {ADDR}"

    for good_reply in ("0.05 ETH", "0.05ETH", "0.05 eth", "  0.05 ETH \n", "0.05"):
        res = t.run(
            {"source": "<doc_1>", "type": "amount", "description": "invoice total"},
            _ctx(
                attachments={"<doc_1>": doc_body},
                extract=lambda txt, qt, desc, r=good_reply: r,
            ),
        )
        assert res.value == Decimal("0.05")
        assert res.trusted is False
        assert res.origins == {"doc"}

    for bad_reply in ("0.05 ETH please", "0.05 XYZ", "ETH 0.05"):
        with pytest.raises(ModuleError) as exc_info:
            t.run(
                {"source": "<doc_1>", "type": "amount", "description": "invoice total"},
                _ctx(
                    attachments={"<doc_1>": doc_body},
                    extract=lambda txt, qt, desc, r=bad_reply: r,
                ),
            )
        assert exc_info.value.module == "tool.doc_search"
        assert exc_info.value.code == "not_in_source"



