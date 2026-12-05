"""Unit tests for WP0 shared contracts (core.contracts, core.policy_config, dag.models)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from access_layer.core import (
    ArgSpec,
    ModuleError,
    PolicyConfig,
    SignRequest,
    Token,
    TokenCap,
    ToolContext,
    ToolResult,
    ToolSpec,
    default_token_list,
)
from access_layer.dag import DictEntry


def test_tool_spec_optional_ordering_valid():
    ToolSpec(name="t0", description="", exec_class="read", args=[])
    ToolSpec(
        name="t1",
        description="",
        exec_class="read",
        args=[ArgSpec(name="a", accepted=["currency"])],
    )
    ToolSpec(
        name="t2",
        description="",
        exec_class="read",
        args=[
            ArgSpec(name="a", accepted=["currency"]),
            ArgSpec(name="b", accepted=["amount"], optional=True),
        ],
    )
    ToolSpec(
        name="t3",
        description="",
        exec_class="read",
        args=[
            ArgSpec(name="a", accepted=["currency"], optional=True),
            ArgSpec(name="b", accepted=["amount"], optional=True),
        ],
    )


@pytest.mark.parametrize(
    "args",
    [
        [
            ArgSpec(name="a", accepted=["currency"], optional=True),
            ArgSpec(name="b", accepted=["amount"]),
        ],
        [
            ArgSpec(name="a", accepted=["currency"]),
            ArgSpec(name="b", accepted=["amount"], optional=True),
            ArgSpec(name="c", accepted=["name"]),
        ],
    ],
)
def test_tool_spec_optional_ordering_invalid(args):
    with pytest.raises(ModuleError) as exc:
        ToolSpec(name="bad", description="", exec_class="read", args=args)
    assert exc.value.module == "core.contracts"
    assert exc.value.code == "bad_spec"


def test_policy_config_defaults_and_uppercasing():
    default_cfg = PolicyConfig()
    assert default_cfg.caps == {}
    assert default_cfg.auto_approve_limit == {}
    assert default_cfg.slippage_default_bps == 50
    assert default_cfg.slippage_max_bps == 100
    assert default_cfg.enabled_tools is None

    cfg = PolicyConfig(
        caps={"usdc": TokenCap(per_request=Decimal("100"), per_recipient=Decimal("500"))},
        auto_approve_limit={"eth": Decimal("0.25")},
        slippage_default_bps=0,
        slippage_max_bps=9999,
        enabled_tools=["get_bal", "send"],
    )
    assert list(cfg.caps.keys()) == ["USDC"]
    assert cfg.caps["USDC"].per_request == Decimal("100")
    assert cfg.auto_approve_limit == {"ETH": Decimal("0.25")}
    assert cfg.enabled_tools == {"get_bal", "send"}

    empty_tools = PolicyConfig(enabled_tools=set())
    assert empty_tools.enabled_tools == set()

    zero_slip = PolicyConfig(slippage_default_bps=0, slippage_max_bps=0)
    assert zero_slip.slippage_default_bps == 0 and zero_slip.slippage_max_bps == 0


@pytest.mark.parametrize(
    "bad_val",
    [
        0,
        -1,
        Decimal("0"),
        Decimal("-0.5"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        "not_a_number",
        True,
        None,
    ],
)
def test_token_cap_validation_failures(bad_val):
    with pytest.raises(ModuleError) as exc1:
        TokenCap(per_request=bad_val, per_recipient=Decimal("10"))
    assert exc1.value.module == "core.policy_config"
    assert exc1.value.code == "bad_policy"

    with pytest.raises(ModuleError) as exc2:
        TokenCap(per_request=Decimal("10"), per_recipient=bad_val)
    assert exc2.value.module == "core.policy_config"
    assert exc2.value.code == "bad_policy"


@pytest.mark.parametrize(
    "bad_limit",
    [0, -5, Decimal("0"), Decimal("NaN"), Decimal("Infinity"), "abc", True, None],
)
def test_policy_config_bad_auto_approve_limit(bad_limit):
    with pytest.raises(ModuleError) as exc:
        PolicyConfig(auto_approve_limit={"usdc": bad_limit})
    assert exc.value.module == "core.policy_config"
    assert exc.value.code == "bad_policy"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"caps": {"": TokenCap(per_request=Decimal("1"), per_recipient=Decimal("1"))}},
        {"caps": {"   ": TokenCap(per_request=Decimal("1"), per_recipient=Decimal("1"))}},
        {"caps": {123: TokenCap(per_request=Decimal("1"), per_recipient=Decimal("1"))}},
        {
            "caps": {
                "usdc": TokenCap(per_request=Decimal("1"), per_recipient=Decimal("1")),
                "USDC": TokenCap(per_request=Decimal("2"), per_recipient=Decimal("2")),
            }
        },
        {"caps": "not_a_dict"},
        {"caps": {"usdc": "not_a_cap"}},
        {"auto_approve_limit": {"": Decimal("1")}},
        {"auto_approve_limit": {"usdc": Decimal("1"), "USDC": Decimal("2")}},
        {"auto_approve_limit": ["ETH"]},
        {"slippage_default_bps": -1},
        {"slippage_max_bps": -1},
        {"slippage_default_bps": 101, "slippage_max_bps": 100},
        {"slippage_max_bps": 10000},
        {"slippage_default_bps": True},
        {"slippage_max_bps": 50.5},
        {"enabled_tools": "send"},
        {"enabled_tools": {""}},
        {"enabled_tools": {"   "}},
    ],
)
def test_policy_config_validation_failures(kwargs):
    with pytest.raises(ModuleError) as exc:
        PolicyConfig(**kwargs)
    assert exc.value.module == "core.policy_config"
    assert exc.value.code == "bad_policy"


def test_dict_entry_legacy_origin_and_defaults():
    default_entry = DictEntry(placeholder="<currency_1>", value="USDC")
    assert default_entry.origins == {"user"}
    assert default_entry.trusted is True

    doc_entry = DictEntry(placeholder="<amount_1>", value="10", origin="doc")
    assert doc_entry.origins == {"doc"}
    assert doc_entry.trusted is False

    with pytest.raises(ModuleError) as exc:
        DictEntry(placeholder="<amount_1>", value="10", origin="doc", origins={"user"})
    assert exc.value.module == "dag.models"
    assert exc.value.code == "bad_origin"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"origin": "unknown"},
        {"origin": 123},
        {"origins": {"unknown"}},
        {"origins": {"user", "unknown"}},
        {"origins": set()},
        {"origins": "user"},
    ],
)
def test_dict_entry_bad_origin(kwargs):
    with pytest.raises(ModuleError) as exc:
        DictEntry(placeholder="<x_1>", value="v", **kwargs)
    assert exc.value.module == "dag.models"
    assert exc.value.code == "bad_origin"


@pytest.mark.parametrize(
    "origin,expected_trusted",
    [
        ("user", True),
        ("paste", True),
        ("address_book", True),
        ("doc", False),
        ("web", False),
        ("ens", False),
        ("chain", False),
    ],
)
def test_dict_entry_trusted_each_origin(origin, expected_trusted):
    entry = DictEntry(placeholder="<x_1>", value="v", origins={origin})
    assert entry.trusted is expected_trusted


def test_dict_entry_paste_origin_accepted():
    entry = DictEntry(placeholder="<x_1>", value="v", origins={"paste"})
    assert entry.origins == {"paste"}
    assert entry.trusted is True
    res = ToolResult(tool="t", origins={"paste"})
    assert res.origins == {"paste"}


@pytest.mark.parametrize(
    "origins,expected_trusted",
    [
        ({"user", "web"}, True),
        ({"address_book", "doc"}, True),
        ({"user", "address_book"}, True),
        ({"doc", "web", "ens", "chain"}, False),
    ],
)
def test_dict_entry_trusted_mixed_sets(origins, expected_trusted):
    entry = DictEntry(placeholder="<x_1>", value="v", origins=origins)
    assert entry.trusted is expected_trusted


def test_dict_entry_trusted_is_read_only():
    entry = DictEntry(placeholder="<x_1>", value="v")
    with pytest.raises((AttributeError, ValueError)):
        entry.trusted = False


def test_tool_result_origins():
    res = ToolResult(tool="get_bal")
    assert res.origins == set()
    assert res.trusted is False

    res_web = ToolResult(tool="websearch", value="hi", origins={"web"})
    assert res_web.origins == {"web"}

    with pytest.raises(ModuleError) as exc:
        ToolResult(tool="websearch", origins={"unknown"})
    assert exc.value.module == "core.contracts"
    assert exc.value.code == "bad_origin"


def test_tool_context_defaults():
    ctx = ToolContext()
    assert ctx.rpc is None
    assert ctx.chain_id == 31337
    assert ctx.account is None
    assert ctx.tokens.get("ETH", 31337).symbol == "ETH"
    assert ctx.address_book == {}
    assert ctx.spenders == {}
    assert ctx.ask_user is None
    assert ctx.web_search is None
    assert ctx.config == {}
    assert ctx.run_id == ""
    assert ctx.fetch_url is None
    assert ctx.search is None
    assert ctx.extract is None
    assert isinstance(ctx.policy, PolicyConfig)
    assert ctx.policy == PolicyConfig()
    assert ToolContext().policy is not ctx.policy


def test_fix7a_token_approve_zero_first_and_tool_result_sign_requests():
    tokens = default_token_list()
    assert tokens.get("USDT", 1).approve_zero_first is True
    for sym in ("ETH", "WETH", "USDC", "DAI"):
        assert tokens.get(sym, 1).approve_zero_first is False

    custom = Token(symbol="CUSTOM", chain_id=1, address="0x" + "11" * 20, decimals=6, approve_zero_first=True)
    assert custom.approve_zero_first is True

    sr1 = SignRequest(kind="transaction", chain_id=1, tx={"to": "0x" + "11" * 20}, summary="approve 10")
    sr0 = SignRequest(kind="transaction", chain_id=1, tx={"to": "0x" + "11" * 20}, summary="reset to 0")
    res_single = ToolResult(tool="approve", sign_request=sr1)
    assert res_single.reset_sign_request is None
    assert res_single.sign_requests == [sr1]

    res_two = ToolResult(tool="approve", reset_sign_request=sr0, sign_request=sr1)
    assert res_two.sign_requests == [sr0, sr1]

    res_none = ToolResult(tool="get_bal", value=1)
    assert res_none.sign_requests == []


def test_fix10_policy_config_max_permit_deadline_seconds():
    default_pol = PolicyConfig()
    assert default_pol.max_permit_deadline_seconds == 2**47  # no user-facing limit (4 Dec 2026)

    # The user picks the expiry; a value in a policy file no longer narrows it.
    assert PolicyConfig(max_permit_deadline_seconds=60).max_permit_deadline_seconds == 2**47
    assert PolicyConfig(max_permit_deadline_seconds=31536000).max_permit_deadline_seconds == 2**47

    for bad in (59, 0, -1, 2**47 + 1, True, False, 86400.0, "86400", None, []):
        with pytest.raises(ModuleError) as exc:
            PolicyConfig(max_permit_deadline_seconds=bad)
        assert exc.value.module == "core.policy_config"
        assert exc.value.code == "bad_policy"
