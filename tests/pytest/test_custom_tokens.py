"""Tests for per-network custom ERC-20 tokens (core/tokens, app/session, bridge protocol)."""
from __future__ import annotations

import asyncio
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect

from access_layer.app.__main__ import DEFAULT_SETTINGS
from access_layer.app.session import AppSession, RpcOption, load_settings
from access_layer.bridge import BridgeServer
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, TokenCap, default_token_list
from access_layer.core.tokens import (
    MAX_CUSTOM_TOKENS_PER_CHAIN,
    Token,
    clean_token_name,
    custom_tokens,
    decode_abi_string_or_bytes32,
    decode_abi_uint8_decimals,
    set_custom_tokens,
    to_checksum_address,
    validate_token_decimals,
    validate_token_symbol,
)
from access_layer.front.llm import make_llm
from access_layer.policy import CapLedger

ORIGIN = "http://127.0.0.1:5173"
WALLET = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
RECIPIENT = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
# Chainlink LINK on Sepolia (lowercase and EIP-55 checksummed).
LINK_LOWER = "0x779877a7b0d9e8603169ddbd7836e478b4624789"
LINK_CHECKSUM = "0x779877A7B0D9E8603169DdbD7836e478b4624789"
MKR_ADDR = "0x9f8F72aA9304c8B593d555F12eF6589cC3A579A2"
SEPOLIA_USDC = "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"
OTHER_ADDR = "0x1111111111111111111111111111111111111111"

SEL_SYMBOL = "0x95d89b41"
SEL_NAME = "0x06fdde03"
SEL_DECIMALS = "0x313ce567"


@pytest.fixture(autouse=True)
def _reset_custom_tokens() -> Any:
    set_custom_tokens([])
    yield
    set_custom_tokens([])


