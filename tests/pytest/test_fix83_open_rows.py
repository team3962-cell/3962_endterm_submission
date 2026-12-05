"""Tests for FIX83: open failure-log row fixes (FL-048/FL-019, FL-051, FL-056, FL-093)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from access_layer.app.display_names import friendly_error_message
from access_layer.app.egress import EgressRecorder
from access_layer.app.run_record import (
    RunTracking,
    build_and_scrub_run_record,
    finalize_and_save_run_record,
)
from access_layer.dag.models import DictEntry


# ---------------------------------------------------------------------------
# FL-048 / FL-019: unsupported_action names the action instead of generic text
# ---------------------------------------------------------------------------


def test_fl048_planner_error_unsupported_action_names_action():
    msg = friendly_error_message(
        "planner_error",
        "unsupported_action: checking gas price",
        module="front.planner",
    )
    # Model text is never shown (RT2 T-H13).
    assert "checking gas price" not in msg
    assert "only supports" in msg.lower()
    assert "couldn't plan that request as written" not in msg.lower()


def test_fl048_direct_unsupported_action_without_detail():
    msg = friendly_error_message("unsupported_action", "", module="front.planner")
    assert "only supports" in msg.lower()
    assert "send" in msg.lower()


def test_fl019_planner_error_needs_explicit_steps_and_forbidden_flow():
    explicit_msg = friendly_error_message(
        "planner_error",
        "needs_explicit_steps: document decides count",
        module="front.planner",
    )
    assert "explicit steps" in explicit_msg.lower()

    forbidden_msg = friendly_error_message(
        "planner_error",
        "forbidden_flow: untrusted recipient",
        module="front.planner",
    )
    assert "untrusted" in forbidden_msg.lower()


# ---------------------------------------------------------------------------
# FL-051: signed[].hash keeps public tx hash while real secrets stay redacted
# ---------------------------------------------------------------------------


def test_fl051_signed_tx_hash_kept_but_private_keys_still_redacted():
    tx_hash = "0x9c22ff5f21f0b81b113e63f7db6da94fedef11b2119b4088b89664fb9a3cb658"
    leaked_priv_key = "0x4f3edf983ac636a65a842ce7c78d9aa706d3b113bce9c46f30d7d21715b23b1d"
    rec = build_and_scrub_run_record(
        run_id="run-fl051",
        started_at=datetime.now(timezone.utc),
        duration_ms=42.0,
        request_text=f"Send 0.01 ETH with key {leaked_priv_key}",
        outcome="signed",
        signed=[
            {
                "step_id": "n1",
                "tool": "send",
                "status": "mined",
                "hash": tx_hash,
                "note": f"accidental key {leaked_priv_key}",
            }
        ],
        logs=[f"broadcast tx {tx_hash}", f"leaked {leaked_priv_key}"],
    )
    assert rec["signed"][0]["hash"] == tx_hash
    # Real 32-byte private keys elsewhere are still redacted
    assert leaked_priv_key not in rec["request"]
    assert "[REDACTED:hex_private_key]" in rec["request"]
    assert leaked_priv_key not in rec["signed"][0]["note"]
    assert "[REDACTED:hex_private_key]" in rec["signed"][0]["note"]
    assert leaked_priv_key not in rec["logs"][1]
    assert "[REDACTED:hex_private_key]" in rec["logs"][1]


def test_fl051_configured_secret_still_redacted_even_in_signed_hash():
    secret_hex = "0x" + "ef" * 32
    rec = build_and_scrub_run_record(
        run_id="run-fl051-secret",
        started_at=datetime.now(timezone.utc),
        duration_ms=10.0,
        request_text="Send 0.01 ETH",
        outcome="signed",
        secret_values=(secret_hex,),
        signed=[{"step_id": "n1", "tool": "send", "status": "mined", "hash": secret_hex}],
    )
    assert rec["signed"][0]["hash"] == "[REDACTED]"


# ---------------------------------------------------------------------------
# FL-056: run record request masks contact names consistently every time
# ---------------------------------------------------------------------------


def test_fl056_untagged_or_case_mismatched_contact_name_never_leaks():
    book = {
        "Shallini": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8",
        "Nikhil": "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC",
    }
    # Case 1: no dict_entries (e.g. run failed before tagging)
    rec_untagged = build_and_scrub_run_record(
        run_id="run-fl056-untagged",
        started_at=datetime.now(timezone.utc),
        duration_ms=5.0,
        request_text="Send some ETH to Shallini.",
        outcome="error",
        address_book=book,
    )
    assert "shallini" not in rec_untagged["request"].lower()
    assert "<Shallini>" not in rec_untagged["request"]
    assert "<contact_1>" in rec_untagged["request"]

    # Case 2: dict_entries has lowercase value while book has title case
    rec_case = build_and_scrub_run_record(
        run_id="run-fl056-case",
        started_at=datetime.now(timezone.utc),
        duration_ms=5.0,
        request_text="Send some ETH to Shallini.",
        outcome="done",
        address_book=book,
        dict_entries=[
            DictEntry(placeholder="<person_1>", value="shallini", type="person", origin="user")
        ],
    )
    assert "shallini" not in rec_case["request"].lower()
    assert "<person_1>" in rec_case["request"]


def test_fl056_finalize_prefers_masked_request_from_tracking():
    book = {"Shallini": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"}
    tracking = RunTracking(
        run_id="run-fl056-masked",
        prompt=SimpleNamespace(text="Send 0.01 ETH to Shallini.", account="0x" + "11" * 20, preview=False),
        recorder=EgressRecorder(),
    )
    tracking.masked_request = "Send <amount_1> <currency_1> to <person_1>."
    tracking.dict_entries = [
        DictEntry(placeholder="<amount_1>", value="0.01", type="amount", origin="user"),
        DictEntry(placeholder="<person_1>", value="Shallini", type="person", origin="user"),
    ]
    rec = finalize_and_save_run_record(
        tracking,
        address_book=book,
        secret_values=(),
    )
    assert rec["request"] == "Send <amount_1> <currency_1> to <person_1>."
    assert "shallini" not in rec["request"].lower()


# ---------------------------------------------------------------------------
# FL-093: non_english refusal uses non-English wording, not injection wording
# ---------------------------------------------------------------------------


def test_fl093_non_english_refusal_message():
    expected = (
        "This document isn't in English. Only English documents can be read, "
        "to keep hidden instructions out."
    )
    msg_doc = friendly_error_message(
        "injection_blocked",
        "Blocked suspicious content in doc (non_english).",
        module="screening",
    )
    assert msg_doc == expected

    msg_undetected = friendly_error_message(
        "injection_blocked",
        "Blocked suspicious content in doc (language_detection_failed).",
        module="screening",
    )
    assert msg_undetected == expected


def test_fl093_real_injection_still_uses_injection_wording():
    msg = friendly_error_message(
        "injection_blocked",
        "Blocked suspicious content in doc (rule_match).",
        module="screening",
    )
    assert "override your instructions" in msg.lower()
