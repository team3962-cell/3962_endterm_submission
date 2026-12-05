"""FIX60: "1,500" in a page accepts the reader's "1500" (C17); quoted yes/no branches are exclusive (FL-026)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from access_layer.core import ModuleError, PolicyConfig, TokenCap
from access_layer.dag import DictEntry, Node
from access_layer.policy import check_plan_against_request
from access_layer.webfetch.validate import validate_answer

BOB = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"


@pytest.mark.parametrize(
    "answer,page,expected",
    [
        ("1500", "Total due: 1,500 USDC", Decimal("1500")),
        ("1500.00", "Total: 1,500.00 USDC", Decimal("1500")),
        ("1500", "Total: 1,500.00 USDC", Decimal("1500")),
        ("2500.5", "Total 2,500.50 USDC", Decimal("2500.5")),
        ("1500005", "Pay 1,500,005 now", Decimal("1500005")),
        ("1,500", "Total due: 1,500 USDC", Decimal("1500")),  # verbatim still works
        ("0.05", "Amount due: 0.05 ETH", Decimal("0.05")),
    ],
)
def test_c17_same_value_with_thousands_separators_accepted(answer, page, expected):
    assert validate_answer(answer, "amount", page) == expected


@pytest.mark.parametrize(
    "answer,page",
    [
        ("150", "Total due: 1,500 USDC"),  # a different value
        ("1500", "Ref 21500 total 9"),  # digits glued to other digits
        ("1500", "Total -1,500 USDC"),  # negative
        ("1500", "id 1,5000 x"),  # malformed grouping
        ("1500", "v1,500 x"),  # glued to a word
        ("5", "Pay 1,500,005 now"),  # part of a larger number
        ("100", "Total 100.000"),  # 3 decimals may be European for 100000: never guess
        ("1,000", "order #1000"),  # the reader added a comma the page does not have
    ],
)
def test_c17_other_numbers_still_refused(answer, page):
    with pytest.raises(ModuleError) as exc:
        validate_answer(answer, "amount", page)
    assert exc.value.code == "not_in_page"


@pytest.mark.parametrize("yes,no", [("'yes'", "'no'"), ('"yes"', '"no"'), ("'yes'", '"no"')])
def test_fl026_quoted_yes_no_branches_are_exclusive(yes, no):
    entries = [
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<doc_1>", value="doc", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="doc_search(<doc_1>, 'yesno', \"is it paid\")", parents=[]),
        Node(id="n2", type="cond", call=f"math(<output_1> == {yes})", parents=["n1"]),
        Node(id="n3", type="cond", call=f"math(<output_1> == {no})", parents=["n1"]),
        Node(id="n4", type="tool", call="send(<name_1>, <amount_1>, <currency_1>)", parents=["n2"]),
        Node(id="n5", type="tool", call="send(<name_1>, <amount_1>, <currency_1>)", parents=["n3"]),
    ]
    check_plan_against_request(
        nodes,
        entries,
        "If the invoice says it is paid do X, otherwise Y; in every case finish by sending 0.01 ETH to Alice",
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="1", per_recipient="1")}),
        address_book={"Alice": BOB},
    )
