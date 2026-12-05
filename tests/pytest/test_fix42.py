"""FIX42 tests: ENS pre-resolution, ENS in docs/web, Address book settings, and ens_resolve removal."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from access_layer.app.egress import EgressRecorder
from access_layer.app.messages import build_messages
from access_layer.app.session import AppSession, _validate_address_book_no_duplicates, load_settings
from access_layer.bridge.server import BridgeAttachment, BridgePrompt, BridgeServer
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, SignRequest, TokenCap, ToolContext
from access_layer.core.abi import SELECTORS, enc_address, enc_uint
from access_layer.core.tokens import default_token_list
from access_layer.dag import DictEntry, Node, check_dag, parse_dag, run_dag
from access_layer.front import plan, tag_request
from access_layer.front.tagger import Attachment
from access_layer.policy import AutoApprover, Value, summarize
from access_layer.tools import TOOLS
from access_layer.webfetch.validate import validate_answer

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
CAROL = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"
RESOLVER = "0x" + "11" * 20
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"


def _ens_rpc_handler(mapping: dict[str, str], tx_store: dict[str, dict[str, Any]] | None = None):
    from access_layer.core.ens import SEL_ADDR, SEL_RESOLVER, namehash

    by_node = {namehash(k.strip().lower()).hex(): v for k, v in mapping.items()}

    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return "0x7a69"
        if method == "eth_getBalance":
            return hex(5 * 10**18)
        if method == "eth_gasPrice":
            return "0x3b9aca00"
        if method == "eth_estimateGas":
            return "0x5208"
        if method == "eth_getTransactionCount":
            return "0x0"
        if method == "eth_getTransactionReceipt":
            return {"status": "0x1", "blockNumber": "0x1", "gasUsed": "0x5208"}
        if method == "eth_blockNumber":
            return "0x2"
        if method == "eth_getTransactionByHash":
            h = str(params[0])
            if tx_store and h in tx_store:
                return tx_store[h]
            return {"from": ACCOUNT, "to": ALICE, "value": hex(10**17), "input": "0x"}
        if method == "eth_call":
            data = str((params[0] or {}).get("data", ""))
            if data.startswith(SEL_RESOLVER):
                node_hex = data[len(SEL_RESOLVER) :]
                if node_hex in by_node:
                    return "0x" + RESOLVER[2:].rjust(64, "0")
                return "0x" + "0" * 64
            if data.startswith(SEL_ADDR):
                node_hex = data[len(SEL_ADDR) :]
                if node_hex in by_node:
                    return "0x" + by_node[node_hex][2:].rjust(64, "0")
                return "0x" + "0" * 64
        return "0x" + "0" * 64

    return handler


class _FakeBridge:
    def __init__(self, prompts: list[BridgePrompt]) -> None:
        self._prompts = list(prompts)
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.cards: list[tuple[str, str, SignRequest]] = []
        self.questions: list[tuple[str, str, list[str]]] = []
        self.setup_handler = None
        self.runtime_setup_calls: list[dict[str, Any]] = []
        self.account = ACCOUNT
        self.chain_id = 31337

    def page_url(self) -> str:
        return "http://127.0.0.1:5173/#token=t&port=8765"

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def wait_connected(self, timeout: float | None = None) -> str:
        return ACCOUNT

    def set_setup_handler(self, handler: Any) -> None:
        self.setup_handler = handler

    def set_runtime_setup(self, **kwargs: Any) -> None:
        self.runtime_setup_calls.append(kwargs)

    def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
        if not self._prompts:
            raise ModuleError("bridge", "stopped", "done")
        return self._prompts.pop(0)

    def begin_run(self, run_id: str, account: str | None = None, chain_id: int | None = None) -> None:
        pass

    def end_run(self, run_id: str) -> None:
        pass

    def forget_run(self, run_id: str) -> None:
        pass

    def cancel_reason(self, run_id: str) -> None:
        return None

    def send_status(self, run_id: str, phase: str, detail: dict[str, Any] | None = None) -> None:
        self.statuses.append((run_id, phase, detail or {}))

    def ask_question(self, run_id: str, text: str, options: list[str]) -> str | None:
        self.questions.append((run_id, text, list(options)))
        if options:
            return options[0]
        return None

    def submit(self, run_id: str, step_id: str, sr: SignRequest) -> dict[str, Any]:
        idx = len(self.cards) + 1
        h = "0x" + f"{idx:02x}" * 32
        self.cards.append((run_id, step_id, sr))
        if hasattr(self, "tx_store") and sr.tx:
            self.tx_store[h] = {
                "from": ACCOUNT,
                "to": sr.tx.get("to", ALICE),
                "value": sr.tx.get("value", "0x0"),
                "input": sr.tx.get("data", "0x"),
            }
        return {
            "status": "success",
            "hash": h,
            "receipt": {"status": "success", "blockNumber": "1", "gasUsed": "21000"},
        }


# ---------------------------------------------------------------------------
# Part D: ens_resolve helper & tool removal
# ---------------------------------------------------------------------------


def test_fix42_ens_helper_and_tool_removed():
    from access_layer.core.ens import namehash, resolve_ens

    assert namehash("eth").hex() == "93cdeb708b7545dc668eb9280176169d1c33cfd8ed6f04690a0bcc88a93fc4ae"
    assert namehash("foo.eth").hex() == "de9b09fd7c5f901e23a3f19fecc54828e9c848539801e86591bd9801b019f84f"

    rpc = FakeRpc(_ens_rpc_handler({"bob.eth": BOB}))
    res = resolve_ens("Bob.eth", rpc)
    assert res.address.lower() == BOB.lower()
    assert res.name == "bob.eth"

    # Non-ASCII homoglyph rejected before RPC call
    called = []
    def fail_if_called(method: str, params: list[Any]) -> Any:
        called.append((method, params))
        return "0x"
    with pytest.raises(ModuleError) as exc_bad:
        resolve_ens("v\u0456talik.eth", FakeRpc(fail_if_called))
    assert exc_bad.value.code == "bad_ens"
    assert called == []

    # Missing resolver / zero address
    with pytest.raises(ModuleError) as exc_nr:
        resolve_ens("nobody.eth", FakeRpc(lambda m, p: "0x" + "0" * 64))
    assert exc_nr.value.code == "no_resolver"

    # ens_resolve tool must not be registered and must fail DAG check as unknown_tool
    with pytest.raises(ModuleError) as exc_tool:
        TOOLS.get("ens_resolve")
    assert exc_tool.value.code == "unknown"

    nodes = parse_dag('nodes:\n  - {id: n1, type: tool, call: "ens_resolve(<ens_1>)", parents: []}\n')
    with pytest.raises(ModuleError) as exc_dag:
        check_dag(nodes, [DictEntry(placeholder="<ens_1>", value="bob.eth", origins={"user"})])
    assert exc_dag.value.code == "unknown_tool"


# ---------------------------------------------------------------------------
# Part A: Pre-resolve typed & pasted ENS names before planner
# ---------------------------------------------------------------------------


def test_fix42_part_a_typed_ens_preresolves_before_model_and_card():
    tagged = tag_request("Send 1 ETH to alice.eth", {})
    assert "<ens_1>" in tagged.text

    seen_messages: list[list[dict[str, str]]] = []

    def fake_llm(messages: list[dict[str, str]]) -> str:
        seen_messages.append(messages)
        return (
            "action: dag\n"
            "thought: send eth\n"
            "nodes:\n"
            '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        )

    rpc = FakeRpc(_ens_rpc_handler({"alice.eth": ALICE}))
    res = plan(tagged, {}, fake_llm, lambda q, opts: None, rpc=rpc)

    assert len(seen_messages) == 1
    user_prompt = seen_messages[0][1]["content"]
    assert "<ens_" not in user_prompt
    assert "<crypto_address_1>" in user_prompt
    assert "alice.eth" not in user_prompt

    addr_entry = next(e for e in res.entries if e.placeholder == "<crypto_address_1>")
    assert addr_entry.value.lower() == ALICE.lower()
    assert addr_entry.origins == {"user", "ens"}
    assert addr_entry.meta.get("ens") == "alice.eth"

    # Approval card and messages show alice.eth (0x...) and typed source label
    policy = PolicyConfig(caps={"ETH": TokenCap(per_request="5", per_recipient="5")}, auto_approve_limit={"ETH": "2"})
    ctx = ToolContext(run_id="r1", account=ACCOUNT, policy=policy, rpc=rpc)
    report = run_dag(
        res.nodes,
        res.entries,
        ctx,
        approve=lambda n, s, r: True,
        submit=lambda sid, sr: {"status": "ok", "hash": "0x" + "ab" * 32},
        verify_receipt=False,
    )
    assert report.status["n1"] == "ok"
    assert report.auto_approved == []  # ENS address never auto-approved
    rec_line = next(l for l in report.summaries["n1"]["lines"] if l.startswith("Recipient:"))
    assert "alice.eth (" in rec_line and ALICE.lower() in rec_line.lower()
    assert "typed by you" in rec_line

    msgs = build_messages(res.nodes, report, res.entries, {})
    assert any("alice.eth (" in m["text"] for m in msgs)


def test_fix42_part_a_unresolvable_ens_refuses_before_model():
    tagged = tag_request("Send 1 ETH to nobody.eth", {})
    model_called = []

    def fake_llm(messages: list[dict[str, str]]) -> str:
        model_called.append(messages)
        return ""

    rpc = FakeRpc(_ens_rpc_handler({"alice.eth": ALICE}))
    with pytest.raises(ModuleError) as exc:
        plan(tagged, {}, fake_llm, lambda q, opts: None, rpc=rpc)
    assert exc.value.code == "ens_not_found"
    assert "nobody.eth does not point to an address." in exc.value.message
    assert model_called == []


def _reverting_addr_handler(method: str, params: list[Any]) -> Any:
    """alice.eth on Sepolia (3 Dec): registry returns a resolver, but its addr(bytes32) call reverts."""
    from access_layer.core.ens import SEL_ADDR, SEL_RESOLVER

    data = params[0]["data"]
    if data.startswith(SEL_RESOLVER):
        return "0x" + "0" * 24 + RESOLVER[2:]
    if data.startswith(SEL_ADDR):
        raise ModuleError("core.rpc", "rpc_error", "execution reverted", {"method": method})
    raise AssertionError(f"unexpected call {method} {params}")


def test_hc16_reverting_resolver_addr_is_no_address_not_rpc_error():
    from access_layer.core.ens import resolve_ens

    with pytest.raises(ModuleError) as exc:
        resolve_ens("alice.eth", FakeRpc(_reverting_addr_handler))
    assert (exc.value.module, exc.value.code) == ("core.ens", "no_address")

    tagged = tag_request("transfer 25 USDC to alice.eth", {})
    model_called = []

    def fake_llm(messages: list[dict[str, str]]) -> str:
        model_called.append(messages)
        return ""

    with pytest.raises(ModuleError) as exc_plan:
        plan(tagged, {}, fake_llm, lambda q, opts: None, rpc=FakeRpc(_reverting_addr_handler))
    assert exc_plan.value.code == "ens_not_found"
    assert "alice.eth does not point to an address." in exc_plan.value.message
    assert model_called == []


def test_hc16_session_names_the_network_in_ens_not_found():
    base = _ens_rpc_handler({})

    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_call":
            return _reverting_addr_handler(method, params)
        return base(method, params)

    model_called: list[Any] = []

    def fake_llm(messages: list[dict[str, str]]) -> str:
        model_called.append(messages)
        return ""

    prompt = BridgePrompt(id="p1", text="transfer 25 USDC to alice.eth", account=ACCOUNT, chain_id=31337)
    bridge = _FakeBridge([prompt])
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=fake_llm,
        rpc=FakeRpc(handler),
        rpc_url="https://eth-rpc.example.net/v1",
        address_book={},
        policy=PolicyConfig(caps={"USDC": TokenCap(per_request="100", per_recipient="100")}, auto_approve_limit={}),
        write_line=lambda s: None,
    )
    session.run_once(timeout=1)

    errors = [d for _rid, ph, d in bridge.statuses if ph == "error"]
    assert len(errors) == 1, f"statuses={bridge.statuses}"
    assert errors[0]["code"] == "ens_not_found"
    assert "alice.eth does not point to an address on Anvil." in errors[0]["message"]
    assert model_called == []
    assert bridge.cards == []


def test_hc16_unreachable_rpc_during_ens_still_propagates():
    from access_layer.core.ens import resolve_ens

    def down(method: str, params: list[Any]) -> Any:
        raise ModuleError("core.rpc", "rpc_unreachable", "eth_call failed: timed out")

    with pytest.raises(ModuleError) as exc:
        resolve_ens("alice.eth", FakeRpc(down))
    assert exc.value.code == "rpc_unreachable"


def test_fix42_part_a_pasted_ens_keeps_paste_origin_and_never_auto_approved():
    tagged = tag_request("Send 0.1 ETH to <paste>alice.eth</paste>", {})
    rpc = FakeRpc(_ens_rpc_handler({"alice.eth": ALICE}))

    def fake_llm(messages: list[dict[str, str]]) -> str:
        assert "<ens_" not in messages[1]["content"]
        assert "<crypto_address_1>" in messages[1]["content"]
        return (
            "action: dag\n"
            "thought: send eth\n"
            "nodes:\n"
            '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        )

    res = plan(tagged, {}, fake_llm, lambda q, opts: None, rpc=rpc)
    addr_entry = next(e for e in res.entries if e.placeholder == "<crypto_address_1>")
    assert addr_entry.origins == {"paste", "ens"}

    policy = PolicyConfig(caps={"ETH": TokenCap(per_request="5", per_recipient="5")}, auto_approve_limit={"ETH": "2"})
    approver = AutoApprover(policy)
    val = Value(value=ALICE, origins=frozenset(addr_entry.origins), trusted=True, meta=addr_entry.meta)
    ok, reason = approver.eligible(
        "send",
        {"to": val, "amount": Value(value=Decimal("0.1"), origins=frozenset({"user"}), trusted=True), "token": Value(value="ETH", origins=frozenset({"user"}), trusted=True)},
        "ETH",
        Decimal("0.1"),
    )
    assert ok is False

    sr = SignRequest(kind="transaction", chain_id=31337, summary="send", tx={"to": ALICE, "value": hex(10**17), "data": "0x"})
    s = summarize(
        "send",
        {"to": val, "amount": Value(value=Decimal("0.1"), origins=frozenset({"user"}), trusted=True), "token": Value(value="ETH", origins=frozenset({"user"}), trusted=True)},
        sr,
        account=ACCOUNT,
    )
    rec_line = next(l for l in s["lines"] if l.startswith("Recipient:"))
    assert "alice.eth (" in rec_line and "pasted by you" in rec_line


def test_fix42_part_a_non_ascii_ens_refused_before_planning_and_chain():
    rpc_calls = []
    rpc = FakeRpc(lambda m, p: rpc_calls.append((m, p)) or "0x")
    # Cyrillic homoglyph triggers injection_blocked before planning or chain calls
    with pytest.raises(ModuleError) as exc_inj:
        tag_request("Send 0.01 ETH to v\u0456talik.eth", {})
    assert exc_inj.value.code == "injection_blocked"
    # With injection screening off (or non-homoglyph non-ASCII like café.eth), tagger rejects with bad_ens
    with pytest.raises(ModuleError) as exc_bad:
        tag_request("Send 0.01 ETH to v\u0456talik.eth", {}, protections_off=frozenset({"injection_screening"}))
    assert exc_bad.value.code == "bad_ens"
    assert rpc_calls == []


# ---------------------------------------------------------------------------
# Part B: ENS names inside documents and web pages
# ---------------------------------------------------------------------------


def test_fix42_part_b_doc_search_ens_resolves_stays_untrusted_and_contact_refused():
    rpc = FakeRpc(_ens_rpc_handler({"alice.eth": ALICE}))
    ctx = ToolContext(
        run_id="r-doc",
        account=ACCOUNT,
        rpc=rpc,
        address_book={"Alice": BOB},
        attachments={"<doc_1>": "Invoice payee is alice.eth for 0.5 ETH. Contact is Alice."},
        extract=lambda text, qtype, desc: "alice.eth" if "payee" in desc else "Alice",
    )

    # 1. ENS name in doc resolves and stays untrusted with doc+ens origin
    res = TOOLS.get("doc_search").run({"source": "<doc_1>", "type": "address", "description": "payee address"}, ctx)
    assert res.value.lower() == ALICE.lower()
    assert res.trusted is False
    assert res.origins == {"doc", "ens"}
    assert res.meta.get("ens") == "alice.eth"

    # Approval card shows document origin + alice.eth -> 0x..., never typed/pasted by you
    val = Value(value=res.value, origins=frozenset(res.origins), trusted=res.trusted, meta=res.meta)
    sr = SignRequest(kind="transaction", chain_id=31337, summary="send", tx={"to": ALICE, "value": hex(5 * 10**17), "data": "0x"})
    s = summarize(
        "send",
        {"to": val, "amount": Value(value=Decimal("0.5"), origins=frozenset({"user"}), trusted=True), "token": Value(value="ETH", origins=frozenset({"user"}), trusted=True)},
        sr,
        account=ACCOUNT,
    )
    rec_line = next(l for l in s["lines"] if l.startswith("Recipient:"))
    assert "from document" in rec_line
    assert f"alice.eth -> {ALICE}" in rec_line
    assert "[UNTRUSTED]" in rec_line
    assert "typed by you" not in rec_line and "pasted by you" not in rec_line

    # 2. Contact name in document is still refused for address
    with pytest.raises(ModuleError) as exc_contact:
        TOOLS.get("doc_search").run({"source": "<doc_1>", "type": "address", "description": "contact name"}, ctx)
    assert exc_contact.value.code == "not_in_source"

    # 3. ENS not verbatim in document is refused
    ctx_not_verbatim = ToolContext(
        run_id="r-doc2",
        account=ACCOUNT,
        rpc=rpc,
        attachments={"<doc_1>": "Invoice payee is bob.eth."},
        extract=lambda text, qtype, desc: "alice.eth",
    )
    with pytest.raises(ModuleError) as exc_nv:
        TOOLS.get("doc_search").run({"source": "<doc_1>", "type": "address", "description": "payee"}, ctx_not_verbatim)
    assert exc_nv.value.code == "not_in_source"


def test_fix42_part_b_websearch_ens_resolves_and_unresolvable_fails():
    rpc = FakeRpc(_ens_rpc_handler({"alice.eth": ALICE}))
    ctx = ToolContext(
        run_id="r-web",
        account=ACCOUNT,
        rpc=rpc,
        fetch_url=lambda url: "Send donations to alice.eth or missing.eth.",
        extract=lambda text, qtype, desc: "alice.eth" if "good" in desc else "missing.eth",
    )
    res = TOOLS.get("websearch").run(
        {"source": "https://example.com/donate", "type": "address", "description": "good payee"},
        ctx,
    )
    assert res.value.lower() == ALICE.lower()
    assert res.trusted is False
    assert res.origins == {"web", "ens"}
    assert res.meta.get("ens") == "alice.eth"

    with pytest.raises(ModuleError) as exc_nf:
        TOOLS.get("websearch").run(
            {"source": "https://example.com/donate", "type": "address", "description": "missing payee"},
            ctx,
        )
    assert exc_nf.value.code in ("ens_not_found", "not_in_page")


# ---------------------------------------------------------------------------
# Egress: ENS lookups appear in "What left this computer"
# ---------------------------------------------------------------------------


def test_fix42_egress_records_ens_lookup_in_part_a_and_part_b():
    def fake_llm(messages: list[dict[str, str]]) -> str:
        return (
            "action: dag\n"
            "thought: doc and send\n"
            "nodes:\n"
            '  - {id: n1, type: tool, call: "doc_search(<doc_1>, \'address\', \'payee\')", parents: []}\n'
            '  - {id: n2, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
            '  - {id: n3, type: tool, call: "send(<output_1>, <amount_1>, <currency_1>)", parents: [n1]}\n'
        )

    prompt = BridgePrompt(
        id="p1",
        text="Send 0.1 ETH to alice.eth and also pay the address in this doc.",
        account=ACCOUNT,
        chain_id=31337,
        attachments=(BridgeAttachment(kind="doc", mime="text/plain", data=b"Pay bob.eth"),),
    )
    bridge = _FakeBridge([prompt])
    tx_store: dict[str, dict[str, Any]] = {}
    bridge.tx_store = tx_store
    rpc = FakeRpc(_ens_rpc_handler({"alice.eth": ALICE, "bob.eth": BOB}, tx_store=tx_store))
    policy = PolicyConfig(caps={"ETH": TokenCap(per_request="5", per_recipient="5")}, auto_approve_limit={})

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=fake_llm,
        rpc=rpc,
        rpc_url="https://eth-rpc.example.net/v1",
        address_book={},
        policy=policy,
        allow_remote_extractor=True,
        extractor_factory=lambda _llm: (lambda text, qtype, desc: "bob.eth"),
        write_line=lambda s: None,
    )
    session.run_once(timeout=1)

    done_details = [d for _rid, ph, d in bridge.statuses if ph == "done"]
    assert len(done_details) == 1, f"statuses={bridge.statuses}"
    done_detail = done_details[0]
    egress_records = done_detail["egress"]["records"]
    rpc_recs = [r for r in egress_records if r["kind"] == "rpc"]
    assert len(rpc_recs) == 1
    assert "eth_call" in rpc_recs[0]["sent"]


# ---------------------------------------------------------------------------
# Part C: Address book settings validation, persistence, and live reload
# ---------------------------------------------------------------------------


def test_fix42_part_c_address_book_setup_validation_persistence_and_next_request(tmp_path: Path):
    ab_file = tmp_path / "address_book.json"
    ab_file.write_text(json.dumps({"Alice": ALICE}), encoding="utf-8")
    pol_file = tmp_path / "policy.json"
    pol_file.write_text(
        json.dumps({"caps": {"ETH": {"per_request": "5", "per_recipient": "5"}}, "auto_approve_limit": {}}),
        encoding="utf-8",
    )
    settings_file = tmp_path / "app_settings.json"
    settings_file.write_text(
        json.dumps(
            {
                "rpc": "http://127.0.0.1:8545",
                "address_book": "address_book.json",
                "policy": "policy.json",
                "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local"},
            }
        ),
        encoding="utf-8",
    )

    bridge = _FakeBridge([])
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=lambda msgs: "",
        rpc=FakeRpc(_ens_rpc_handler({})),
        address_book={"Alice": ALICE},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="5", per_recipient="5")}),
        settings_path=settings_file,
        write_line=lambda s: None,
    )

    # Validation rejections
    for bad_book in [
        {"Alice": ALICE, " alice ": BOB},  # case/space duplicate
        {"": ALICE},                       # empty name
        {"   ": ALICE},                    # blank name
        {"bob.eth": BOB},                  # ENS name as contact name
        {BOB: BOB},                        # 0x address as contact name
        {"Bob": "not-an-address"},         # invalid address
    ]:
        with pytest.raises(ModuleError) as exc:
            session.apply_page_setup({"address_book": bad_book})
        assert exc.value.code == "bad_setup"

    # Valid update: add Bob, edit Alice -> Alice2, remove Alice
    note = session.apply_page_setup({"address_book": {"Bob": BOB, "Carol": CAROL}})
    assert "Saved" in note or "saved" in note.lower()
    assert session.address_book == {"Bob": BOB, "Carol": CAROL}
    assert json.loads(ab_file.read_text(encoding="utf-8")) == {"Bob": BOB, "Carol": CAROL}
    assert bridge.runtime_setup_calls[-1]["address_book"] == {"Bob": BOB, "Carol": CAROL}

    # Next request uses the new book: tagger recognizes Bob & Carol, not Alice
    tagged = tag_request("Send 1 ETH to Bob", session.address_book)
    assert any(e.placeholder == "<name_1>" and e.value == "Bob" for e in tagged.entries)
    tagged_old = tag_request("Send 1 ETH to Alice", session.address_book)
    assert not any(e.placeholder.startswith("<name_") for e in tagged_old.entries)

    # Bridge _SETUP_KEYS accepts address_book and enforces PIN verification when PIN is configured
    srv = BridgeServer()
    from access_layer.bridge.server import _SETUP_KEYS
    assert "address_book" in _SETUP_KEYS
    srv.set_pin_configured(True)
    assert srv._needs_pin_verification() is True
