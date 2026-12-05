"""Deterministic product guard enforcing deletion-only and protected-token invariants."""
from __future__ import annotations

from dataclasses import dataclass

from harness.text_utils import (
    extract_protected_sequence,
    is_subsequence,
    token_texts,
)


@dataclass(frozen=True)
class GuardResult:
    guarded_output: str
    guard_triggered: bool
    rule1_violated: bool
    rule2_violated: bool
    reason: str


def check_rule1_deletion_only(input_text: str, output_text: str) -> bool:
    """Return True iff `output_text` only deletes tokens from `input_text` (no additions, rewrites, or reorderings)."""
    in_toks = token_texts(input_text)
    out_toks = token_texts(output_text)
    return is_subsequence(out_toks, in_toks)


def check_rule2_protected_tokens(input_text: str, output_text: str) -> bool:
    """Return True iff every placeholder, user/paste mark, and attached line survives unchanged."""
    in_prot = extract_protected_sequence(input_text)
    out_prot = extract_protected_sequence(output_text)
    return (
        in_prot["placeholders"] == out_prot["placeholders"]
        and in_prot["marks"] == out_prot["marks"]
        and in_prot["attached_lines"] == out_prot["attached_lines"]
    )


def apply_guard(input_text: str, raw_output: str) -> GuardResult:
    """Apply the product guard; fall back to `input_text` if Rule 1 or Rule 2 fails."""
    if not isinstance(raw_output, str) or not raw_output.strip():
        return GuardResult(
            guarded_output=input_text,
            guard_triggered=True,
            rule1_violated=True,
            rule2_violated=not check_rule2_protected_tokens(input_text, ""),
            reason="empty_output",
        )

    r1_ok = check_rule1_deletion_only(input_text, raw_output)
    r2_ok = check_rule2_protected_tokens(input_text, raw_output)
    reasons: list[str] = []
    if not r1_ok:
        reasons.append("rule1_addition_or_rewrite")
    if not r2_ok:
        reasons.append("rule2_protected_token_violation")

    if reasons:
        return GuardResult(
            guarded_output=input_text,
            guard_triggered=True,
            rule1_violated=not r1_ok,
            rule2_violated=not r2_ok,
            reason=";".join(reasons),
        )
    return GuardResult(
        guarded_output=raw_output,
        guard_triggered=False,
        rule1_violated=False,
        rule2_violated=False,
        reason="ok",
    )
