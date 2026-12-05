"""Prompt complexity scorer for local-vs-cloud planner routing.

Purpose:
    Compute `complexity(tagged)` as the number of distinct placeholders in the
    `<user>` block (attachment ids such as `<doc_1>` count as placeholders)
    plus the number of condition-phrase matches in the `<user>` block, using
    the exact phrase list and regex rule from `bench/scripts/extract_complexity.py`.

Inputs / Outputs:
    - complexity(tagged: TaggedRequest) -> int

Failure codes (ModuleError with module="front.complexity"):
    - bad_input: `tagged` is not a TaggedRequest.
"""
from __future__ import annotations

import re

from ..core import ModuleError
from .tagger import TaggedRequest

MOD = "front.complexity"

PLACEHOLDER_RE = re.compile(r"<([a-zA-Z][a-zA-Z0-9_]*_\d+)>")
USER_TAG_RE = re.compile(r"<user>(.*?)</user>", re.IGNORECASE | re.DOTALL)

CONDITION_PHRASES: tuple[str, ...] = (
    "else if",
    "if",
    "else",
    "otherwise",
    "whether",
    "in every case",
    "more than",
    "above",
    "exceeds",
    "at least",
    "below",
    "less than",
    "then",
    "afterwards",
    "what is left",
    "split",
    "equally",
)


def _build_phrase_regex(phrases: tuple[str, ...]) -> re.Pattern[str]:
    ordered = sorted(phrases, key=lambda p: (-len(p.split()), -len(p)))
    alts = [r"\s+".join(re.escape(tok) for tok in phrase.split()) for phrase in ordered]
    return re.compile(r"\b(?:" + "|".join(alts) + r")\b", re.IGNORECASE)


CONDITION_WORDS_RE = _build_phrase_regex(CONDITION_PHRASES)


def _extract_user_text(text: str) -> str:
    matches = USER_TAG_RE.findall(text or "")
    if matches:
        return "\n".join(matches)
    return text or ""


def complexity(tagged: TaggedRequest) -> int:
    """Return distinct placeholders plus condition-phrase matches in the <user> block."""
    if not isinstance(tagged, TaggedRequest):
        raise ModuleError(MOD, "bad_input", "tagged must be a TaggedRequest")
    user_inner = _extract_user_text(tagged.text)
    unique_placeholders = dict.fromkeys(f"<{m}>" for m in PLACEHOLDER_RE.findall(user_inner))
    cond_matches = CONDITION_WORDS_RE.findall(user_inner)
    return len(unique_placeholders) + len(cond_matches)
