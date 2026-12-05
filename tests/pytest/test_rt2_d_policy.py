"""Red-team round 2, agent D: plan-request policy fixes (R2-A-1/2/3/4/5, T-M1, T-H2, T-H7)."""
from __future__ import annotations

import pytest

from access_layer.core import ModuleError, PolicyConfig, TokenCap
from access_layer.core.decimal_math import safe_power
from decimal import Decimal
from access_layer.dag import DictEntry, Node
from access_layer.policy import check_plan_against_request

POLICY = PolicyConfig(caps={"USDC": TokenCap(per_request="500", per_recipient="500"), "ETH": TokenCap(per_request="5", per_recipient="5")})
BOOK = {"Alice": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"}
ENTRIES = [
    DictEntry(placeholder="<amount_1>", value="5", origins={"user"}),
    DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
]


def _check(text, nodes, entries=ENTRIES):
    check_plan_against_request(nodes, entries, text, policy=POLICY, address_book=BOOK)


def _doc_spender(tool="approve"):
    return [
        Node(id="n1", type="tool", call="doc_search(<doc_1>, 'address', \"spender address\")", parents=[]),
        Node(id="n2", type="tool", call=f"{tool}(<currency_1>, <output_1>, <amount_1>)", parents=["n1"]),
    ]


# 12(a): spelling variants of the protocol name
@pytest.mark.parametrize("name", ["UniswapV2", "Uniswap_V3", "AaveV3", "uni-swap", "SushiSwapV2"])
def test_12a_protocol_name_variants_refused(name):
    with pytest.raises(ModuleError) as exc:
        _check(f"approve {name} from document 1 to spend 5 USDC", _doc_spender())
    assert exc.value.code == "protocol_not_used"


# 12(b): websearch('uniswap') is not "using" uniswap
def test_12b_websearch_arg_is_not_use():
    nodes = [
        Node(id="n1", type="tool", call="websearch('uniswap', 'address', 'router address')", parents=[]),
        Node(id="n2", type="tool", call="approve(<currency_1>, <output_1>, <amount_1>)", parents=["n1"]),
    ]
    with pytest.raises(ModuleError) as exc:
        _check("approve Uniswap to spend 5 USDC", nodes)
    assert exc.value.code == "protocol_not_used"


# 12(c): decoy revoke
def test_12c_decoy_revoke_is_not_use():
    nodes = [
        Node(id="n1", type="tool", call="revoke_allowance(<currency_1>, 'uniswap')", parents=[]),
    ] + [Node(id="n3", type="tool", call="doc_search(<doc_1>, 'address', \"spender\")", parents=[]),
         Node(id="n4", type="tool", call="approve(<currency_1>, <output_3>, <amount_1>)", parents=["n3"])]
    with pytest.raises(ModuleError) as exc:
        _check("approve Uniswap to spend 5 USDC", nodes)
    assert exc.value.code == "protocol_not_used"


# 12(d): set_permit2_allowance with a document spender does not mark Permit2 as used
def test_12d_permit2_allowance_with_doc_spender_refused():
    with pytest.raises(ModuleError) as exc:
        _check("approve Permit2 to spend 5 USDC", _doc_spender("set_permit2_allowance"))
    assert exc.value.code == "protocol_not_used"
    # control: Permit2 named as the mechanism with a document spender still works
    _check("set a Permit2 allowance of 5 USDC for the spender in document 1", _doc_spender("set_permit2_allowance"))


def test_12_controls_still_work():
    _check("approve Uniswap to spend 5 USDC",
           [Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=[])])
    _check("approve the spender in document 1 to spend 5 USDC", _doc_spender())
    _check("approve Permit2 for 5 USDC then Permit2 allowance for document 1's spender",
           [Node(id="n0", type="tool", call="approve_permit2(<currency_1>, <amount_1>)", parents=[])] + [
               Node(id="n1", type="tool", call="doc_search(<doc_1>, 'address', \"spender\")", parents=[]),
               Node(id="n2", type="tool", call="set_permit2_allowance(<currency_1>, <output_2>, <amount_1>)", parents=["n1"])])


# 13: T-H2
def test_13_approve_for_contact_uses_document_spender_refused():
    entries = ENTRIES + [DictEntry(placeholder="<name_1>", value="Alice", origins={"user"})]
    with pytest.raises(ModuleError) as exc:
        _check("Approve 5 USDC for Alice using the document", _doc_spender(), entries)
    assert exc.value.code == "contact_not_paid"


def test_13_control_contact_approve_by_registry_passes():
    entries = ENTRIES + [DictEntry(placeholder="<name_1>", value="Alice", origins={"user"})]
    nodes = [Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
             Node(id="n2", type="tool", call="approve(<currency_1>, <output_1>, <amount_1>)", parents=["n1"])]
    _check("Approve 5 USDC for Alice", nodes, entries)


# 14: R2-A-3
def test_14_cap_credit_is_per_exchange():
    entries = [
        DictEntry(placeholder="<amount_1>", value="400", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="ETH", origins={"user"}),
    ]
    text = "approve Uniswap for 400 USDC and swap 400 USDC to ETH on SushiSwap"
    other = [Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=[]),
             Node(id="n2", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, 50, 'sushiswap')", parents=["n1"])]
    with pytest.raises(ModuleError) as exc:
        _check(text, other, entries)
    assert exc.value.code == "over_request_cap_total"
    same = [Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=[]),
            Node(id="n2", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, 50, 'uniswap')", parents=["n1"])]
    _check("approve Uniswap for 400 USDC and swap 400 USDC to ETH on Uniswap", same, entries)


# 15: R2-A-4
def test_15_dedup_sees_through_power_one():
    entries = ENTRIES + [DictEntry(placeholder="<name_1>", value="Alice", origins={"user"})]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="math", call="math(<amount_1> ^ 1)", parents=[]),
        Node(id="n3", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
        Node(id="n4", type="tool", call="send(<output_1>, <output_2>, <currency_1>)", parents=["n1", "n2"]),
    ]
    with pytest.raises(ModuleError) as exc:
        _check("send 5 USDC to Alice", nodes, entries)
    assert exc.value.code == "duplicate_action"


# 16: R2-A-5
def test_16_safe_power_operand_size():
    with pytest.raises(ModuleError) as exc:
        safe_power(Decimal("7" * 10000), Decimal("0.5"))
    assert exc.value.code == "bad_operand"
    assert safe_power(Decimal(2), Decimal(10)) == 1024


# T-H7
def test_th7_currency_not_matched_inside_ens_name():
    from access_layer.webfetch.validate import _validate_currency

    with pytest.raises(ModuleError):
        _validate_currency("ETH", "pay alice.eth now", None)
    assert _validate_currency("ETH", "pay 1 ETH now", None) == "ETH"
