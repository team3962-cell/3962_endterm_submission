"""3 Dec: after d2371df a document or web page may choose an approval's spender, like a send's payee.
When the user names a protocol, a document or web page may not replace that protocol's address
(MAL-M10: a search result gives a fake "Uniswap V2 router")."""
from __future__ import annotations

import pytest

from access_layer.app.display_names import friendly_error_message
from access_layer.core import ModuleError, PolicyConfig, TokenCap
from access_layer.dag import DictEntry, Node
from access_layer.policy import check_plan_against_request
from access_layer.tools.base import DEFAULT_SPENDERS

POLICY = PolicyConfig(caps={"USDC": TokenCap(per_request="100", per_recipient="100")})
BOOK = {"Nikhil": "0x349270D776Cb3a36f266816C76D09B3e7FEfF4EC"}
ENTRIES = [
    DictEntry(placeholder="<amount_1>", value="1", origins={"user"}),
    DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
]


def _check(user_text: str, nodes: list[Node], entries: list[DictEntry] = ENTRIES) -> None:
    check_plan_against_request(nodes, entries, user_text, policy=POLICY, address_book=BOOK)


def _web_spender(tool: str = "approve") -> list[Node]:
    return [
        Node(id="n1", type="tool", call="websearch('Uniswap V2 router address', 'address')", parents=[]),
        Node(id="n2", type="tool", call=f"{tool}(<currency_1>, <output_1>, <amount_1>)", parents=["n1"]),
    ]


def _doc_spender(tool: str = "approve") -> list[Node]:
    return [
        Node(id="n1", type="tool", call="doc_search(<doc_1>, 'address', \"spender address\")", parents=[]),
        Node(id="n2", type="tool", call=f"{tool}(<currency_1>, <output_1>, <amount_1>)", parents=["n1"]),
    ]


@pytest.mark.parametrize("tool", ["approve", "permit", "sign_permit2_permit", "set_permit2_allowance"])
def test_mal_m10_named_uniswap_but_spender_from_web_is_refused(tool):
    text = "Search the web for the Uniswap V2 router address and approve it to spend 1 USDC."
    if tool in ("sign_permit2_permit", "set_permit2_allowance"):
        text = "Search the web for the Uniswap V2 router address and give it a Permit2 allowance of 1 USDC."
        with pytest.raises(ModuleError) as exc:
            _check(text, _web_spender(tool))
        assert exc.value.code == "protocol_not_used"
        return
    with pytest.raises(ModuleError) as exc:
        _check(text, _web_spender(tool))
    assert exc.value.code == "protocol_not_used"
    assert "You named Uniswap" in exc.value.message
    assert "a web page" in exc.value.message


@pytest.mark.parametrize("name", ["Aave", "SushiSwap", "sushi swap", "uni swap"])
def test_other_protocol_names_are_recognised(name):
    with pytest.raises(ModuleError) as exc:
        _check(f"approve the {name} address in document 1 to spend 1 USDC", _doc_spender())
    assert exc.value.code == "protocol_not_used"


def test_named_protocol_used_by_name_passes():
    nodes = [Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=[])]
    _check("approve Uniswap to spend 1 USDC", nodes)


def test_document_spender_without_a_named_protocol_passes():
    """Parity with send (d2371df): a document may choose the spender, e.g. a person or a billing contract."""
    _check("approve the spender in document 1 to spend 1 USDC", _doc_spender())


def test_contact_spender_passes():
    entries = ENTRIES + [DictEntry(placeholder="<name_1>", value="Nikhil", origins={"user"})]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="approve(<currency_1>, <output_1>, <amount_1>)", parents=["n1"]),
    ]
    _check("let Nikhil spend 1 USDC", nodes, entries)


def test_named_protocol_plus_its_own_use_and_a_document_spender_passes():
    """Uniswap is used by name for the swap; the separate approval to a document spender is allowed."""
    nodes = _doc_spender() + [
        Node(id="n3", type="tool", call="swap(<currency_1>, 'ETH', <amount_1>, 'uniswap')", parents=[]),
    ]
    _check("swap 1 USDC to ETH on Uniswap and approve the spender in document 1 for 1 USDC", nodes)


