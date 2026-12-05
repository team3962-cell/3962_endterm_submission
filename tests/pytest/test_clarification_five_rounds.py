"""Up to five clarification questions per request (MAX_CLARIFICATION_ROUNDS = 5)."""
from __future__ import annotations

import pytest

from access_layer.app.session import MAX_CLARIFICATION_ROUNDS
from access_layer.core.errors import ModuleError
from access_layer.front.tagger import MAX_REQUEST_CHARS, tag_request


def _line(n: int, question: str, answer: str) -> str:
    return f'[clarification {n}] The assistant asked: "{question}" The user answered: "{answer}"'


def test_limit_is_five():
    assert MAX_CLARIFICATION_ROUNDS == 5


def test_answer_to_fifth_question_is_the_users_own_value():
    lines = ["send"] + [_line(i, f"question {i}?", f"answer {i}") for i in range(1, 5)]
    lines.append(_line(5, "how much ETH?", "0.25 ETH"))
    res = tag_request("\n".join(lines), {})
    by_ph = {e.placeholder: e for e in res.entries}
    assert by_ph["<amount_1>"].origins == {"user"}
    assert by_ph["<currency_1>"].origins == {"user"}


def test_clarification_lines_do_not_count_towards_request_limit():
    filler = "please send the usual payment to my friend today. "
    typed = ("send " + filler * (MAX_REQUEST_CHARS // len(filler)))[: MAX_REQUEST_CHARS - 10]
    answer = ("it is for the monthly rent and nothing else. " * 10)[:400]
    answers = [_line(i, f"question {i}?", answer) for i in range(1, 6)]
    combined = "\n".join([typed, *answers])
    assert len(combined) > MAX_REQUEST_CHARS
    tag_request(combined, {})  # no request_too_long


def test_typed_text_over_limit_is_still_refused():
    typed = "send " + "x" * MAX_REQUEST_CHARS
    with pytest.raises(ModuleError) as exc_info:
        tag_request("\n".join([typed, _line(1, "who?", "Alice")]), {})
    assert exc_info.value.code == "request_too_long"

