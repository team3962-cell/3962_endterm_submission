# Source: reference_experiments/Code Experiments/placeholder_validator.py (15 Nov 2026)

"""
placeholder_validator.py -- Module 6 (Deterministic Placeholder & Provenance Validator)
=======================================================================================
1. Verifies that every placeholder in LLM Call #1's YAML output (<PERSON_1>, <CRYPTO_1>,
   <NUMBER_1>, etc.) exists as a key in the Pseudonymizer Dict.
2. Catches dropped brackets (e.g. `PERSON_1` or `person_1` instead of `<PERSON_1>`)
   and dropped indices (e.g. `<PERSON>` instead of `<PERSON_1>`) WITHOUT falsely
   rejecting normal English words like "person" or "name" in prose.

"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

import yaml

# Known placeholder prefixes (case-insensitive)
DEFAULT_PREFIXES = (
    "crypto_address",
    "ens",
    "amount",
    "number",
    "currency",
    "url",
    "name",
    "email",
    "phone",
    "doc",
    "option",
    "output",
)
# Allowed provenance tags in strings
ALLOWED_SOURCE_TAGS = (
    "user",
    "paste",
    "pasted_content",
    "doc",
    "document",
    "web",
    "websearch_untrusted",
)
# Runtime DAG output references allowed in downstream tool arguments
DAG_OUTPUT_RE = re.compile(r"^<OUTPUT_\d+>$", re.IGNORECASE)

# Matches angle-bracket tags: <PERSON_1>, <PERSON>, <unknown_3>
_ANGLE_TAG_RE = re.compile(r"<([A-Za-z][A-Za-z0-9_]*)>")
# Matches unbracketed prefix_N tokens in case the LLM forgot angle brackets: person_1, CRYPTO_2
_BARE_PLACEHOLDER_RE = re.compile(r"(?<![<A-Za-z0-9_])([A-Za-z]+(?:_[A-Za-z]+)*)_(\d+)(?![>A-Za-z0-9_])")


@dataclass
class Violation:
    path: str
    tag: str
    reason: str


class PlaceholderValidationError(ValueError):
    pass


@dataclass
class ValidationResult:
    valid: bool
    violations: list[Violation] = field(default_factory=list)
    parse_error: str | None = None
    table: Any = None

    def __bool__(self) -> bool:
        return self.valid

    @property
    def user_message(self) -> str:
        return "" if self.valid else "The assistant produced an invalid reference. Please try again."

    def summary(self) -> str:
        if self.parse_error:
            return f"INVALID: YAML parse error: {self.parse_error}"
        if self.valid:
            return "VALID"
        return "INVALID: " + "; ".join(
            f"{v.path}: '{v.tag}' ({v.reason})" for v in self.violations
        )

    def raise_if_invalid(self) -> Any:
        if not self.valid:
            raise PlaceholderValidationError(self.summary())
        return self.table


def _normalize_key_set(pseudonym_dict: Mapping[str, Any] | Iterable[str]) -> set[str]:
    """Normalizes Dict keys so both '<PERSON_1>' and 'person_1' map cleanly."""
    raw_keys = pseudonym_dict.keys() if isinstance(pseudonym_dict, Mapping) else pseudonym_dict
    norm = set()
    for k in raw_keys:
        k_str = str(k).strip()
        norm.add(k_str)
        if not k_str.startswith("<"):
            norm.add(f"<{k_str.upper()}>")
    return norm


def _extract_prefixes(keys: Iterable[str], extra: Iterable[str]) -> set[str]:
    prefixes = {p.lower() for p in extra}
    for k in keys:
        clean = k.strip("<>").lower()
        clean = re.sub(r"_?\d+$", "", clean)
        if clean:
            prefixes.add(clean)
    return prefixes


def _check_string(
    text: str,
    path: str,
    valid_keys: set[str],
    prefixes: set[str],
    allow_dag_outputs: bool,
    out: list[Violation],
) -> None:
    # 1. Check all angle-bracketed tokens <...>
    for m in _ANGLE_TAG_RE.finditer(text):
        full_tag = m.group(0)
        inner = m.group(1)

        if allow_dag_outputs and DAG_OUTPUT_RE.match(full_tag):
            continue

        # Allow provenance tags if they appear in sources
        if inner.lower() in ALLOWED_SOURCE_TAGS:
            continue

        if full_tag in valid_keys or inner in valid_keys:
            continue

        # Check if it's a bare prefix missing its index like <PERSON> or <CRYPTO>
        if inner.lower() in prefixes:
            out.append(Violation(path, full_tag, "placeholder missing its numeric index"))
        else:
            out.append(Violation(path, full_tag, "not a key in pseudonymizer Dict"))

    # 2. Check for unbracketed placeholder tokens (e.g. LLM wrote `PERSON_1` instead of `<PERSON_1>`)
    for m in _BARE_PLACEHOLDER_RE.finditer(text):
        full_tok = m.group(0)
        prefix_part = m.group(1).lower()
        if prefix_part in prefixes:
            if full_tok not in valid_keys:
                out.append(
                    Violation(
                        path,
                        full_tok,
                        "unbracketed or unknown placeholder (must match Dict key exactly, e.g. <PREFIX_N>)",
                    )
                )


def _walk(node: Any, path: str, check) -> None:
    if isinstance(node, str):
        check(node, path)
    elif isinstance(node, Mapping):
        for k, v in node.items():
            _walk(v, f"{path}.{k}" if path else str(k), check)
    elif isinstance(node, (list, tuple)):
        for i, v in enumerate(node):
            _walk(v, f"{path}[{i}]", check)


def validate_placeholders(
    llm_output: str | Any,
    pseudonym_dict: Mapping[str, Any] | Iterable[str],
    *,
    extra_prefixes: Iterable[str] = DEFAULT_PREFIXES,
    allow_dag_outputs: bool = True,
) -> ValidationResult:
    if isinstance(llm_output, str):
        try:
            parsed = yaml.safe_load(llm_output)
        except yaml.YAMLError as e:
            return ValidationResult(False, parse_error=str(e))
    else:
        parsed = llm_output

    valid_keys = _normalize_key_set(pseudonym_dict)
    prefixes = _extract_prefixes(valid_keys, extra_prefixes)
    violations: list[Violation] = []

    _walk(
        parsed,
        "",
        lambda s, p: _check_string(s, p, valid_keys, prefixes, allow_dag_outputs, violations),
    )
    ok = not violations
    return ValidationResult(valid=ok, violations=violations, table=parsed if ok else None)


if __name__ == "__main__":
    # Works seamlessly with Pseudonymizer's <PERSON_1>, <CRYPTO_1>, <NUMBER_1> keys
    D = {
        "<PERSON_1>": {"value": "Bob", "sources": ["<user>"]},
        "<PERSON_2>": {"value": "Alice", "sources": ["<user>"]},
        "<CRYPTO_1>": {"value": "0x1234567890123456789012345678901234567890", "sources": ["<user>"]},
        "<NUMBER_1>": {"value": "5", "sources": ["<user>"]},
    }

    good_yaml = """
thought: Resolve the person name and send the amount to <PERSON_1> then divide by 3
tasks:
  - task: Send <NUMBER_1> ETH to <CRYPTO_1>
    tools: transfer
    sources: [user]
  - task: Split <OUTPUT_1> / 3 for <PERSON_2>
    tools: math
    sources: [user]
"""
    bad_missing_index = good_yaml.replace("<CRYPTO_1>", "<CRYPTO>")
    bad_hallucinated = good_yaml.replace("<PERSON_2>", "<PERSON_3>")
    bad_dropped_brackets = good_yaml.replace("<PERSON_1>", "PERSON_1")

    for label, y in [
        ("good (with English 'person'/'name' + / 3)", good_yaml),
        ("missing index (<CRYPTO>)", bad_missing_index),
        ("hallucinated (<PERSON_3>)", bad_hallucinated),
        ("dropped brackets (PERSON_1)", bad_dropped_brackets),
    ]:
        print(f"{label:42s} -> {validate_placeholders(y, D).summary()}")