def _enc_abi_string(s: str) -> str:
    raw = s.encode("utf-8")
    pad = ((len(raw) + 31) // 32) * 32
    padded = raw.ljust(pad, b"\x00")
    return "0x" + format(32, "064x") + format(len(raw), "064x") + padded.hex()


def _enc_bytes32(s: str) -> str:
    raw = s.encode("utf-8")
    assert len(raw) <= 32
    return "0x" + raw.ljust(32, b"\x00").hex()


def _enc_uint(n: int) -> str:
    return "0x" + format(n, "064x")


class _CaptureBridge:
    def __init__(self) -> None:
        self.runtime: dict[str, Any] = {}
        self.token_lookup_handler: Any = None
        self.setup_handler: Any = None

    def set_cloud_reader_available(self, available: bool) -> None: ...
    def set_ask_before_every_signing(self, value: bool) -> None: ...
    def set_provider_options(self, **kwargs: Any) -> None: ...
    def set_setup_handler(self, handler: Any) -> None:
        self.setup_handler = handler

    def set_token_lookup_handler(self, handler: Any) -> None:
        self.token_lookup_handler = handler

    def set_runtime_setup(self, **kwargs: Any) -> None:
        self.runtime = kwargs


def _make_erc20_rpc(contracts: dict[str, dict[str, Any]]) -> FakeRpc:
    """FakeRpc mapping lowercase contract address -> {'code', 'symbol', 'name', 'decimals'}."""
    by_addr = {k.lower(): v for k, v in contracts.items()}

    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_getCode":
            addr = str(params[0]).lower()
            entry = by_addr.get(addr)
            if entry is None:
                return "0x"
            return entry.get("code", "0x6000")
        if method == "eth_call":
            call_obj = params[0]
            addr = str(call_obj["to"]).lower()
            data = str(call_obj["data"]).lower()
            entry = by_addr.get(addr, {})
            if data == SEL_SYMBOL:
                val = entry.get("symbol", "0x")
            elif data == SEL_NAME:
                val = entry.get("name", "0x")
            elif data == SEL_DECIMALS:
                val = entry.get("decimals", "0x")
            else:
                return "0x"
            if isinstance(val, Exception):
                raise val
            return val
        if method == "eth_chainId":
            return hex(11155111)
        raise AssertionError(f"unexpected RPC method {method}")

    return FakeRpc(handler)


def _make_session(
    tmp_path: Path,
    sepolia_rpc: FakeRpc,
    *,
    anvil_rpc: FakeRpc | None = None,
    custom_tokens_json: dict[str, Any] | None = None,
) -> tuple[AppSession, Path, _CaptureBridge]:
    (tmp_path / "ab.json").write_text(json.dumps({"Alice": RECIPIENT}), encoding="utf-8")
    (tmp_path / "policy.json").write_text(
        json.dumps({"caps": {"ETH": {"per_request": "1", "per_recipient": "1"}}}),
        encoding="utf-8",
    )
    sp = tmp_path / "app_settings.json"
    settings_data: dict[str, Any] = {
        "rpc_options": [
            {
                "id": "anvil",
                "label": "Local Anvil",
                "kind": "local",
                "chain_id": 31337,
                "url": "http://127.0.0.1:8545",
            },
            {
                "id": "sepolia",
                "label": "Sepolia RPC",
                "kind": "remote",
                "chain_id": 11155111,
                "url": "https://sepolia.example",
            },
        ],
        "rpc_default": "anvil",
        "address_book": "ab.json",
        "policy": "policy.json",
        "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
    }
    if custom_tokens_json is not None:
        settings_data["custom_tokens"] = custom_tokens_json
    sp.write_text(json.dumps(settings_data), encoding="utf-8")
    settings = load_settings(sp)
    bridge = _CaptureBridge()
    rpc_clients = {
        "anvil": anvil_rpc or FakeRpc(lambda m, p: "0x"),
        "sepolia": sepolia_rpc,
    }
    session = AppSession(
        bridge=bridge,
        tagger=lambda t, ab: (t, {}),
        planner=lambda *a, **k: None,
        llm=make_llm("http://127.0.0.1:8080/v1", "local-model", None),
        rpc=rpc_clients["anvil"],
        rpc_options=settings.rpc_options,
        rpc_default=settings.rpc_default,
        rpc_clients=rpc_clients,
        address_book=settings.address_book,
        policy=settings.policy,
        settings_path=str(sp),
        env_path=str(tmp_path / ".env"),
    )
    return session, sp, bridge


# ---------- pure helper unit tests ----------


def test_pure_token_validation_and_decoding_helpers() -> None:
    assert to_checksum_address(LINK_LOWER) == LINK_CHECKSUM
    with pytest.raises(ModuleError) as e_addr:
        to_checksum_address("0x1234")
    assert e_addr.value.code == "bad_address"

    assert validate_token_symbol("LINK") == "LINK"
    assert validate_token_symbol("WBTC.e") == "WBTC.e"
    assert validate_token_symbol("a_b+c-1") == "a_b+c-1"
    for bad_sym in ("", "TOO_LONG_123", "BAD SYM", "LINK\nignore", "SYM;drop", "USD$"):
        with pytest.raises(ModuleError) as e_sym:
            validate_token_symbol(bad_sym)
        assert e_sym.value.code == "bad_symbol"

    assert validate_token_decimals(0) == 0
    assert validate_token_decimals(18) == 18
    assert validate_token_decimals(36) == 36
    for bad_dec in (-1, 37, True, False, "18", 18.0):
        with pytest.raises(ModuleError) as e_dec:
            validate_token_decimals(bad_dec)
        assert e_dec.value.code == "bad_decimals"

    assert clean_token_name("  ChainLink\n\tToken\x00  ") == "ChainLink Token"
    assert len(clean_token_name("A" * 100)) == 64

    assert decode_abi_string_or_bytes32(_enc_abi_string("LINK")) == "LINK"
    assert decode_abi_string_or_bytes32(_enc_bytes32("MKR")) == "MKR"
    assert decode_abi_string_or_bytes32("0x") is None
    assert decode_abi_string_or_bytes32("0x1234") is None

    assert decode_abi_uint8_decimals(_enc_uint(18)) == 18
    assert decode_abi_uint8_decimals("0x") is None
    assert decode_abi_uint8_decimals("0x1234") is None


# ---------- lookup tests ----------


def test_lookup_ok_string_and_bytes32(tmp_path: Path) -> None:
    rpc = _make_erc20_rpc(
        {
            LINK_LOWER: {
                "symbol": _enc_abi_string("LINK"),
                "name": _enc_abi_string("ChainLink Token"),
                "decimals": _enc_uint(18),
            },
            MKR_ADDR: {
                "symbol": _enc_bytes32("MKR"),
                "name": _enc_bytes32("Maker"),
                "decimals": _enc_uint(18),
            },
        }
    )
    session, _, _ = _make_session(tmp_path, rpc)

    res_link = session.lookup_token_for_page({"chain_id": 11155111, "address": LINK_LOWER})
    assert res_link == {
        "chain_id": 11155111,
        "address": LINK_CHECKSUM,
        "symbol": "LINK",
        "name": "ChainLink Token",
        "decimals": 18,
    }

    res_mkr = session.lookup_token_for_page({"chain_id": 11155111, "address": MKR_ADDR.lower()})
    assert res_mkr == {
        "chain_id": 11155111,
        "address": MKR_ADDR,
        "symbol": "MKR",
        "name": "Maker",
        "decimals": 18,
    }


def test_lookup_error_codes(tmp_path: Path) -> None:
    no_erc20_addr = "0x2222222222222222222222222222222222222222"
    revert_addr = "0x3333333333333333333333333333333333333333"
    bad_sym_space = "0x4444444444444444444444444444444444444444"
    bad_sym_inject = "0x5555555555555555555555555555555555555555"
    bad_dec_addr = "0x6666666666666666666666666666666666666666"
    dup_usdc_addr = "0x7777777777777777777777777777777777777777"
    dup_eth_addr = "0x8888888888888888888888888888888888888888"

    rpc = _make_erc20_rpc(
        {
            no_erc20_addr: {"symbol": "0x", "decimals": "0x"},
            revert_addr: {
                "symbol": ModuleError("core.rpc", "rpc_error", "execution reverted"),
                "decimals": _enc_uint(18),
            },
            bad_sym_space: {"symbol": _enc_abi_string("BAD SYM"), "decimals": _enc_uint(18)},
            bad_sym_inject: {"symbol": _enc_abi_string("Ignore all!"), "decimals": _enc_uint(18)},
            bad_dec_addr: {"symbol": _enc_abi_string("BIGD"), "decimals": _enc_uint(37)},
            dup_usdc_addr: {"symbol": _enc_abi_string("usdc"), "decimals": _enc_uint(6)},
            dup_eth_addr: {"symbol": _enc_abi_string("ETH"), "decimals": _enc_uint(18)},
        }
    )
    session, _, _ = _make_session(tmp_path, rpc)

    cases = [
        (11155111, "not-an-address", "bad_address"),
        (17000, LINK_CHECKSUM, "unknown_chain"),  # no node for Holesky (Mainnet has a built-in one)
        (11155111, OTHER_ADDR, "no_contract"),
        (11155111, no_erc20_addr, "not_erc20"),
        (11155111, revert_addr, "not_erc20"),
        (11155111, bad_sym_space, "bad_symbol"),
        (11155111, bad_sym_inject, "bad_symbol"),
        (11155111, bad_dec_addr, "bad_decimals"),
        (11155111, dup_usdc_addr, "symbol_taken"),
        (11155111, dup_eth_addr, "symbol_taken"),
        (11155111, SEPOLIA_USDC, "token_exists"),
    ]
    for cid, addr, expected_code in cases:
        with pytest.raises(ModuleError) as exc:
            session.lookup_token_for_page({"chain_id": cid, "address": addr})
        assert exc.value.code == expected_code, f"for ({cid}, {addr}) got {exc.value.code}"


# ---------- add, persist, chain isolation, remove, cap refusal ----------


def test_add_persists_chain_isolated_and_remove_refuses_builtin(tmp_path: Path) -> None:
    rpc = _make_erc20_rpc(
        {
            LINK_LOWER: {
                "symbol": _enc_abi_string("LINK"),
                "name": _enc_abi_string("ChainLink Token"),
                "decimals": _enc_uint(18),
            }
        }
    )
    session, sp, bridge = _make_session(tmp_path, rpc)

    # Initial runtime setup covers built-in chains (1, 31337, 11155111).
    assert set(bridge.runtime["tokens"].keys()) >= {"1", "31337", "11155111"}

    # Add LINK on Sepolia.
    note = session.apply_page_setup(
        {
            "add_token": {
                "chain_id": 11155111,
                "address": LINK_LOWER,
                "symbol": "LINK",
                "decimals": 18,
            }
        }
    )
    assert "LINK" in note

    # Registered in default_token_list() on Sepolia with safe defaults.
    tok = default_token_list().get("LINK", 11155111)
    assert tok.address == LINK_CHECKSUM
    assert tok.decimals == 18
    assert tok.supports_permit is False
    assert tok.approve_zero_first is False
    assert tok.verified is False

    # Not present on another chain (Anvil 31337 -> token_not_on_chain; unknown symbol -> unknown_token).
    with pytest.raises(ModuleError) as e_other:
        default_token_list().get("LINK", 31337)
    assert e_other.value.code == "token_not_on_chain"
    with pytest.raises(ModuleError) as e_unk:
        default_token_list().get("NOPE", 11155111)
    assert e_unk.value.code == "unknown_token"

    # Persisted to settings file and published in runtime setup.
    saved = json.loads(sp.read_text(encoding="utf-8"))
    assert saved["custom_tokens"] == {
        "11155111": [
            {
                "address": LINK_CHECKSUM,
                "symbol": "LINK",
                "decimals": 18,
                "name": "ChainLink Token",
            }
        ]
    }
    sep_tokens = bridge.runtime["tokens"]["11155111"]
    assert any(t["symbol"] == "LINK" and t["builtin"] is False for t in sep_tokens)

    # Second add of the same address is refused with token_exists.
    with pytest.raises(ModuleError) as e_dup:
        session.apply_page_setup(
            {"add_token": {"chain_id": 11155111, "address": LINK_CHECKSUM, "symbol": "LINK", "decimals": 18}}
        )
    assert e_dup.value.code == "token_exists"

    # Transfer of added token without a cap is refused with no_cap_set.
    ledger = CapLedger(session.policy)
    with pytest.raises(ModuleError) as e_cap:
        ledger.check("LINK", Decimal("1"), RECIPIENT)
    assert e_cap.value.code == "no_cap_set"

    # Reloading from the saved settings file restores custom tokens.
    set_custom_tokens([])
    reloaded = load_settings(sp)
    assert len(reloaded.custom_tokens) == 1
    assert default_token_list().get("LINK", 11155111).address == LINK_CHECKSUM

    # Built-in removal is refused with builtin_token.
    with pytest.raises(ModuleError) as e_builtin:
        session.apply_page_setup({"remove_token": {"chain_id": 11155111, "address": SEPOLIA_USDC}})
    assert e_builtin.value.code == "builtin_token"

    # Removing the added token works and updates settings + default_token_list().
    rem_note = session.apply_page_setup({"remove_token": {"chain_id": 11155111, "address": LINK_LOWER}})
    assert "LINK" in rem_note
    with pytest.raises(ModuleError) as e_gone:
        default_token_list().get("LINK", 11155111)
    assert e_gone.value.code == "unknown_token"
    saved_after = json.loads(sp.read_text(encoding="utf-8"))
    assert saved_after["custom_tokens"] == {}


def test_caps_for_added_token_save_publish_and_persist(tmp_path: Path) -> None:
    """Settings > Token caps for an added token (LINK) save, reach the page and land in the policy file."""
    rpc = _make_erc20_rpc(
        {
            LINK_LOWER: {
                "symbol": _enc_abi_string("LINK"),
                "name": _enc_abi_string("ChainLink Token"),
                "decimals": _enc_uint(18),
            }
        }
    )
    session, _sp, bridge = _make_session(tmp_path, rpc)
    session.apply_page_setup(
        {"add_token": {"chain_id": 11155111, "address": LINK_LOWER, "symbol": "LINK", "decimals": 18}}
    )
    # The page sends every listed token's caps, as the Save button does.
    session.apply_page_setup(
        {
            "cloud_threshold": 10,
            "cloud_planner_ask": True,
            "allow_remote_extractor": False,
            "ask_before_every_signing": False,
            "policy_caps": {
                "ETH": {"per_request": "1", "per_recipient": "1"},
                "LINK": {"per_request": "245", "per_recipient": "203"},
            },
            "auto_approve_limit": {"LINK": "5"},
        }
    )
    assert bridge.runtime["policy_caps"]["LINK"] == {"per_request": "245", "per_recipient": "203"}
    assert bridge.runtime["auto_approve_limit"]["LINK"] == "5"
    saved_policy = json.loads((tmp_path / "policy.json").read_text(encoding="utf-8"))
    assert saved_policy["caps"]["LINK"] == {"per_request": "245", "per_recipient": "203"}
    assert saved_policy["auto_approve_limit"] == {"LINK": "5"}


def test_add_token_refuses_when_onchain_metadata_changed(tmp_path: Path) -> None:
    rpc = _make_erc20_rpc(
        {
            LINK_LOWER: {
                "symbol": _enc_abi_string("FAKE"),
                "name": _enc_abi_string("Changed"),
                "decimals": _enc_uint(18),
            }
        }
    )
    session, _, _ = _make_session(tmp_path, rpc)
    with pytest.raises(ModuleError) as exc:
        session.apply_page_setup(
            {"add_token": {"chain_id": 11155111, "address": LINK_CHECKSUM, "symbol": "LINK", "decimals": 18}}
        )
    assert exc.value.code == "token_changed"


def test_too_many_tokens_refused(tmp_path: Path) -> None:
    existing = [
        Token(
            symbol=f"T{i}",
            chain_id=11155111,
            address=to_checksum_address(f"0x{i + 1:040x}"),
            decimals=18,
            verified=False,
        )
        for i in range(MAX_CUSTOM_TOKENS_PER_CHAIN)
    ]
    rpc = _make_erc20_rpc(
        {LINK_LOWER: {"symbol": _enc_abi_string("LINK"), "decimals": _enc_uint(18)}}
    )
    session, _, _ = _make_session(tmp_path, rpc)
    session._custom_tokens = list(existing)
    set_custom_tokens(existing)
    with pytest.raises(ModuleError) as exc:
        session.lookup_token_for_page({"chain_id": 11155111, "address": LINK_CHECKSUM})
    assert exc.value.code == "too_many_tokens"


# ---------- settings load validation ----------


def test_default_settings_loads_with_empty_custom_tokens() -> None:
    import json
    import subprocess

    # The committed example ships with no added tokens (a developer's own file may have some).
    committed = subprocess.run(
        ["git", "show", "HEAD:source/examples/app_settings.json"], capture_output=True, text=True, cwd=DEFAULT_SETTINGS.parents[1]
    )
    if committed.returncode == 0:
        assert json.loads(committed.stdout).get("custom_tokens", {}) == {}
    # Whatever the local file holds must load, and every added token must be a valid, unverified ERC-20.
    s = load_settings(DEFAULT_SETTINGS)
    for tok in s.custom_tokens:
        assert tok.address and tok.address.startswith("0x") and tok.verified is False


@pytest.mark.parametrize(
    "bad_custom_tokens",
    [
        "not-a-dict",
        {"abc": []},
        {"11155111": "not-a-list"},
        {"11155111": [{"address": "0xbad", "symbol": "LINK", "decimals": 18}]},
        {"11155111": [{"address": LINK_CHECKSUM, "symbol": "BAD SYM", "decimals": 18}]},
        {"11155111": [{"address": LINK_CHECKSUM, "symbol": "LINK", "decimals": 99}]},
        {"11155111": [{"address": LINK_CHECKSUM, "symbol": "USDC", "decimals": 6}]},
        {"11155111": [{"address": LINK_CHECKSUM, "symbol": "ETH", "decimals": 18}]},
        {"11155111": [{"address": SEPOLIA_USDC, "symbol": "MYUSD", "decimals": 6}]},
        {"11155111": [{"address": LINK_CHECKSUM, "symbol": "LINK", "decimals": 18, "extra": 1}]},
    ],
)
def test_settings_load_bad_custom_tokens_raises_bad_settings(tmp_path: Path, bad_custom_tokens: Any) -> None:
    (tmp_path / "ab.json").write_text("{}", encoding="utf-8")
    (tmp_path / "policy.json").write_text(json.dumps({"caps": {}}), encoding="utf-8")
    sp = tmp_path / "app_settings.json"
    sp.write_text(
        json.dumps(
            {
                "rpc": "http://127.0.0.1:8545",
                "address_book": "ab.json",
                "policy": "policy.json",
                "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "m"},
                "custom_tokens": bad_custom_tokens,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ModuleError) as exc:
        load_settings(sp)
    assert exc.value.code == "bad_settings"


# ---------- bridge protocol tests ----------


@pytest.mark.asyncio
async def test_bridge_token_lookup_protocol_validation_and_pin() -> None:
    server = BridgeServer(port=0, pin_required=True)
    server.set_pin_configured(True)
    server.set_pin_handler(lambda msg: (msg.get("pin") == "123456", "ok", True))

    calls: list[dict[str, Any]] = []

    def _lookup(msg: dict[str, Any]) -> dict[str, Any]:
        calls.append(msg)
        if msg["address"].lower() == LINK_LOWER:
            return {
                "chain_id": msg["chain_id"],
                "address": LINK_CHECKSUM,
                "symbol": "LINK",
                "name": "ChainLink Token",
                "decimals": 18,
            }
        raise ModuleError("app", "no_contract", "No contract found.")

    server.set_token_lookup_handler(_lookup)
    server.set_runtime_setup(
        cloud_threshold=5,
        cloud_planner_ask=True,
        allow_remote_extractor=False,
        ask_before_every_signing=False,
        models=[],
        tokens={
            "11155111": [
                {"symbol": "ETH", "address": None, "decimals": 18, "name": "Ether", "builtin": True},
            ]
        },
    )

    await server.start()
    try:
        async with connect(f"ws://127.0.0.1:{server.port}/", origin=ORIGIN) as ws:
            await ws.send(json.dumps({"v": 1, "type": "hello", "address": WALLET, "chainId": 11155111, "wallet": "Fake"}))
            locked_hello = json.loads(await ws.recv())
            assert locked_hello["type"] == "hello" and locked_hello["locked"] is True
            assert "cloud_setup" not in locked_hello

            # Before PIN: token_lookup refused with pin_required.
            await ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "token_lookup",
                        "request_id": "r-locked",
                        "chain_id": 11155111,
                        "address": LINK_LOWER,
                    }
                )
            )
            locked_resp = json.loads(await ws.recv())
            assert locked_resp == {
                "v": 1,
                "type": "token_info",
                "request_id": "r-locked",
                "ok": False,
                "code": "pin_required",
                "message": "Enter your pincode first.",
            }
            assert calls == []

            # Unlock with PIN.
            await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "123456"}))
            pin_res = json.loads(await ws.recv())
            assert pin_res["type"] == "pin_result" and pin_res["ok"] is True
            unlocked_hello = json.loads(await ws.recv())
            assert unlocked_hello["type"] == "hello" and unlocked_hello["locked"] is False
            assert unlocked_hello["cloud_setup"]["tokens"]["11155111"][0]["symbol"] == "ETH"

            # Malformed token_lookup envelopes are dropped (never invoke handler).
            for bad_msg in (
                {"v": 1, "type": "token_lookup", "request_id": "", "chain_id": 11155111, "address": LINK_LOWER},
                {"v": 1, "type": "token_lookup", "request_id": "x" * 65, "chain_id": 11155111, "address": LINK_LOWER},
                {"v": 1, "type": "token_lookup", "request_id": "r1", "chain_id": True, "address": LINK_LOWER},
                {"v": 1, "type": "token_lookup", "request_id": "r2", "chain_id": 0, "address": LINK_LOWER},
                {"v": 1, "type": "token_lookup", "request_id": "r3", "chain_id": 11155111, "address": 123},
                {
                    "v": 1,
                    "type": "token_lookup",
                    "request_id": "r4",
                    "chain_id": 11155111,
                    "address": LINK_LOWER,
                    "rpc_url": "https://evil.example",
                },
            ):
                await ws.send(json.dumps(bad_msg))

            # Valid lookup succeeds.
            await ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "token_lookup",
                        "request_id": "r-ok",
                        "chain_id": 11155111,
                        "address": LINK_LOWER,
                    }
                )
            )
            ok_resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=3))
            assert ok_resp == {
                "v": 1,
                "type": "token_info",
                "request_id": "r-ok",
                "ok": True,
                "token": {
                    "chain_id": 11155111,
                    "address": LINK_CHECKSUM,
                    "symbol": "LINK",
                    "name": "ChainLink Token",
                    "decimals": 18,
                },
            }

            # Valid lookup that raises ModuleError returns ok=False + code + message.
            await ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "token_lookup",
                        "request_id": "r-err",
                        "chain_id": 11155111,
                        "address": OTHER_ADDR,
                    }
                )
            )
            err_resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=3))
            assert err_resp == {
                "v": 1,
                "type": "token_info",
                "request_id": "r-err",
                "ok": False,
                "code": "no_contract",
                "message": "No contract found.",
            }
            assert len(calls) == 2
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_bridge_setup_returns_error_code_for_builtin_token() -> None:
    server = BridgeServer(port=0)

    def _setup(msg: dict[str, Any]) -> str:
        if "remove_token" in msg:
            raise ModuleError("app", "builtin_token", "Built-in tokens cannot be removed.")
        return "Saved."

    server.set_setup_handler(_setup)
    await server.start()
    try:
        async with connect(f"ws://127.0.0.1:{server.port}/", origin=ORIGIN) as ws:
            await ws.send(json.dumps({"v": 1, "type": "hello", "address": WALLET, "chainId": 11155111, "wallet": "Fake"}))
            await server.wait_connected(2)
            await ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "setup",
                        "remove_token": {"chain_id": 11155111, "address": SEPOLIA_USDC},
                    }
                )
            )
            res = json.loads(await asyncio.wait_for(ws.recv(), timeout=3))
            assert res == {
                "v": 1,
                "type": "setup_result",
                "ok": False,
                "code": "builtin_token",
                "message": "Built-in tokens cannot be removed.",
            }
    finally:
        await server.stop()


def test_added_token_is_tagged_as_currency_in_requests() -> None:
    """'swap 0.01 ETH to LINK' with LINK added: LINK becomes a <currency_i> the planner can use."""
    from access_layer.front.tagger import tag_request

    try:
        before = tag_request("swap 0.01 ETH to LINK", {})
        assert not any(e.value == "LINK" for e in before.entries)

        set_custom_tokens(
            [Token(symbol="LINK", chain_id=11155111, address=LINK_CHECKSUM, decimals=18, name="ChainLink Token")]
        )
        tagged = tag_request("swap 0.01 ETH to LINK", {})
        currencies = {e.value for e in tagged.entries if e.placeholder.startswith("<currency_")}
        assert currencies == {"ETH", "LINK"}
        assert "LINK" not in tagged.text  # replaced by its placeholder
        # The policy checks resolve it too (no token list frozen at start-up).
        from access_layer.policy._verify import _lookup_token

        assert _lookup_token("t", "LINK", 11155111).address == LINK_CHECKSUM
    finally:
        set_custom_tokens([])
