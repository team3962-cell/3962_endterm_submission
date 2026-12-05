"""FIX77 tests: page honesty (F-1, F-2, F-3) and offline demo mode (H-3)."""
from __future__ import annotations

from pathlib import Path
import re

import pytest

from access_layer.app.session import _parse_address_book_setup
from access_layer.core.errors import ModuleError

REPO = (Path(__file__).resolve().parents[2] / "source")
WEB_SRC = REPO / "web" / "src"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"


# ---------------------------------------------------------------------------
# F-1: Only signing-tool rows with no `source` may be parsed as a transaction
# ---------------------------------------------------------------------------


def test_f1_state_guards_tx_extraction_by_signing_tool_and_no_source() -> None:
    src = (WEB_SRC / "state.ts").read_text(encoding="utf-8")
    assert "export function isSigningTool(" in src
    start = src.index("export function normalizeDoneRows(")
    end = src.index("export function normalizeDoneMessages(", start)
    fn = src[start:end]
    assert "isSigningTool(tool) && !source" in fn
    assert "canParseTx ? extractTxResult(r.output) ?? extractTxFromText(r.output) : null" in fn
    assert "canParseTx ? extractTxHash(r.output) : undefined" in fn


def test_f1_result_panel_guards_tx_extraction() -> None:
    src = (WEB_SRC / "components" / "ResultPanel.tsx").read_text(encoding="utf-8")
    assert "isSigningTool(row.tool) && !row.source" in src
    assert "canParseTx ? (row.tx ?? extractTxFromText(row.output) ?? undefined) : undefined" in src


def test_f1_result_headline_signing_rows_uses_is_signing_tool_only() -> None:
    src = (WEB_SRC / "resultHeadline.ts").read_text(encoding="utf-8")
    m = re.search(r"const signingRows = activeRows\.filter\(([^;]+)\);", src)
    assert m is not None
    body = m.group(1)
    assert "isSigningTool(row.tool)" in body
    assert "extractTxFromText" not in body
    assert "formatSigningOutputSummary" not in body
    assert "row.tx" not in body


def test_f1_dag_describe_and_plan_view_guard_tx_branch_by_signing_tool() -> None:
    dag = (WEB_SRC / "dagDescribe.ts").read_text(encoding="utf-8")
    start = dag.index("export function describeResult(")
    end = dag.index("const COMPACT_PLACEHOLDER_LABELS", start)
    fn = dag[start:end]
    assert "tool?: string" in fn
    assert "Boolean(tool && isSigningTool(tool))" in fn

    plan = (WEB_SRC / "components" / "PlanView.tsx").read_text(encoding="utf-8")
    hover_start = plan.index("function hoverResult(")
    hover_end = plan.index("function buildLayeredColumns(", hover_start)
    block = plan[hover_start:hover_end]
    assert block.count("extractToolName(step.call)") >= 2
    assert block.count("isSigningTool(tool) && !step.progress?.source") >= 2
    assert block.count("canParseTx ? tool ?? undefined : undefined") >= 2


# ---------------------------------------------------------------------------
# F-2: Contact name validation (Python + page)
# ---------------------------------------------------------------------------


def test_f2_accepts_normal_contact_names_up_to_40_chars() -> None:
    name_40 = "A" * 40
    out = _parse_address_book_setup({"Alice": ALICE, name_40: BOB})
    assert out["Alice"] == ALICE
    assert out[name_40] == BOB


def test_f2_rejects_name_over_40_chars() -> None:
    with pytest.raises(ModuleError) as exc:
        _parse_address_book_setup({"A" * 41: ALICE})
    assert exc.value.code == "bad_setup"


@pytest.mark.parametrize(
    "bad_name",
    [
        "Alice\u202e",  # RLO
        "Alice\u202aBob",  # LRE
        "\u2066Alice\u2069",  # LRI / PDI
        "Ali\u200bce",  # ZWSP
        "Ali\u200cce",  # ZWNJ
        "Ali\u200dce",  # ZWJ
        "Alice\ufeff",  # BOM / ZWNBSP
        "Alice\u2060",  # WORD JOINER
    ],
)
def test_f2_rejects_bidi_and_zero_width_chars(bad_name: str) -> None:
    with pytest.raises(ModuleError) as exc:
        _parse_address_book_setup({bad_name: ALICE})
    assert exc.value.code == "bad_setup"


