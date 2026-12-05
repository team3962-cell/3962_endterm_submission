"""FIX89: product_info(question) tool, a one-argument alias of doc_search(<doc_0>, 'text', question)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from access_layer.app.app_info import (
    APP_INFO_ID,
    HELP_SECTION_GUIDANCE,
    MANIFEST_LINE,
    AppInfoInputs,
    build_app_info,
    build_static_app_info,
)
from access_layer.app.messages import build_messages
from access_layer.app.session import AppSession
from access_layer.bridge import BridgePrompt
from access_layer.core import ModuleError, ToolContext
from access_layer.dag import DictEntry, Node, check_dag, parse_call, run_dag
from access_layer.front.planner import prompt_without_tools
from access_layer.front.tagger import tag_request
from access_layer.policy import check_plan_against_request
from access_layer.tools import TOOLS

from test_app import ACCOUNT, ALICE, _FakeAppBridge, _FakePlan, _make_rpc, _send_policy

REPO = (Path(__file__).resolve().parents[2] / "source")


def _check_error_code(nodes: list[Node], entries: list[DictEntry] | None = None) -> str:
    with pytest.raises(ModuleError) as exc:
        check_dag(nodes, entries or [], attachments={APP_INFO_ID}, allow_search_name=True)
    return exc.value.code


def test_product_info_registered_and_spec() -> None:
    assert "product_info" in TOOLS.names()
    tool = TOOLS.get("product_info")
    assert tool.spec.name == "product_info"
    assert tool.spec.exec_class == "read"
    assert tool.spec.output_trusted is False
    assert [a.name for a in tool.spec.args] == ["question"]
    assert tool.spec.args[0].accepted == ["string"]


def test_parser_and_static_checks_accept_valid_product_info() -> None:
    pc = parse_call('product_info("which network am I on")')
    assert pc.tool == "product_info"
    assert len(pc.args) == 1
    assert pc.args[0].kind == "string"
    assert pc.args[0].raw == "which network am I on"

    nodes = [Node(id="n1", type="tool", call='product_info("which network am I on")', parents=[])]
    # Valid with or without explicit attachments={APP_INFO_ID}
    check_dag(nodes, [], attachments={APP_INFO_ID}, allow_search_name=True)
    check_dag(nodes, [], allow_search_name=True)
    check_plan_against_request(nodes, [], "which network am I on?")


def test_static_checks_reject_invalid_product_info_with_doc_search_codes() -> None:
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
    ]

    # 1) With parents -> doc_search_has_parents
    pi_parents = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n2", type="tool", call='product_info("which network am I on")', parents=["n1"]),
    ]
    ds_parents = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n2", type="tool", call='doc_search(<doc_0>, \'text\', "which network am I on")', parents=["n1"]),
    ]
    assert _check_error_code(pi_parents, entries) == _check_error_code(ds_parents, entries) == "doc_search_has_parents"

    # 2) With an <output_k> argument (bare or embedded) -> placeholder_in_description
    pi_out_bare = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n2", type="tool", call="product_info(<output_1>)", parents=["n1"]),
    ]
    ds_out_bare = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n2", type="tool", call="doc_search(<doc_0>, 'text', <output_1>)", parents=["n1"]),
    ]
    assert _check_error_code(pi_out_bare, entries) == _check_error_code(ds_out_bare, entries) == "placeholder_in_description"

    pi_out_str = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n2", type="tool", call='product_info("balance is <output_1>")', parents=["n1"]),
    ]
    ds_out_str = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n2", type="tool", call='doc_search(<doc_0>, \'text\', "balance is <output_1>")', parents=["n1"]),
    ]
    assert _check_error_code(pi_out_str, entries) == _check_error_code(ds_out_str, entries) == "placeholder_in_description"

    # 3) With a placeholder in the question -> placeholder_in_description
    pi_ph = [Node(id="n1", type="tool", call='product_info("does <name_1> exist")', parents=[])]
    ds_ph = [Node(id="n1", type="tool", call='doc_search(<doc_0>, \'text\', "does <name_1> exist")', parents=[])]
    assert _check_error_code(pi_ph, entries) == _check_error_code(ds_ph, entries) == "placeholder_in_description"

    # 4) With a literal 0x address in the question -> wallet_data_in_query
    pi_addr = [Node(id="n1", type="tool", call=f'product_info("check {ALICE}")', parents=[])]
    ds_addr = [Node(id="n1", type="tool", call=f'doc_search(<doc_0>, \'text\', "check {ALICE}")', parents=[])]
    assert _check_error_code(pi_addr, entries) == _check_error_code(ds_addr, entries) == "wallet_data_in_query"

    # 5) Empty or whitespace-only question -> bad_description
    pi_empty = [Node(id="n1", type="tool", call='product_info("   ")', parents=[])]
    ds_empty = [Node(id="n1", type="tool", call='doc_search(<doc_0>, \'text\', "   ")', parents=[])]
    assert _check_error_code(pi_empty, entries) == _check_error_code(ds_empty, entries) == "bad_description"

    # 6) Over 80 chars -> description_too_long
    long_q = "a" * 81
    pi_long = [Node(id="n1", type="tool", call=f'product_info("{long_q}")', parents=[])]
    ds_long = [Node(id="n1", type="tool", call=f'doc_search(<doc_0>, \'text\', "{long_q}")', parents=[])]
    assert _check_error_code(pi_long, entries) == _check_error_code(ds_long, entries) == "description_too_long"

    # 7) Used as a parent of another node -> text_output_used
    pi_parent_used = [
        Node(id="n1", type="tool", call='product_info("connected network")', parents=[]),
        Node(id="n2", type="tool", call="get_bal(<currency_1>)", parents=["n1"]),
    ]
    ds_parent_used = [
        Node(id="n1", type="tool", call='doc_search(<doc_0>, \'text\', "connected network")', parents=[]),
        Node(id="n2", type="tool", call="get_bal(<currency_1>)", parents=["n1"]),
    ]
    assert _check_error_code(pi_parent_used, entries) == _check_error_code(ds_parent_used, entries) == "text_output_used"

    # 8) Output referenced by another node -> text_output_used
    pi_out_used = [
        Node(id="n1", type="tool", call='product_info("connected network")', parents=[]),
        Node(id="n2", type="tool", call='ask_user("Answer: <output_1>")', parents=["n1"]),
    ]
    ds_out_used = [
        Node(id="n1", type="tool", call='doc_search(<doc_0>, \'text\', "connected network")', parents=[]),
        Node(id="n2", type="tool", call='ask_user("Answer: <output_1>")', parents=["n1"]),
    ]
    assert _check_error_code(pi_out_used, entries) == _check_error_code(ds_out_used, entries) == "text_output_used"


def test_doc_search_doc0_non_text_still_raises_app_info_text_only_mentioning_product_info() -> None:
    bad_node = [Node(id="n1", type="tool", call='doc_search(<doc_0>, \'amount\', "cap")', parents=[])]
    with pytest.raises(ModuleError) as exc_dag:
        check_dag(bad_node, [], attachments={APP_INFO_ID})
    assert exc_dag.value.code == "app_info_text_only"
    assert "product_info" in exc_dag.value.message

    ctx = ToolContext(
        attachments={APP_INFO_ID: "Token cap is 5 ETH."},
        attachment_names={APP_INFO_ID: "app info"},
        extract=lambda text, qtype, desc: "5",
    )
    with pytest.raises(ModuleError) as exc_tool:
        TOOLS.get("doc_search").run({"source": APP_INFO_ID, "type": "amount", "description": "cap"}, ctx)
    assert exc_tool.value.code == "app_info_text_only"
    assert "product_info" in exc_tool.value.message


def test_executor_product_info_matches_doc_search_exactly() -> None:
    app_doc = build_app_info(
        AppInfoInputs(
            account=ACCOUNT,
            chain_id=31337,
            local_model="LocalTest",
            tools=[(n, TOOLS.get(n).spec.exec_class, TOOLS.get(n).spec.description) for n in TOOLS.names()],
            tokens=["ETH", "USDC"],
        )
    )
    question = "which network am I on"

    def _run_node(call_str: str) -> tuple[Any, list[tuple[str, str, str]]]:
        extract_calls: list[tuple[str, str, str]] = []

        def fake_extract(text: str, qtype: str, desc: str) -> str:
            extract_calls.append((text, qtype, desc))
            return "You are connected to Anvil (chain id 31337)."

        ctx = ToolContext(
            run_id="run-exec",
            attachments={APP_INFO_ID: app_doc},
            attachment_names={APP_INFO_ID: "app info"},
            extract=fake_extract,
            config={"app_info_not_found_reply": HELP_SECTION_GUIDANCE},
        )
        node = Node(id="n1", type="tool", call=call_str, parents=[])
        report = run_dag([node], [], ctx, approve=lambda *a: True, submit=lambda *a: {})
        return report, extract_calls

    rep_pi, calls_pi = _run_node(f'product_info("{question}")')
    rep_ds, calls_ds = _run_node(f'doc_search(<doc_0>, \'text\', "{question}")')

    assert rep_pi.status == rep_ds.status == {"n1": "ok"}
    assert rep_pi.outputs == rep_ds.outputs == {"n1": "You are connected to Anvil (chain id 31337)."}
    assert rep_pi.output_meta == rep_ds.output_meta
    assert calls_pi == calls_ds

    # Direct tool run also matches unchanged
    ctx_direct = ToolContext(
        attachments={APP_INFO_ID: app_doc},
        attachment_names={APP_INFO_ID: "app info"},
        extract=lambda text, qtype, desc: "Check Help. [[OPEN_HELP:networks]]",
        config={"app_info_not_found_reply": HELP_SECTION_GUIDANCE},
    )
    res_pi = TOOLS.get("product_info").run({"question": question}, ctx_direct)
    res_ds = TOOLS.get("doc_search").run({"source": APP_INFO_ID, "type": "text", "description": question}, ctx_direct)
    assert res_pi == res_ds
    assert res_pi.meta.get("open_help_target") == "networks"


def test_end_to_end_session_product_info_matches_doc_search_and_legacy_still_works() -> None:
    def _run_session(call_str: str, *, run_id: str, reader: str = "local") -> dict[str, Any]:
        seen_docs: list[str] = []

        def planner(tagged, book, llm, choose, **kwargs):
            return _FakePlan(
                nodes=[Node(id="n1", type="tool", call=call_str, parents=[])],
                entries=list(tagged.entries),
                dag_text="",
                transcript=[],
            )

        def llm(messages: list[dict[str, str]]) -> str:
            seen_docs.append(messages[-1]["content"])
            if reader == "cloud":
                return "You are on {{network}} ({{chain_id}}), wallet {{account}}."
            return f"You are on Anvil (31337), wallet {ACCOUNT}."

        def fake_extractor_factory(selected_llm):
            def _extract(text: str, qtype: str, desc: str) -> str:
                return selected_llm([{"role": "user", "content": text}])
            return _extract

        bridge = _FakeAppBridge(
            [
                BridgePrompt(
                    id=f"p-{run_id}",
                    text="which network am I on and what is my wallet?",
                    account=ACCOUNT,
                    chain_id=31337,
                    reader=reader,
                )
            ]
        )
        sess = AppSession(
            bridge=bridge,
            tagger=tag_request,
            planner=planner,
            llm=llm,
            cloud_llm=llm if reader == "cloud" else None,
            rpc=_make_rpc({}),
            address_book={"Alice": ALICE},
            policy=_send_policy(),
            llm_is_local=True,
            extractor_factory=fake_extractor_factory,
            run_id_factory=lambda: run_id,
        )
        sess.run_forever()
        assert bridge.statuses[-1][1] == "done", bridge.statuses[-1]
        done = bridge.statuses[-1][2]
        return {"done": done, "seen_docs": seen_docs}

    # Local reader: product_info vs legacy doc_search(<doc_0>, 'text', ...)
    pi_local = _run_session('product_info("connected network and wallet")', run_id="run-pi-local")
    ds_local = _run_session('doc_search(<doc_0>, \'text\', "connected network and wallet")', run_id="run-ds-local")

    assert pi_local["seen_docs"] == ds_local["seen_docs"]
    assert pi_local["done"]["messages"] == ds_local["done"]["messages"]
    assert pi_local["done"]["egress"] == ds_local["done"]["egress"]
    assert pi_local["done"]["messages"][0]["source"] == "app info"
    assert pi_local["done"]["messages"][0]["untrusted"] is False
    assert pi_local["done"]["rows"][0]["output"] == ds_local["done"]["rows"][0]["output"]
    assert pi_local["done"]["rows"][0].get("source") == ds_local["done"]["rows"][0].get("source") == "document"

    # Cloud reader: static zero-fingerprint template + local slot expansion + identical egress
    pi_cloud = _run_session('product_info("connected network and wallet")', run_id="run-pi-cloud", reader="cloud")
    ds_cloud = _run_session('doc_search(<doc_0>, \'text\', "connected network and wallet")', run_id="run-ds-cloud", reader="cloud")

    assert pi_cloud["seen_docs"] == ds_cloud["seen_docs"]
    assert ACCOUNT not in pi_cloud["seen_docs"][0]
    assert pi_cloud["done"]["messages"] == ds_cloud["done"]["messages"]
    assert pi_cloud["done"]["egress"] == ds_cloud["done"]["egress"]
    assert ACCOUNT in pi_cloud["done"]["messages"][0]["text"]


def test_messages_help_action_matches_between_product_info_and_doc_search() -> None:
    ctx = ToolContext(
        run_id="run-msg",
        attachments={APP_INFO_ID: build_static_app_info()},
        attachment_names={APP_INFO_ID: "app info"},
        extract=lambda txt, qt, desc: "See Help for contacts. [[OPEN_HELP:contacts]]",
        config={"app_info_not_found_reply": HELP_SECTION_GUIDANCE},
    )
    pi_node = Node(id="n1", type="tool", call='product_info("how do I manage contacts")', parents=[])
    ds_node = Node(id="n1", type="tool", call='doc_search(<doc_0>, \'text\', "how do I manage contacts")', parents=[])

    rep_pi = run_dag([pi_node], [], ctx, approve=lambda *a: True, submit=lambda *a: {})
    rep_ds = run_dag([ds_node], [], ctx, approve=lambda *a: True, submit=lambda *a: {})

    msgs_pi = build_messages([pi_node], rep_pi, [], {}, wallet_address=ACCOUNT, chain_id=31337)
    msgs_ds = build_messages([ds_node], rep_ds, [], {}, wallet_address=ACCOUNT, chain_id=31337)
    assert msgs_pi == msgs_ds
    assert msgs_pi[0]["action"] == {
        "type": "open_settings",
        "category": "help",
        "label": "Show in Help",
        "target": "contacts",
    }


def test_app_info_document_and_manifest_include_product_info() -> None:
    assert "product_info" in MANIFEST_LINE
    assert "<doc_0>" not in MANIFEST_LINE

    static_doc = build_static_app_info()
    assert f"Number of tools available: {len(TOOLS.names())}" in static_doc
    assert "product_info" in static_doc
    assert "Helpers (no blockchain call):" in static_doc
    helpers_line = next(ln for ln in static_doc.splitlines() if "Helpers (no blockchain call):" in ln)
    assert "product_info" in helpers_line


def test_prompt_has_product_info_no_doc_0_and_parts_match() -> None:
    head_path = REPO / "prompts" / "parts" / "one_head.txt"
    rules_path = REPO / "prompts" / "parts" / "one_dag_rules.txt"
    combined_path = REPO / "prompts" / "one_model.txt"

    head_bytes = head_path.read_bytes()
    rules_bytes = rules_path.read_bytes()
    combined_bytes = combined_path.read_bytes()

    assert b"\r" not in combined_bytes
    assert combined_bytes == head_bytes + rules_bytes

    prompt = combined_path.read_text(encoding="utf-8")
    assert "  product_info(question) [read]: question=string" in prompt
    assert "<doc_0>" not in prompt

    d9_section = prompt.split("## D9. Questions about the app or the session", 1)[1].split("## D9. DAG format", 1)[0]
    assert "<doc_0>" not in d9_section
    assert 'product_info("<what the user asked, in plain words>")' in d9_section

    # prompt_without_tools drops the product_info row and marks it turned off
    stripped = prompt_without_tools(prompt, ["product_info"])
    assert "  product_info(question) [read]: question=string" not in stripped
    assert "Turned off by the user in Settings -> Tools" in stripped
    assert "product_info" in stripped.split("Turned off by the user in Settings -> Tools", 1)[1].split("\n", 1)[0]
