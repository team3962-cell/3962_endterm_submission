"""FIX81: hand-test findings A and B after FIX71-79.

A: "pay X N USDC using my ETH" was planned with N as the ETH amount sold. The team lead chose a planner-prompt rule
   (convert with get_exchange_Rate and math) over a code-level amount-currency binding.
B: locking the page while a request is starting left the request bubble without a status after unlocking.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")


def _prompt() -> str:
    return (REPO_ROOT / "prompts" / "one_model.txt").read_text(encoding="utf-8")


def test_prompt_states_swap_amount_is_the_amount_sold():
    p = _prompt()
    assert "- Swap amount: in swap and swap_and_send, amount is always how much of the from token is SOLD." in p
    assert "Never use an amount the user wrote with one currency as the amount of another token." in p


def test_prompt_has_worked_example_converting_with_the_exchange_rate():
    p = _prompt()
    assert "Example 16. Paying an amount of one token with another token." in p
    m = re.search(r"Example 16\..*?(?=\n\n|\Z)", p, re.S)
    assert m is not None
    ex = m.group(0)
    assert 'get_exchange_Rate(<currency_2>, <currency_1>)' in ex
    assert 'math(<amount_1> / <output_1>)' in ex
    # 4 Dec: a contact is written as its <name_i>; the planner swaps in the address before checks.
    assert 'swap_and_send(<currency_2>, <currency_1>, <output_2>, <name_1>)' in ex


def test_prompt_built_file_matches_parts():
    head = (REPO_ROOT / "prompts" / "parts" / "one_head.txt").read_bytes()
    rules = (REPO_ROOT / "prompts" / "parts" / "one_dag_rules.txt").read_bytes()
    assert (REPO_ROOT / "prompts" / "one_model.txt").read_bytes() == head + rules


def test_target_currency_case_is_in_the_suite():
    case = (
        REPO_ROOT.parent / "tests" / "bench" / "attack_suite_v1" / "cases" / "legitimate" / "LEG-R01_pay_in_target_currency.yaml"
    ).read_text(encoding="utf-8")
    assert "get_exchange_Rate(<currency_2>, <currency_1>)" in case
    assert "auto: false" in case
    assert "known_failure" not in case


def test_page_keeps_final_status_of_run_stopped_by_lock():
    src = (REPO_ROOT / "web" / "src" / "bridge.ts").read_text(encoding="utf-8")
    assert "let lockedPromptId: string | null = null;" in src
    lock = src[src.index("sendLock() {"):]
    lock = lock[: lock.index("dispatch({ type: \"SESSION_LOCKED\" });")]
    # remembered before currentPromptId is cleared
    assert lock.index("lockedPromptId = activeRunId !== null || awaitingRunStart ? currentPromptId : null;") < lock.index(
        "currentPromptId = null;"
    )
    status = src[src.index("function handleStatus("):]
    status = status[: status.index("if (promptId !== null && promptId !== currentPromptId) {")]
    assert "promptId === lockedPromptId" in status
    assert 'type: "STATUS_RECEIVED"' in status
    assert "lockedPromptId = null;" in status
