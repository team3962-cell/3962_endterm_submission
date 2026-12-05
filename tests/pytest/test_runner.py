"""Unit tests for access_layer.runner (fakes and plain callables only)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from access_layer.core import FakeRpc, ModuleError, PolicyConfig, SignRequest, TokenCap
from access_layer.dag import DictEntry, Node, check_dag, parse_dag
from access_layer.runner import (
    load_inputs,
    run_flow,
    validate_local_rpc_url,
)
from access_layer.runner.__main__ import main as cli_main

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
EXAMPLE_DIR = REPO_ROOT / "examples" / "send_eth"


class _FakeBridge:
    """In-memory test double for BridgeSubmitter + BridgeServer."""

    def __init__(
        self,
        *,
        account: str = ACCOUNT,
        chain_id: Optional[int] = 31337,
        run_id: str = "run-test-1",
        connect_error: Optional[Exception] = None,
        submit_handler: Optional[Callable[[str, SignRequest], dict[str, Any]]] = None,
    ) -> None:
        self.account = account
        self.chain_id = chain_id
        self.run_id = run_id
        self.connect_error = connect_error
        self.submit_handler = submit_handler
        self.started = False
        self.stopped = False
        self.forgotten_runs: list[str] = []
        self.submitted: list[tuple[str, SignRequest]] = []
        self.wait_timeouts: list[float] = []

    def page_url(self) -> str:
        return "http://127.0.0.1:5173/#token=test-token&port=8765"

    def start(self) -> None:
        self.started = True

    def wait_connected(self, timeout: float = 60) -> str:
        self.wait_timeouts.append(timeout)
        if self.connect_error is not None:
            raise self.connect_error
        return self.account

    def submit(self, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        self.submitted.append((node_id, sign_request))
        if self.submit_handler is not None:
            return self.submit_handler(node_id, sign_request)
        return {
            "id": f"{self.run_id}:{node_id}",
            "status": "success",
            "hash": "0x" + "ab" * 32,
            "receipt": {"status": "success", "blockNumber": "1", "gasUsed": "21000"},
            "signature": None,
            "error": None,
            "account": self.account,
        }

    def forget_run(self, run_id: str) -> None:
        self.forgotten_runs.append(run_id)

    def stop(self) -> None:
        self.stopped = True


def _make_eth_rpc(
    *,
    chain_id_hex: str = "0x7a69",
    eth_wei: int = 5 * 10**18,
    receipt_status: str = "0x1",
    account: str = ACCOUNT,
) -> tuple[FakeRpc, dict[str, dict[str, Any]]]:
    txs: dict[str, dict[str, Any]] = {}

    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return chain_id_hex
        if method == "eth_getBalance":
            return hex(eth_wei)
        if method == "eth_getTransactionByHash":
            return txs.get(params[0])
        if method == "eth_getTransactionReceipt":
            tx = txs.get(params[0])
            if tx is None:
                return None
            return {"status": receipt_status, "blockNumber": "0x1", "gasUsed": "0x5208"}
        raise AssertionError(f"unexpected RPC call: {method} {params!r}")

    return FakeRpc(handler), txs


def _make_submitter_recording_tx(
    txs: dict[str, dict[str, Any]],
    *,
    account: str = ACCOUNT,
    run_id: str = "run-test-1",
    chain_id: int = 31337,
) -> _FakeBridge:
    def on_submit(step_id: str, sr: SignRequest) -> dict[str, Any]:
        tx_hash = "0x" + "11" * 32
        assert sr.tx is not None
        txs[tx_hash] = {
            "from": account,
            "to": sr.tx["to"],
            "value": sr.tx["value"],
            "input": sr.tx["data"],
        }
        return {
            "id": f"{run_id}:{step_id}",
            "status": "success",
            "hash": tx_hash,
            "receipt": {"status": "success", "blockNumber": "1", "gasUsed": "21000"},
            "signature": None,
            "error": None,
            "account": account,
        }

    return _FakeBridge(account=account, chain_id=chain_id, run_id=run_id, submit_handler=on_submit)


def _write_valid_bundle(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    dag_p = tmp_path / "dag.yaml"
    dict_p = tmp_path / "dict.json"
    book_p = tmp_path / "address_book.json"
    policy_p = tmp_path / "policy.json"

    dag_p.write_text(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "check_registry(<name_1>)", parents: []}\n'
        '  - {id: n2, type: tool, call: "send(<output_1>, <amount_1>, <currency_1>)", parents: [n1]}\n',
        encoding="utf-8",
    )
    dict_p.write_text(
        json.dumps(
            [
                {"placeholder": "<name_1>", "value": "Alice", "origins": ["user"]},
                {"placeholder": "<amount_1>", "value": "0.1", "origins": ["user"]},
                {"placeholder": "<currency_1>", "value": "ETH", "origins": ["user"]},
            ]
        ),
        encoding="utf-8",
    )
    book_p.write_text(json.dumps({"Alice": ALICE}), encoding="utf-8")
    policy_p.write_text(
        json.dumps(
            {
                "caps": {"ETH": {"per_request": "1.0", "per_recipient": "1.0"}},
                "auto_approve_limit": {},
                "slippage_default_bps": 50,
                "slippage_max_bps": 100,
                "enabled_tools": None,
            }
        ),
        encoding="utf-8",
    )
    return dag_p, dict_p, book_p, policy_p


def test_bad_input_file_missing_and_malformed(tmp_path: Path) -> None:
    dag_p, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)

    missing = tmp_path / "missing.yaml"
    with pytest.raises(ModuleError) as exc:
        load_inputs(missing, dict_p, book_p, policy_p)
    assert exc.value.module == "runner"
    assert exc.value.code == "bad_input_file"
    assert "missing.yaml" in exc.value.message

    dag_p.write_text("nodes: []\n", encoding="utf-8")
    with pytest.raises(ModuleError) as exc:
        load_inputs(dag_p, dict_p, book_p, policy_p)
    assert exc.value.code == "bad_input_file"
    assert "dag.yaml" in exc.value.message

    dag_p, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)
    dict_p.write_text(json.dumps([{"placeholder": "<name_1>", "value": "Alice"}]), encoding="utf-8")
    with pytest.raises(ModuleError) as exc:
        load_inputs(dag_p, dict_p, book_p, policy_p)
    assert exc.value.code == "bad_input_file"
    assert "dict.json" in exc.value.message

    dag_p, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)
    dict_p.write_text(
        json.dumps(
            [
                {"placeholder": "<name_1>", "value": "Alice", "origins": ["user"]},
                {"placeholder": "<name_1>", "value": "Bob", "origins": ["user"]},
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ModuleError) as exc:
        load_inputs(dag_p, dict_p, book_p, policy_p)
    assert exc.value.code == "bad_input_file"
    assert "dict.json" in exc.value.message

    dag_p, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)
    book_p.write_text(json.dumps({"Alice": "not-an-address"}), encoding="utf-8")
    with pytest.raises(ModuleError) as exc:
        load_inputs(dag_p, dict_p, book_p, policy_p)
    assert exc.value.code == "bad_input_file"
    assert "address_book.json" in exc.value.message

    dag_p, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)
    book_p.write_text(json.dumps({"Alice": ALICE, "alice": ALICE}), encoding="utf-8")
    with pytest.raises(ModuleError) as exc:
        load_inputs(dag_p, dict_p, book_p, policy_p)
    assert exc.value.code == "bad_input_file"
    assert "address_book.json" in exc.value.message

    dag_p, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)
    policy_p.write_text(json.dumps({"slippage_max_bips": 100}), encoding="utf-8")
    with pytest.raises(ModuleError) as exc:
        load_inputs(dag_p, dict_p, book_p, policy_p)
    assert exc.value.code == "bad_input_file"
    assert "policy.json" in exc.value.message

    dag_p, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)
    policy_p.write_text(
        json.dumps({"caps": {"ETH": {"per_request": "-1", "per_recipient": "1"}}}),
        encoding="utf-8",
    )
    with pytest.raises(ModuleError) as exc:
        load_inputs(dag_p, dict_p, book_p, policy_p)
    assert exc.value.code == "bad_input_file"
    assert "policy.json" in exc.value.message


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8545",
        "http://localhost:8545",
        "http://[::1]:8545",
        "https://127.0.0.1:8545",
    ],
)
def test_validate_local_rpc_url_accepts_loopback(url: str) -> None:
    assert validate_local_rpc_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "https://eth.llamarpc.com",
        "http://192.168.1.10:8545",
        "http://127.0.0.2:8545",
        "ftp://127.0.0.1:8545",
        "http://user@127.0.0.1:8545",
        "127.0.0.1:8545",
        "",
    ],
)
def test_validate_local_rpc_url_rejects_non_local(url: str) -> None:
    with pytest.raises(ModuleError) as exc:
        validate_local_rpc_url(url)
    assert exc.value.module == "runner"
    assert exc.value.code == "rpc_not_local"


def test_unreachable_rpc_fails_closed() -> None:
    def failing_handler(method: str, params: list[Any]) -> Any:
        raise ModuleError("core.rpc", "rpc_unreachable", "connection refused")

    inputs = load_inputs(
        EXAMPLE_DIR / "dag.yaml",
        EXAMPLE_DIR / "dict.json",
        EXAMPLE_DIR / "address_book.json",
        EXAMPLE_DIR / "policy.json",
    )
    bridge = _FakeBridge()
    with pytest.raises(ModuleError) as exc:
        run_flow(
            inputs.nodes,
            inputs.dict_entries,
            inputs.address_book,
            inputs.policy,
            rpc=FakeRpc(failing_handler),
            bridge=bridge,
            read_line=lambda: "n",
            write_line=lambda _s: None,
        )
    assert exc.value.module == "runner"
    assert exc.value.code == "rpc_unreachable"
    assert bridge.started is False


def test_wallet_never_connects_stops_bridge() -> None:
    inputs = load_inputs(
        EXAMPLE_DIR / "dag.yaml",
        EXAMPLE_DIR / "dict.json",
        EXAMPLE_DIR / "address_book.json",
        EXAMPLE_DIR / "policy.json",
    )
    rpc, _ = _make_eth_rpc()
    bridge = _FakeBridge(
        connect_error=ModuleError("bridge", "not_connected", "no wallet page connected"),
    )
    out: list[str] = []
    with pytest.raises(ModuleError) as exc:
        run_flow(
            inputs.nodes,
            inputs.dict_entries,
            inputs.address_book,
            inputs.policy,
            rpc=rpc,
            bridge=bridge,
            read_line=lambda: "n",
            write_line=out.append,
            connect_timeout=12.0,
        )
    assert exc.value.module == "runner"
    assert exc.value.code == "wallet_not_connected"
    assert bridge.wait_timeouts == [12.0]
    assert bridge.stopped is True
    assert bridge.forgotten_runs == ["run-test-1"]
    joined = "\n".join(out)
    assert "http://127.0.0.1:5173/#token=test-token&port=8765" in joined
    assert "npm run dev" in joined


def test_chain_mismatch_shows_both_and_stops_bridge() -> None:
    inputs = load_inputs(
        EXAMPLE_DIR / "dag.yaml",
        EXAMPLE_DIR / "dict.json",
        EXAMPLE_DIR / "address_book.json",
        EXAMPLE_DIR / "policy.json",
    )
    rpc, _ = _make_eth_rpc(chain_id_hex="0x7a69")  # 31337
    bridge = _FakeBridge(chain_id=1)
    with pytest.raises(ModuleError) as exc:
        run_flow(
            inputs.nodes,
            inputs.dict_entries,
            inputs.address_book,
            inputs.policy,
            rpc=rpc,
            bridge=bridge,
            read_line=lambda: "n",
            write_line=lambda _s: None,
        )
    assert exc.value.module == "runner"
    assert exc.value.code == "chain_mismatch"
    assert "1" in exc.value.message
    assert "31337" in exc.value.message
    assert bridge.stopped is True
    assert bridge.forgotten_runs == ["run-test-1"]


@pytest.mark.parametrize(
    "answer",
    [
        "n",
        "no",
        "",
        "   ",
        "maybe",
        "yep",
        EOFError("eof"),
        KeyboardInterrupt(),
    ],
)
def test_deny_answer_cancels_and_submits_nothing(answer: Any) -> None:
    nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
    )
    dict_entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"web"}),
        DictEntry(placeholder="<amount_1>", value="0.1", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    policy = PolicyConfig(caps={"ETH": TokenCap(per_request="1", per_recipient="1")})
    rpc, txs = _make_eth_rpc()
    bridge = _make_submitter_recording_tx(txs)
    out: list[str] = []

    def reader() -> str:
        if isinstance(answer, BaseException):
            raise answer
        return str(answer)

    res = run_flow(
        nodes,
        dict_entries,
        {},
        policy,
        rpc=rpc,
        bridge=bridge,
        read_line=reader,
        write_line=out.append,
    )
    assert res.exit_code == 1
    assert res.report.cancelled is True
    assert res.report.status["n1"] == "denied"
    assert bridge.submitted == []
    assert bridge.stopped is True
    assert bridge.forgotten_runs == ["run-test-1"]
    joined = "\n".join(out)
    assert "[UNTRUSTED]" in joined
    assert "Approve? [y/N]" in joined
    assert "Authorises:" in joined
    assert "Sources:" in joined


@pytest.mark.parametrize("answer", ["y", "Y", "yes", " YES \n"])
def test_y_approves_submits_once_verifies_receipt_and_exits_zero(answer: str) -> None:
    inputs = load_inputs(
        EXAMPLE_DIR / "dag.yaml",
        EXAMPLE_DIR / "dict.json",
        EXAMPLE_DIR / "address_book.json",
        EXAMPLE_DIR / "policy.json",
    )
    rpc, txs = _make_eth_rpc()
    bridge = _make_submitter_recording_tx(txs)
    out: list[str] = []

    res = run_flow(
        inputs.nodes,
        inputs.dict_entries,
        inputs.address_book,
        inputs.policy,
        rpc=rpc,
        bridge=bridge,
        read_line=lambda: answer,
        write_line=out.append,
    )
    assert res.exit_code == 0
    assert res.report.cancelled is False
    assert res.report.status == {"n1": "ok", "n2": "ok"}
    assert len(bridge.submitted) == 1
    step_id, sr = bridge.submitted[0]
    assert step_id == "n2"
    assert sr.kind == "transaction"
    assert sr.tx is not None
    assert sr.tx["to"] == ALICE
    assert int(sr.tx["value"], 16) == 10**17
    assert bridge.stopped is True
    assert bridge.forgotten_runs == ["run-test-1"]

    joined = "\n".join(out)
    assert "0x" + "11" * 32 in joined
    assert "receipt_check=verified" in joined
    assert "Run Summary" in joined


def test_receipt_check_failure_returns_exit_one() -> None:
    inputs = load_inputs(
        EXAMPLE_DIR / "dag.yaml",
        EXAMPLE_DIR / "dict.json",
        EXAMPLE_DIR / "address_book.json",
        EXAMPLE_DIR / "policy.json",
    )
    rpc, txs = _make_eth_rpc(receipt_status="0x0")
    bridge = _make_submitter_recording_tx(txs)
    out: list[str] = []

    res = run_flow(
        inputs.nodes,
        inputs.dict_entries,
        inputs.address_book,
        inputs.policy,
        rpc=rpc,
        bridge=bridge,
        read_line=lambda: "y",
        write_line=out.append,
    )
    assert res.exit_code == 1
    assert res.report.cancelled is True
    assert res.report.cancel_reason == "reverted"
    assert res.report.status["n2"] == "failed"
    assert bridge.stopped is True
    joined = "\n".join(out)
    assert "policy.receipt" in joined
    assert "reverted" in joined


def test_ask_user_works_and_websearch_fails_closed() -> None:
    ask_nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "ask_user(\'Proceed?\')", parents: []}\n'
    )
    rpc, _ = _make_eth_rpc()
    bridge = _FakeBridge()
    res_ok = run_flow(
        ask_nodes,
        [],
        {},
        PolicyConfig(),
        rpc=rpc,
        bridge=bridge,
        read_line=lambda: "yes",
        write_line=lambda _s: None,
    )
    assert res_ok.exit_code == 0
    assert res_ok.report.outputs["n1"] == "yes"

    web_nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "websearch(\'ETH price?\', \'amount\')", parents: []}\n'
    )
    bridge2 = _FakeBridge()
    res_web = run_flow(
        web_nodes,
        [],
        {},
        PolicyConfig(),
        rpc=rpc,
        bridge=bridge2,
        read_line=lambda: "n",
        write_line=lambda _s: None,
    )
    assert res_web.exit_code == 1
    assert res_web.report.cancelled is True
    assert res_web.report.cancel_reason == "missing_context"


def test_auto_approved_prints_line() -> None:
    nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
    )
    dict_entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value="0.1", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    policy = PolicyConfig(
        caps={"ETH": TokenCap(per_request="1", per_recipient="1")},
        auto_approve_limit={"ETH": "0.5"},
    )
    rpc, txs = _make_eth_rpc()
    bridge = _make_submitter_recording_tx(txs)
    out: list[str] = []

    res = run_flow(
        nodes,
        dict_entries,
        {},
        policy,
        rpc=rpc,
        bridge=bridge,
        read_line=lambda: (_ for _ in ()).throw(AssertionError("approve should not prompt")),
        write_line=out.append,
    )
    assert res.exit_code == 0
    assert res.report.auto_approved == ["n1"]
    joined = "\n".join(out)
    assert "Auto-approved" in joined
    assert "[auto-approved]" in joined


def test_bridge_stopped_on_dag_error() -> None:
    bad_nodes = [Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[])]
    dict_entries = [DictEntry(placeholder="<name_1>", value="UnknownPerson", origins={"user"})]
    rpc, _ = _make_eth_rpc()
    bridge = _FakeBridge()

    with pytest.raises(ModuleError) as exc:
        run_flow(
            bad_nodes,
            dict_entries,
            {"Alice": ALICE},
            PolicyConfig(),
            rpc=rpc,
            bridge=bridge,
            read_line=lambda: "",
            write_line=lambda _s: None,
        )
    assert exc.value.code == "unknown_contact"
    assert bridge.stopped is True
    assert bridge.forgotten_runs == ["run-test-1"]


def test_branching_dag_with_stray_nodes_exits_zero() -> None:
    nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "get_bal(<currency_1>)", parents: []}\n'
        '  - {id: n2, type: cond, call: "math(<output_1> > 2)", parents: [n1]}\n'
        '  - {id: n3, type: cond, call: "math(<output_1> <= 2)", parents: [n1]}\n'
        '  - {id: n4, type: math, call: "math(<output_1> + 2)", parents: [n2, n1]}\n'
        '  - {id: n5, type: math, call: "math(<output_1> + 3)", parents: [n3, n1]}\n'
    )
    dict_entries = [DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"})]
    rpc, _ = _make_eth_rpc(eth_wei=5 * 10**18)
    bridge = _FakeBridge()

    res = run_flow(
        nodes,
        dict_entries,
        {},
        PolicyConfig(),
        rpc=rpc,
        bridge=bridge,
        read_line=lambda: "",
        write_line=lambda _s: None,
    )
    assert res.exit_code == 0
    assert res.report.status["n5"] == "stray"


def test_example_send_eth_loads_and_passes_static_checks() -> None:
    inputs = load_inputs(
        EXAMPLE_DIR / "dag.yaml",
        EXAMPLE_DIR / "dict.json",
        EXAMPLE_DIR / "address_book.json",
        EXAMPLE_DIR / "policy.json",
    )
    assert inputs.address_book == {
        "Alice": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8",
        "Bob": "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC",
        "Carol": "0x90F79bf6EB2c4f870365E785982E1f101E93b906",
    }
    check_dag(inputs.nodes, inputs.dict_entries, enabled_tools=inputs.policy.enabled_tools)


def test_cli_main_returns_one_on_bad_input_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)
    code = cli_main(
        [
            "--dag",
            str(tmp_path / "missing.yaml"),
            "--dict",
            str(dict_p),
            "--address-book",
            str(book_p),
            "--policy",
            str(policy_p),
        ]
    )
    assert code == 1
    captured = capsys.readouterr()
    assert "[runner] bad_input_file" in captured.err


def test_attachments_file_loaded_and_passed_to_tool_context_and_check_dag(tmp_path: Path) -> None:
    dag_p, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)
    att_p = tmp_path / "attachments.json"
    att_p.write_text(json.dumps({"<doc_1>": f"Pay {ALICE} 0.25 ETH"}), encoding="utf-8")

    no_att = load_inputs(dag_p, dict_p, book_p, policy_p)
    assert no_att.attachments == {}

    with_att = load_inputs(dag_p, dict_p, book_p, policy_p, attachments_path=att_p)
    assert with_att.attachments == {"<doc_1>": f"Pay {ALICE} 0.25 ETH"}

    # Bad attachments file rejected with bad_input_file.
    bad_att = tmp_path / "bad_attachments.json"
    bad_att.write_text(json.dumps({"<doc_1>": 123}), encoding="utf-8")
    with pytest.raises(ModuleError) as bad_exc:
        load_inputs(dag_p, dict_p, book_p, policy_p, attachments_path=bad_att)
    assert bad_exc.value.module == "runner" and bad_exc.value.code == "bad_input_file"

    # doc_search DAG executes cleanly with injected extract and passed attachments.
    nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "doc_search(<doc_1>, \\"address\\", \\"payee\\")", parents: []}\n'
    )
    rpc, _ = _make_eth_rpc()
    bridge = _FakeBridge()

    def fake_extract(text: str, qtype: str, desc: str) -> str:
        assert "Pay " in text and qtype == "address"
        return ALICE

    res = run_flow(
        nodes,
        [],
        {},
        PolicyConfig(),
        rpc=rpc,
        bridge=bridge,
        attachments=with_att.attachments,
        extract=fake_extract,
        read_line=lambda: "",
        write_line=lambda _s: None,
    )
    assert res.exit_code == 0
    assert res.report.outputs["n1"] == ALICE


def test_doc_search_without_extract_fails_missing_context(tmp_path: Path) -> None:
    nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "doc_search(<doc_1>, \\"amount\\", \\"total\\")", parents: []}\n'
    )
    rpc, _ = _make_eth_rpc()
    bridge = _FakeBridge()

    res = run_flow(
        nodes,
        [],
        {},
        PolicyConfig(),
        rpc=rpc,
        bridge=bridge,
        attachments={"<doc_1>": "Total: 1.5 ETH"},
        read_line=lambda: "",
        write_line=lambda _s: None,
    )
    assert res.exit_code == 1
    assert res.report.errors
    assert res.report.errors[0]["code"] == "missing_context"


def test_fix4a_runner_marks_expired_permit2_allowance() -> None:
    nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "get_permit2_allowance(<currency_1>, \'me\', \'uniswap\')", parents: []}\n'
    )
    entries = [DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"})]

    def rpc_handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return "0x7a69"
        if method == "eth_call":
            return "0x" + enc_uint(5_000_000) + enc_uint(1) + enc_uint(2)
        raise AssertionError(f"unexpected {method}")

    from access_layer.core.abi import enc_uint

    out: list[str] = []
    res = run_flow(
        nodes,
        entries,
        {},
        PolicyConfig(),
        rpc=FakeRpc(rpc_handler),
        bridge=_FakeBridge(),
        read_line=lambda: "",
        write_line=out.append,
    )
    assert res.exit_code == 0
    assert any("output=Decimal('5') (expired)" in line for line in out), chr(10).join(out)



def test_fix5a_runner_shows_display_marker_as_final_output() -> None:
    nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "get_permit2_expiry_time(<currency_1>, \'me\', \'uniswap\', \'yes\')", parents: []}\n'
    )
    entries = [DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"})]

    def rpc_handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return "0x7a69"
        if method == "eth_call":
            return "0x" + enc_uint(5_000_000) + enc_uint(2_000_000_000) + enc_uint(2)
        raise AssertionError(f"unexpected {method}")

    from access_layer.core.abi import enc_uint

    out: list[str] = []
    res = run_flow(
        nodes,
        entries,
        {},
        PolicyConfig(),
        rpc=FakeRpc(rpc_handler),
        bridge=_FakeBridge(),
        read_line=lambda: "",
        write_line=out.append,
    )
    assert res.exit_code == 0
    assert any(line.startswith("n1 | get_permit2_expiry_time | ok | output='<:days_until:") for line in out), "\n".join(out)


def test_fix10_load_policy_file_max_permit_deadline_seconds(tmp_path: Path) -> None:
    dag_p, dict_p, book_p, policy_p = _write_valid_bundle(tmp_path)

    # Default when omitted is 86400
    loaded_default = load_inputs(dag_p, dict_p, book_p, policy_p)
    assert loaded_default.policy.max_permit_deadline_seconds == 2**47

    # Valid explicit values in 60..31536000
    for val in (60, 86400, 259200, 31536000):
        policy_p.write_text(json.dumps({"max_permit_deadline_seconds": val}), encoding="utf-8")
        loaded = load_inputs(dag_p, dict_p, book_p, policy_p)
        assert loaded.policy.max_permit_deadline_seconds == 2**47  # no user-facing limit (4 Dec 2026)

    # Out-of-range and non-integer values fail with bad_input_file
    for bad in (59, 0, -5, 2**47 + 1, True, False, 86400.5, "86400", None):
        policy_p.write_text(json.dumps({"max_permit_deadline_seconds": bad}), encoding="utf-8")
        with pytest.raises(ModuleError) as exc:
            load_inputs(dag_p, dict_p, book_p, policy_p)
        assert exc.value.module == "runner"
        assert exc.value.code == "bad_input_file"