@pytest.mark.parametrize(
    "bad_name",
    [
        "Bob 0x" + "A" * 40,
        "Pay 0xdeadbeef",
        "0x1234",
        "0XAbCd",
    ],
)
def test_f2_rejects_embedded_0x_hex(bad_name: str) -> None:
    with pytest.raises(ModuleError) as exc:
        _parse_address_book_setup({bad_name: ALICE})
    assert exc.value.code == "bad_setup"


@pytest.mark.parametrize(
    "reserved",
    [
        "you",
        "YOU",
        "your wallet",
        "Your   Wallet",
        "me",
        "myself",
        "Permit2",
        "permit2",
        "Uniswap",
        "Uniswap V2",
        "SushiSwap V2",
        "Aave V3",
        "ETH",
        "weth",
        "USDC",
        "usdt",
        "DAI",
    ],
)
def test_f2_rejects_reserved_labels(reserved: str) -> None:
    with pytest.raises(ModuleError) as exc:
        _parse_address_book_setup({reserved: ALICE})
    assert exc.value.code == "bad_setup"


def test_f2_rejects_nfkc_casefold_duplicate() -> None:
    # Fullwidth 'Ａ' (U+FF21) normalises under NFKC to 'A'.
    with pytest.raises(ModuleError) as exc:
        _parse_address_book_setup({"Alice": ALICE, "\uff21lice": BOB})
    assert exc.value.code == "bad_setup"


def test_f2_page_address_book_validator_matches_rules() -> None:
    src = (WEB_SRC / "components" / "AddressBookPanel.tsx").read_text(encoding="utf-8")
    assert "MAX_CONTACT_NAME_LEN = 40" in src
    assert r"\u202A-\u202E" in src
    assert r"\u200B-\u200F" in src
    assert r"\u2060-\u206F" in src
    assert r"\uFEFF" in src
    assert "/0x[0-9a-fA-F]+/i" in src
    for label in ('"you"', '"your wallet"', '"me"', '"myself"', '"permit2"', '"uniswap"', '"eth"', '"usdc"'):
        assert label in src
    assert 'normalize("NFKC")' in src


# ---------------------------------------------------------------------------
# F-3: Turning "Ask before every signing" OFF is a loosening
# ---------------------------------------------------------------------------


def test_f3_turning_ask_every_off_marks_loosening() -> None:
    setup_panel = (WEB_SRC / "components" / "SetupPanel.tsx").read_text(encoding="utf-8")
    start = setup_panel.index("export const SigningPanel =")
    block = setup_panel[start:]
    assert "const askLoosened = askChanged && !askEvery;" in block
    assert "loosened: askLoosened" in block

    app = (WEB_SRC / "App.tsx").read_text(encoding="utf-8")
    g_start = app.index("const gatherSettings =")
    g_end = app.index("const requestCloseSettings =", g_start)
    gather = app[g_start:g_end]
    assert "res.loosened === true" in gather
    assert "hasLoosening = true" in gather


# ---------------------------------------------------------------------------
# H-3: Offline overlay dismissal and persistent Offline indicator
# ---------------------------------------------------------------------------


def test_h3_offline_overlay_can_be_dismissed_and_reopened_without_probes() -> None:
    overlay = (WEB_SRC / "components" / "NoInternetOverlay.tsx").read_text(encoding="utf-8")
    assert "Continue offline" in overlay
    assert "Local models, Anvil, and your wallet still work offline." in overlay
    assert "navigator.onLine" in overlay
    assert 'addEventListener("offline"' in overlay
    assert 'addEventListener("online"' in overlay
    assert "fetch(" not in overlay and "setInterval" not in overlay
    assert "wb-offline-pill" in overlay
    assert "<span>Offline</span>" in overlay

    header = (WEB_SRC / "components" / "HeaderBar.tsx").read_text(encoding="utf-8")
    assert "offline?: boolean" in header
    assert "onShowOfflineInfo?: () => void" in header
    assert "wb-offline-indicator" in header
    assert "<span>Offline</span>" in header

    app = (WEB_SRC / "App.tsx").read_text(encoding="utf-8")
    assert "offlineDismissed" in app
    assert "if (!isOffline) setOfflineDismissed(false);" in app
    assert "offline={browserOffline && offlineDismissed}" in app
    assert "onShowOfflineInfo={() => setOfflineDismissed(false)}" in app
