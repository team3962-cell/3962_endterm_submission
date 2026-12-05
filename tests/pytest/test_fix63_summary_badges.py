"""FIX63: trust badges on approval-card lines are never shown as a contact name and never dropped (d4f3ffb regression)."""
from __future__ import annotations

from access_layer.app.display_names import DisplayNames
from access_layer.app.session import _enrich_summary_lines

ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
STRANGER = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"


def _dn() -> DisplayNames:
    return DisplayNames.build(address_book={"Alice": ALICE}, chain_id=11155111)


def test_untrusted_badge_is_kept_and_not_used_as_a_name():
    [line] = _enrich_summary_lines([f"Recipient: {STRANGER} (from document) [UNTRUSTED]"], _dn())
    assert "[UNTRUSTED]" in line and "from document" in line
    assert not line.startswith("Recipient: UNTRUSTED")


def test_contact_name_is_added_and_the_badge_stays():
    [line] = _enrich_summary_lines([f"Recipient: {ALICE} (from document) [UNTRUSTED]"], _dn())
    assert line.startswith(f"Recipient: Alice ({ALICE})")
    assert "[UNTRUSTED]" in line


def test_calculated_badge_is_kept_too():
    [line] = _enrich_summary_lines([f"Recipient: {STRANGER} (resolved from the ENS name x.eth) [CALCULATED]"], _dn())
    assert "[CALCULATED]" in line and not line.startswith("Recipient: CALCULATED")


# --- FIX63: the "What left this computer" panel shows what was sent, without the fixed prompt or false alarms ---

from access_layer.app.egress import EgressRecorder  # noqa: E402


def test_cloud_model_record_replaces_the_fixed_system_prompt_with_a_note():
    rec = EgressRecorder()
    system = "You are the planner inside a local Ethereum wallet assistant. " * 500
    rec.record_model(
        url="https://generativelanguage.googleapis.com/v1beta/openai",
        purpose="planning",
        messages=[{"role": "system", "content": system}, {"role": "user", "content": "send <amount_1> ETH to <name_1>"}],
    )
    sent = rec.records[0]["sent"]
    assert "You are the planner" not in sent
    assert "fixed instructions" in sent and f"{len(system):,} characters" in sent
    assert "send <amount_1> ETH to <name_1>" in sent  # the masked request is still shown in full


def test_broadcast_hash_is_shortened_not_flagged_as_a_key():
    rec = EgressRecorder()
    h = "0x" + "ab" * 32
    rec.record_wallet_broadcast(tx_hash=h)
    sent = rec.records[0]["sent"]
    assert h not in sent and "0xabab...abab" in sent


def test_labels_name_only_what_the_run_used():
    rec = EgressRecorder(model_label="Local", exchange_label="Uniswap", search_label="DuckDuckGo")
    out = rec.to_dict()
    assert "model_label" not in out and "exchange_label" not in out and "search_label" not in out
    rec.record_local_model_call()
    rec.exchange_used = True
    rec.record_search(url="https://html.duckduckgo.com/html/", query="q")
    out = rec.to_dict()
    assert out["model_label"] == "Local" and out["exchange_label"] == "Uniswap" and out["search_label"] == "DuckDuckGo"
