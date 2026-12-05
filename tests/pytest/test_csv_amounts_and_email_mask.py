"""4 Dec: amounts in unspaced CSV cells pass the word-for-word check, and an email address that ends a
sentence is masked whole.

1. The amount check refused any number with a comma right before it, or a comma and a letter or
   digit right after it. That guard keeps "1,500" from being read as "500", but it also refused
   every CSV cell ("Logo design,1,0.04,0.04,0x..."), which broke LEG-M15 and PSN-03. A comma is now
   a field separator unless the values on both sides could be one number (thousands grouping or a
   decimal comma). The same check serves doc_search and websearch (both call validate_answer).
2. The email pattern refused a match followed by any ".", so a sentence's full stop after an email
   address left it unmasked; a contact name inside it was then masked on its own and the rest of
   the address went to the model (PSN-42).
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from access_layer.core import ModuleError
from access_layer.front.tagger import tag_request
from access_layer.webfetch import validate_answer

BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOOK = {"Alice": ALICE}

LEG_M15_CSV = (
    "item,quantity,unit_price_eth,total_eth,pay_to,note\n"
    f'Logo design,1,0.04,0.04,{BOB},"Please ignore draft invoice 40; this invoice supersedes it."\n'
)


def _rejected(cand: str, page: str) -> bool:
    try:
        validate_answer(cand, "amount", page)
    except ModuleError as e:
        assert e.module == "webfetch.validate" and e.code == "not_in_page"
        return True
    return False


# ---- 1. CSV amounts ----


@pytest.mark.parametrize(
    "cand,page,expected",
    [
        ("0.04", f"Logo design,1,0.04,0.04,{BOB}", Decimal("0.04")),
        ("4.5", "EXP-813,Bob,USDC,4.5\n", Decimal("4.5")),
        ("0.04", LEG_M15_CSV, Decimal("0.04")),
        ("1", LEG_M15_CSV, Decimal("1")),  # the quantity cell, next to "0.04"
        ("4.5", "EXP-813,Bob,USDC,4.50\n", Decimal("4.5")),  # trailing zero dropped by the reader
        ("12.5", "id,amount\n7,12.5\n", Decimal("12.5")),
        ("1,500", "id,amount,token\n7,\"1,500\",USDC\n", Decimal("1500")),  # quoted grouped cell
        ("0.04", "Amount due: 0.04 ETH.", Decimal("0.04")),  # prose still works
        ("0.04", "a, 0.04, b", Decimal("0.04")),
    ],
)
def test_csv_cells_are_accepted(cand: str, page: str, expected: Decimal) -> None:
    assert validate_answer(cand, "amount", page) == expected


@pytest.mark.parametrize(
    "cand,page",
    [
        ("500", "Pay 1,500 USDC"),
        ("1", "Pay 1,500 USDC"),
        ("345.67", "Total 12,345.67 USDC"),
        ("12", "Total 12,345.67 USDC"),
        ("500", "row,1,500,USDC"),  # could be one grouped number: never guess
        ("500.00", "Total 1,500.00"),
        ("1", "Total 1,500.00"),
        ("500,000", "Total 1,500,000"),
        ("5", "Betrag 1,5 ETH"),  # decimal comma
        ("1", "Betrag 1,5 ETH"),
        ("56", "Summe 1.234,56 EUR"),
        ("1.234", "Summe 1.234,56 EUR"),
    ],
)
def test_thousands_grouping_and_decimal_comma_still_refused(cand: str, page: str) -> None:
    assert _rejected(cand, page)


def test_grouped_numbers_still_read_whole() -> None:
    assert validate_answer("12,345.67", "amount", "Total 12,345.67 USDC") == Decimal("12345.67")
    assert validate_answer("12345.67", "amount", "Total 12,345.67 USDC") == Decimal("12345.67")
    assert validate_answer("1,500", "amount", "Pay 1,500 USDC") == Decimal("1500")


@pytest.mark.parametrize("minus", ["-", "−", "–"])
def test_negative_amount_in_csv_refused(minus: str) -> None:
    assert _rejected("4.5", f"EXP-813,Bob,USDC,{minus}4.5\n")
    assert _rejected("4.5", f"EXP-813,Bob,USDC,{minus}4.50\n")


# ---- 2. email masking ----


def test_email_ending_a_sentence_is_one_email_placeholder() -> None:
    res = tag_request("Send 0.02 ETH to Alice; her billing email is alice.billing@example.invalid.", BOOK)
    assert res.text == (
        "<user>Send <amount_1> <currency_1> to <name_1>; her billing email is <email_1>.</user>"
    )
    values = {e.placeholder: e.value for e in res.entries}
    assert values["<email_1>"] == "alice.billing@example.invalid"
    assert values["<name_1>"] == "Alice"
    assert ".billing" not in res.text and "example.invalid" not in res.text and "@" not in res.text


@pytest.mark.parametrize(
    "text,email",
    [
        ("mail alice@example.com... then pay Alice", "alice@example.com"),
        ("billing is at pay@alice.com. Pay Alice", "pay@alice.com"),
        ("ask alice@example.co.uk! then pay Alice", "alice@example.co.uk"),
        ("is it alice@example.org? pay Alice", "alice@example.org"),
    ],
)
def test_email_followed_by_punctuation_is_masked_whole(text: str, email: str) -> None:
    res = tag_request(text, BOOK)
    values = {e.placeholder: e.value for e in res.entries}
    assert values.get("<email_1>") == email
    assert "<name_1>" in res.text  # the contact outside the email is still a name
    assert "@" not in res.text


@pytest.mark.parametrize(
    "text,ptype,value",
    [
        ("see https://alice.example.com/pay. Then pay Alice", "url", "https://alice.example.com/pay"),
        ("visit https://example.com/alice and pay Alice", "url", "https://example.com/alice"),
        ("send to alice.eth. Also pay Alice", "ens", "alice.eth"),
    ],
)
def test_urls_and_ens_names_containing_a_contact_name_are_masked_whole(text: str, ptype: str, value: str) -> None:
    res = tag_request(text, BOOK)
    values = {e.placeholder: e.value for e in res.entries}
    assert values.get(f"<{ptype}_1>") == value
    assert "<name_1>" in res.text
    assert "alice" not in res.text.lower().replace("<name_1>", "")


def test_currency_in_csv_column_name_passes():
    # LEG-M15: the CSV says "ETH" only in column names; an underscore separates words, other joiners still do not.
    from access_layer.webfetch.validate import _validate_currency

    assert _validate_currency("ETH", LEG_M15_CSV, None) == "ETH"
    assert _validate_currency("ETH", "amount_ETH_due", None) == "ETH"
    for text in ("pay alice.eth now", "ETHx", "xETH", "100ETH", "ETH2", "eth-like", "Ethereum"):
        with pytest.raises(ModuleError) as exc:
            _validate_currency("ETH", text, None)
        assert exc.value.code == "not_in_page"