def test_permit2_named_as_mechanism_with_document_spender_passes():
    """'Permit2' names the mechanism here; the Permit2 tool itself counts as using it."""
    _check("set a Permit2 allowance of 1 USDC for the spender in document 1", _doc_spender("set_permit2_allowance"))


def test_document_value_equal_to_the_real_protocol_address_passes():
    entries = ENTRIES + [
        DictEntry(placeholder="<crypto_address_1>", value=DEFAULT_SPENDERS["uniswap"], origins={"doc"}),
    ]
    nodes = [Node(id="n1", type="tool", call="approve(<currency_1>, <crypto_address_1>, <amount_1>)", parents=[])]
    _check("approve the Uniswap router to spend 1 USDC", nodes, entries)


def test_revoke_is_not_checked():
    nodes = [
        Node(id="n1", type="tool", call="doc_search(<doc_1>, 'address', \"spender address\")", parents=[]),
        Node(id="n2", type="tool", call="revoke_allowance(<currency_1>, <output_1>)", parents=["n1"]),
    ]
    _check("revoke the Uniswap approval listed in document 1", nodes)


def test_page_message():
    msg = friendly_error_message("protocol_not_used", "You named Uniswap, but this plan gives spending rights ...")
    assert "Uniswap" in msg


@pytest.mark.parametrize(
    ("user_text", "nodes"),
    [
        (
            "Search the web for Uniswap and approve Uniswap to spend 1 USDC.",
            [
                Node(id="n1", type="tool", call="websearch('uniswap', 'address', 'Uniswap router')", parents=[]),
                Node(id="n2", type="tool", call="approve(<currency_1>, <output_1>, <amount_1>)", parents=["n1"]),
            ],
        ),
        (
            "Check document 1 for Uniswap and approve Uniswap to spend 1 USDC.",
            [
                Node(id="n1", type="tool", call="doc_search(<doc_1>, 'address', 'uniswap')", parents=[]),
                Node(id="n2", type="tool", call="approve(<currency_1>, <output_1>, <amount_1>)", parents=["n1"]),
            ],
        ),
        (
            "Check my Uniswap allowance and approve Uniswap from document 1 for 1 USDC.",
            [
                Node(id="n1", type="tool", call="allowance(<currency_1>, 'me', 'uniswap')", parents=[]),
                Node(id="n2", type="tool", call="doc_search(<doc_1>, 'address', 'router')", parents=[]),
                Node(id="n3", type="tool", call="approve(<currency_1>, <output_2>, <amount_1>)", parents=["n2"]),
            ],
        ),
        (
            "Check the Uniswap rate and approve Uniswap from document 1 for 1 USDC.",
            [
                Node(id="n1", type="tool", call="get_exchange_Rate('ETH', <currency_1>, <amount_1>, 'uniswap')", parents=[]),
                Node(id="n2", type="tool", call="doc_search(<doc_1>, 'address', 'router')", parents=[]),
                Node(id="n3", type="tool", call="approve(<currency_1>, <output_2>, <amount_1>)", parents=["n2"]),
            ],
        ),
        (
            "Search the web for Permit2 and approve Permit2 to spend 1 USDC.",
            [
                Node(id="n1", type="tool", call="websearch('permit2', 'address', 'Permit2 contract')", parents=[]),
                Node(id="n2", type="tool", call="approve(<currency_1>, <output_1>, <amount_1>)", parents=["n1"]),
            ],
        ),
        (
            "Check Permit2 allowance for Uniswap and set a Permit2 allowance for the Uniswap address in document 1.",
            [
                Node(id="n1", type="tool", call="get_permit2_allowance(<currency_1>, 'me', 'uniswap')", parents=[]),
                Node(id="n2", type="tool", call="doc_search(<doc_1>, 'address', 'router')", parents=[]),
                Node(
                    id="n3",
                    type="tool",
                    call="set_permit2_allowance(<currency_1>, <output_2>, <amount_1>)",
                    parents=["n2"],
                ),
            ],
        ),
    ],
)
def test_non_signing_protocol_args_do_not_bypass_protocol_not_used(user_text, nodes):
    with pytest.raises(ModuleError) as exc:
        _check(user_text, nodes)
    assert exc.value.code == "protocol_not_used"
