"""One-model planner driver: tagged request (+ manifest) -> turns -> validated DAG.

Purpose:
    Orchestrate the single-model planning protocol (`prompts/one_model.txt`) over
    local and optional cloud `LlmCall` callables, routing by `complexity(tagged)`
    against `threshold` and escalating once from local to cloud on `plan_failed`
    or `too_many_turns` (never on `planner_error`). Resolves every contact
    (`<name_i>`) from `address_book` in code before the model is called: the
    model writes `<name_i>` where an address is needed and the DAG is rewritten
    to the contact's `<crypto_address_j>` before any check (no lookup turn since
    4 Dec; a model that still sends `action: lookup` gets the same answer). Only placeholders, manifest lines, and tagged `<user>` text ever
    reach either model; attachment contents and Dict values never leave local
    execution.

Inputs / Outputs:
    - PlanResult(nodes, entries, dag_text, transcript, used, complexity)
    - plan(tagged, address_book, llm, choose, *, cloud_llm=None, threshold=5) -> PlanResult

Failure codes (ModuleError with module="front.planner"):
    - bad_input: invalid arguments, non-callable callbacks, or duplicate entry placeholder.
    - duplicate_contact: address_book contains entries that collide after trim/case normalization.
    - unknown_contact: requested contact is not in address_book (or model reported unknown_contact).
    - cloud_declined: user denied or did not answer the cloud-model confirmation prompt.
    - missing_prompt: `prompts/one_model.txt` could not be read from disk.
    - bad_address: matched `address_book` entry fails `check_address`.
    - no_choice: `choose` returned None or raised a non-ModuleError exception.
    - invalid_choice: `choose` returned an option that was not offered.
    - planner_error: model returned `action: error` with a known non-contact error code.
    - too_many_turns: planner exceeded 6 turns without a DAG or error.
    - plan_failed: a planner turn or DAG failed validation twice.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Collection, Any, Callable, Literal

import yaml
from pydantic import BaseModel, Field

from .. import screening
from ..core import ModuleError
from ..core.abi import check_address
from ..dag import DictEntry, Node, check_dag, parse_call, parse_dag
from .complexity import complexity as compute_complexity
from .ens_lookup import resolve_tagged_ens
from .llm import LlmCall, notify_llm_call, suppress_llm_observer
from .tagger import TaggedRequest

log = logging.getLogger("access_layer.front.planner")
MOD = "front.planner"
MAX_PLANNER_TURNS = 6
ALLOWED_ERROR_CODES = frozenset({
    "ambiguous_prompt",
    "unknown_contact",
    "forbidden_flow",
    "needs_explicit_steps",
    "unsupported_action",
})
_PROMPTS_DIR = Path(__file__).resolve().parents[3] / "prompts"
_PH_RE = re.compile(r"<([a-z][a-z_]*)_(\d+)>")
_ADDR_PH_RE = re.compile(r"^<crypto_address_(\d+)>$")
_FENCE_OPEN_RE = re.compile(r"^```(?:ya?ml)?[ \t]*$", re.IGNORECASE)
_USER_BLOCK_RE = re.compile(r"<user>(.*?)</user>", re.DOTALL)
_PASTE_BLOCK_RE = re.compile(r"<paste>.*?</paste>", re.DOTALL)
_LOOKUP_CALL_RE = re.compile(r"^\s*check_registry\s*\(\s*(.+?)\s*\)\s*$")
_BARE_WORD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_'-]*$")


class PlanResult(BaseModel):
    nodes: list[Node]
    entries: list[DictEntry]
    dag_text: str
    transcript: list[dict[str, str]] = Field(default_factory=list)
    used: Literal["local", "cloud"] = "local"
    complexity: int = 0
    preview: bool = False


class _TurnError(Exception):
    """Internal failure for a single invalid model turn before retry."""


def _load_prompt(filename: str) -> str:
    path = _PROMPTS_DIR / filename
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ModuleError(MOD, "missing_prompt", f"cannot read prompt file {filename}: {exc}") from exc


def prompt_without_tools(prompt: str, disabled: Collection[str]) -> str:
    """Drop disabled tools' rows from the tool table and name them as turned off (Settings -> Tools)."""
    off = sorted(set(disabled))
    if not off:
        return prompt
    lines = prompt.split("\n")
    kept = [ln for ln in lines if not any(ln.startswith(f"  {t}(") for t in off)]
    out = "\n".join(kept)
    note = (
        "Turned off by the user in Settings -> Tools (never use them; if the request needs one, reply with "
        "error unsupported_action and say it is turned off in Settings -> Tools): " + ", ".join(off) + "\n"
    )
    marker = "\nArgument sources and constraints:"
    return out.replace(marker, "\n" + note + marker, 1) if marker in out else out + "\n" + note


def _unwrap_yaml_fence(text: str) -> str:
    stripped = text.strip()
    lines = stripped.splitlines()
    if len(lines) >= 2 and _FENCE_OPEN_RE.match(lines[0].strip()) and lines[-1].strip() == "```":
        inner = "\n".join(lines[1:-1])
        if "```" not in inner:
            return inner
    return stripped


def _parse_yaml_dict(raw_reply: str) -> tuple[dict[str, Any], str]:
    if not isinstance(raw_reply, str) or not raw_reply.strip():
        raise _TurnError("model returned empty or non-string reply")
    yaml_text = _unwrap_yaml_fence(raw_reply)
    try:
        data = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise _TurnError(f"invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise _TurnError(f"expected a YAML mapping, got {type(data).__name__}")
    return data, yaml_text


def _iter_strings(obj: Any):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _iter_strings(k)
            yield from _iter_strings(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_strings(item)


def _check_known_placeholders(
    obj: Any,
    entries_by_ph: dict[str, DictEntry],
    *,
    allow_output: bool = False,
    attachment_ids: set[str] | frozenset[str] = frozenset(),
) -> None:
    for s in _iter_strings(obj):
        for m in _PH_RE.finditer(s):
            ph = m.group(0)
            if allow_output and m.group(1) == "output":
                continue
            if ph in entries_by_ph or ph in attachment_ids:
                continue
            raise _TurnError(f"unknown placeholder {ph}")


def _next_address_placeholder(entries_by_ph: dict[str, DictEntry]) -> str:
    max_idx = 0
    for ph in entries_by_ph:
        m = _ADDR_PH_RE.match(ph)
        if m:
            max_idx = max(max_idx, int(m.group(1)))
    return f"<crypto_address_{max_idx + 1}>"


def _add_resolved_address(
    addr: str,
    name_ph: str,
    entries: list[DictEntry],
    entries_by_ph: dict[str, DictEntry],
    resolved_by_name: dict[str, str],
) -> str:
    try:
        checked = check_address(addr, f"address book entry for {name_ph}")
    except ModuleError as exc:
        raise ModuleError(
            MOD, "bad_address", f"invalid address in address_book for {name_ph}", {"placeholder": name_ph}
        ) from exc
    ph = _next_address_placeholder(entries_by_ph)
    entry = DictEntry(placeholder=ph, value=checked, origins={"address_book"})
    entries.append(entry)
    entries_by_ph[ph] = entry
    resolved_by_name[name_ph] = ph
    return ph


def _preresolve_contacts(
    exact_book: dict[str, tuple[str, str]],
    entries: list[DictEntry],
    entries_by_ph: dict[str, DictEntry],
    resolved_by_name: dict[str, str],
) -> None:
    """Give every `<name_i>` its address-book address before planning (4 Dec: no lookup turn).

    The tagger masks only address-book names as `<name_i>`, and matching is exact and case-insensitive
    with no duplicates, so the answer is fixed: the model never needs to ask for it.
    """
    for entry in list(entries):
        if not re.fullmatch(r"<name_\d+>", entry.placeholder) or entry.placeholder in resolved_by_name:
            continue
        if not isinstance(entry.value, str) or not entry.value.strip():
            continue
        match = exact_book.get(entry.value.strip().lower())
        if match is not None:
            _add_resolved_address(match[1], entry.placeholder, entries, entries_by_ph, resolved_by_name)


def _replace_unquoted_names(call: str, resolved_by_name: dict[str, str]) -> str:
    """Replace `<name_i>` outside quoted strings with its resolved `<crypto_address_j>`."""
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(call):
        ch = call[i]
        if quote is not None:
            out.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "<":
            m = _PH_RE.match(call, i)
            if m is not None and m.group(1) == "name" and m.group(0) in resolved_by_name:
                out.append(resolved_by_name[m.group(0)])
                i = m.end()
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _names_to_addresses(nodes: list[Node], resolved_by_name: dict[str, str]) -> list[Node]:
    """The model writes a contact as `<name_i>`; every check and tool after planning sees its address.

    `check_registry(<name_i>)` (an address-book question) and names inside quoted strings (a web
    search the user asked for, which the app confirms before sending) keep the name.
    """
    if not resolved_by_name:
        return nodes
    out: list[Node] = []
    for n in nodes:
        try:
            pc = parse_call(n.call)
        except ModuleError:
            out.append(n)
            continue
        if pc.tool == "check_registry":
            out.append(n)
            continue
        new_call = _replace_unquoted_names(n.call, resolved_by_name)
        out.append(n if new_call == n.call else n.model_copy(update={"call": new_call}))
    return out


def _render_question_for_user(question: str, entries_by_ph: dict[str, DictEntry]) -> str:
    return _PH_RE.sub(
        lambda m: str(entries_by_ph[m.group(0)].value) if m.group(0) in entries_by_ph else m.group(0),
        question,
    )


def render_question_for_user(question: str, entries_by_ph: dict[str, DictEntry]) -> str:
    """Render placeholders in *question* back to user-facing values using *entries_by_ph*."""
    return _render_question_for_user(question, entries_by_ph)


_FORBIDDEN_MISSING_TOKENS: tuple[str, ...] = (
    "<paste>",
    "</paste>",
    "<user>",
    "</user>",
    "<registry>",
    "</registry>",
    "<choice>",
    "</choice>",
    "[attached:",
    "[clarification",
)
_MISSING_URL_RE = re.compile(r"https?://", re.IGNORECASE)
_MISSING_RAW_ADDR_RE = re.compile(r"0[xX][0-9a-fA-F]{40}")


def build_clarification_question(
    missing: Any,
    entries: list[DictEntry],
) -> str | None:
    """Validate *missing* from an ``ambiguous_prompt`` error and build the question text, or return ``None``."""
    if not isinstance(missing, str):
        return None
    if "\n" in missing or "\r" in missing:
        return None
    trimmed = missing.strip()
    if not trimmed:
        return "I need one more detail. What exactly should I do?"
    if len(trimmed) > 200:
        return None
    lower = trimmed.lower()
    if any(tok in lower for tok in _FORBIDDEN_MISSING_TOKENS):
        return None
    if _MISSING_URL_RE.search(trimmed) is not None:
        return None
    if _MISSING_RAW_ADDR_RE.search(trimmed) is not None:
        return None
    entries_by_ph = {e.placeholder: e for e in entries}
    for match in _PH_RE.finditer(trimmed):
        if match.group(0) not in entries_by_ph:
            return None
    remainder = _PH_RE.sub(
        lambda m: "" if m.group(0) in entries_by_ph else m.group(0),
        trimmed,
    )
    if "<" in remainder or ">" in remainder:
        return None
    rendered = _render_question_for_user(trimmed, entries_by_ph)
    return f"I need one more detail: {rendered}"


def _call_with_retry(
    llm: LlmCall,
    messages: list[dict[str, str]],
    transcript: list[dict[str, str]],
    validator: Callable[[str], Any],
    retry_hint: str,
    *,
    slot: str | None = None,
) -> Any:
    first_err: str | None = None
    for attempt in range(2):
        call_messages = [dict(m) for m in messages]
        notify_llm_call(
            url=getattr(llm, "base_url", None),
            messages=call_messages,
            slot=slot,
            purpose="planning",
        )
        with suppress_llm_observer():
            reply = llm(call_messages)
        if not isinstance(reply, str):
            err_msg = "LLM returned non-string reply"
            reply_for_log = repr(reply)
        else:
            reply_for_log = reply
            try:
                result = validator(reply)
                msg = {"role": "assistant", "content": reply}
                messages.append(msg)
                transcript.append(msg)
                return result
            except _TurnError as exc:
                err_msg = str(exc)

        bad_msg = {"role": "assistant", "content": reply_for_log}
        fix_msg = {
            "role": "user",
            "content": f"Your previous output was invalid: {err_msg}. {retry_hint}",
        }
        messages.append(bad_msg)
        messages.append(fix_msg)
        transcript.append(bad_msg)
        transcript.append(fix_msg)

        if attempt == 0:
            first_err = err_msg
        else:
            log.warning("planner output failed twice: (1) %s; (2) %s", first_err, err_msg)
            raise ModuleError(
                MOD,
                "plan_failed",
                "The model could not plan this request. Try rephrasing it.",
                {"errors": [first_err, err_msg]},
            )
    raise AssertionError("unreachable")


def _extract_typed_text(tagged_text: str) -> str:
    m = _USER_BLOCK_RE.search(tagged_text)
    inner = m.group(1) if m else tagged_text
    return _PASTE_BLOCK_RE.sub(" ", inner)


_NO_CONTACT_SENTENCE_RE = re.compile(r"No contact named (.+?) in your address book\.?", re.DOTALL)


def _typed_by_user(name: str, typed_text: str, entries_by_ph: dict[str, DictEntry]) -> bool:
    """True if `name` (at most 40 characters, one line) appears as whole words in the user's typed text."""
    if len(name) > 40 or "\n" in name or "\r" in name:
        return False
    rendered = _render_question_for_user(typed_text, entries_by_ph)
    words = [re.escape(w) for w in name.split()]
    if not words:
        return False
    pattern = r"(?<![A-Za-z0-9_])" + r"\s+".join(words) + r"(?![A-Za-z0-9_])"
    return re.search(pattern, rendered, re.IGNORECASE) is not None


def _unknown_contact_from_lookup(item: str, typed_text: str) -> str | None:
    m_call = _LOOKUP_CALL_RE.fullmatch(item)
    if not m_call or not typed_text:
        return None
    inner = m_call.group(1).strip()
    if inner.startswith("<") and inner.endswith(">"):
        return None
    candidate: str | None = None
    try:
        pc = parse_call(item)
    except ModuleError:
        pc = None
    if pc is not None and pc.tool == "check_registry" and len(pc.args) == 1 and pc.args[0].kind == "string":
        candidate = pc.args[0].raw.strip()
    elif _BARE_WORD_RE.fullmatch(inner):
        candidate = inner
    if not candidate:
        return None
    pat_exact = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(candidate)}(?![A-Za-z0-9_])")
    m_word = pat_exact.search(typed_text)
    if m_word is None:
        pat_ci = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(candidate)}(?![A-Za-z0-9_])", re.IGNORECASE)
        m_word = pat_ci.search(typed_text)
    if m_word is None:
        return None
    return m_word.group(0)


def _validate_turn(
    raw_reply: str,
    entries: list[DictEntry],
    entries_by_ph: dict[str, DictEntry],
    pending_options: dict[str, dict[str, tuple[str, str]]],
    attachment_ids: set[str],
    typed_text: str = "",
    resolved_by_name: dict[str, str] | None = None,
) -> tuple[str, Any]:
    doc, yaml_text = _parse_yaml_dict(raw_reply)
    action = doc.get("action")

    if action == "lookup":
        if set(doc) - {"action", "calls"}:
            raise _TurnError("unexpected keys in lookup")
        calls = doc.get("calls")
        if not isinstance(calls, list) or not calls:
            raise _TurnError("lookup requires a non-empty calls list")
        for item in calls:
            if not isinstance(item, str):
                raise _TurnError("each lookup call must be a string")
            unknown_name = _unknown_contact_from_lookup(item, typed_text)
            if unknown_name is not None:
                raise ModuleError(
                    MOD,
                    "unknown_contact",
                    f'No contact named "{unknown_name}" in your address book.',
                    {"name": unknown_name, "lookup_call": item},
                )
        name_limit = sum(1 for ph in entries_by_ph if re.match(r"^<name_\d+>$", ph))
        if len(calls) > name_limit:
            raise _TurnError(
                f"lookup names {len(calls)} calls, but request has only {name_limit} <name_k> "
                f"{'entry' if name_limit == 1 else 'entries'} (limit: {name_limit})"
            )
        for item in calls:
            for m in _PH_RE.finditer(item):
                if m.group(1) == "name" and int(m.group(2)) > name_limit:
                    raise _TurnError(
                        f"lookup names <name_{m.group(2)}>, but request has only {name_limit} <name_k> "
                        f"{'entry' if name_limit == 1 else 'entries'} (limit: {name_limit})"
                    )
        _check_known_placeholders(calls, entries_by_ph)
        names: list[str] = []
        for item in calls:
            try:
                pc = parse_call(item)
            except ModuleError as exc:
                raise _TurnError(f"invalid lookup call {item!r}: {exc.message}") from exc
            if (
                pc.tool != "check_registry"
                or len(pc.args) != 1
                or pc.args[0].kind != "placeholder"
                or pc.args[0].ptype != "name"
            ):
                raise _TurnError(f"lookup call must be check_registry(<name_i>), got {item!r}")
            ph = pc.args[0].raw
            if ph not in entries_by_ph:
                raise _TurnError(f"unknown placeholder {ph}")
            names.append(ph)
        return "lookup", {"names": names}

    if action == "ask_user":
        raise _TurnError("ask_user is not supported; contacts match only on exact name")

    if action == "error":
        if set(doc) - {"action", "error", "missing"}:
            raise _TurnError("unexpected keys in error")
        err_code = doc.get("error")
        missing = doc.get("missing", "")
        if not isinstance(err_code, str) or not err_code.strip():
            raise _TurnError("error requires a non-empty error code")
        code = err_code.strip()
        if code not in ALLOWED_ERROR_CODES:
            raise _TurnError(f"unsupported error code {code!r}")
        if not isinstance(missing, str):
            raise _TurnError("missing must be a string")
        try:
            _check_known_placeholders(missing, entries_by_ph, attachment_ids=attachment_ids)
        except _TurnError:
            if code == "ambiguous_prompt":
                raise ModuleError(
                    MOD,
                    "planner_error",
                    f"{code}: {missing}" if missing else code,
                    {"error": code, "missing": missing},
                ) from None
            raise
        return "error", {"error": code, "missing": missing}

    if action == "dag":
        if set(doc) - {"action", "thought", "preview", "nodes"}:
            raise _TurnError("unexpected keys in dag")
        if pending_options:
            raise _TurnError("cannot output dag while MULTIPLE contacts remain unresolved")
        thought = doc.get("thought", "")
        if not isinstance(thought, str):
            raise _TurnError("thought must be a string")
        raw_preview = doc.get("preview", False)
        if "preview" in doc and not isinstance(raw_preview, bool):
            raise _TurnError("preview must be a boolean")

        valid_keys = set(entries_by_ph) | set(attachment_ids)
        p_check = screening.validate_dag_placeholders(doc, valid_keys, allow_dag_outputs=True)
        if not p_check.valid:
            detail = p_check.parse_error or "; ".join(
                f"{path or '<root>'}: {tag} ({reason})" for path, tag, reason in p_check.violations
            )
            unresolved_names = [
                ph for ph in entries_by_ph
                if ph.startswith("<name_") and ph not in (resolved_by_name or {})
            ]
            if unresolved_names and any(
                str(tag).startswith("<crypto_address_") for _path, tag, _reason in p_check.violations
            ):
                detail += (
                    "; a <crypto_address_i> for a contact exists only after a lookup: reply first with "
                    "action: lookup and calls " + ", ".join(f'"check_registry({ph})"' for ph in unresolved_names)
                )
            raise _TurnError(f"placeholder_malformed: {detail}")

        _check_known_placeholders(doc, entries_by_ph, allow_output=True, attachment_ids=attachment_ids)

        try:
            nodes = parse_dag(yaml_text)
        except ModuleError as exc:
            raise _TurnError(f"[{exc.module}] {exc.code}: {exc.message}") from exc
        nodes = _names_to_addresses(nodes, resolved_by_name or {})

        for n in nodes:
            if n.type == "tool":
                try:
                    pc = parse_call(n.call)
                except ModuleError:
                    continue
                if pc.tool == "check_registry":
                    arg_ok = (
                        len(pc.args) == 1
                        and pc.args[0].kind == "placeholder"
                        and pc.args[0].ptype == "name"
                        and pc.args[0].raw in entries_by_ph
                        and pc.args[0].raw in (resolved_by_name or {})
                    )
                    out_tag = f"<output_{n.id[1:]}>" if n.id.startswith("n") and n.id[1:].isdigit() else None
                    is_leaf = (
                        not n.parents
                        and all(n.id not in other.parents for other in nodes)
                        and (out_tag is None or all(out_tag not in other.call for other in nodes))
                    )
                    if (
                        is_leaf
                        and len(pc.args) == 1
                        and pc.args[0].kind == "placeholder"
                        and pc.args[0].ptype == "name"
                        and pc.args[0].raw in entries_by_ph
                        and pc.args[0].raw not in (resolved_by_name or {})
                    ):
                        # Live test 29 Nov: Gemma E4B skipped the lookup turn on a mixed request; the old
                        # message ("must not call check_registry") sent it the wrong way on the retry.
                        name_ph = pc.args[0].raw
                        raise _TurnError(
                            f"look up {name_ph} first: reply with action: lookup and calls: "
                            f'"check_registry({name_ph})"; after the registry answers, output the dag '
                            f"(the check_registry({name_ph}) leaf may stay, and sends use the resolved "
                            "<crypto_address_i>)"
                        )
                    if not (arg_ok and is_leaf):
                        raise _TurnError(f"{n.id} must not call check_registry; use resolved address placeholder")

        try:
            check_dag(nodes, entries, attachments=attachment_ids, allow_search_name=True)
        except ModuleError as exc:
            raise _TurnError(f"[{exc.module}] {exc.code}: {exc.message}") from exc

        return "dag", {"nodes": nodes, "preview": bool(raw_preview)}

    raise _TurnError(f"unknown action {action!r}")


def _normalize_exact_book(address_book: dict[str, str]) -> dict[str, tuple[str, str]]:
    seen: dict[str, tuple[str, str]] = {}
    for orig_key, addr in address_book.items():
        if not isinstance(orig_key, str) or not orig_key.strip():
            raise ModuleError(MOD, "bad_input", f"address_book key must be a non-empty string, got {orig_key!r}")
        label = orig_key.strip()
        low = label.lower()
        if low in seen:
            raise ModuleError(
                MOD,
                "duplicate_contact",
                f"duplicate case-insensitive address_book entry {label!r}",
                {"name": label},
            )
        seen[low] = (label, addr)
    return seen


def _handle_lookup(
    names: list[str],
    exact_book: dict[str, tuple[str, str]],
    entries: list[DictEntry],
    entries_by_ph: dict[str, DictEntry],
    resolved_by_name: dict[str, str],
) -> str:
    lines: list[str] = []
    for name_ph in names:
        if name_ph in resolved_by_name:
            lines.append(f"{name_ph}: {resolved_by_name[name_ph]}")
            continue
        raw_name = entries_by_ph[name_ph].value
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ModuleError(MOD, "bad_input", f"placeholder {name_ph} is not a non-empty name")
        match = exact_book.get(raw_name.strip().lower())
        if match is None:
            lines.append(f"{name_ph}: NONE")
        else:
            addr_ph = _add_resolved_address(match[1], name_ph, entries, entries_by_ph, resolved_by_name)
            lines.append(f"{name_ph}: {addr_ph}")
    return "<registry>\n" + "\n".join(lines) + "\n</registry>"


def _run_attempt(
    tagged: TaggedRequest,
    exact_book: dict[str, tuple[str, str]],
    model_llm: LlmCall,
    prompt: str,
    transcript: list[dict[str, str]],
    *,
    slot: str = "local",
) -> tuple[list[Node], list[DictEntry], str, bool]:
    entries = list(tagged.entries)
    entries_by_ph: dict[str, DictEntry] = {}
    for entry in entries:
        if entry.placeholder in entries_by_ph:
            raise ModuleError(MOD, "bad_input", f"duplicate entry placeholder {entry.placeholder}")
        entries_by_ph[entry.placeholder] = entry

    attachment_ids = set(tagged.attachments)
    typed_text = _extract_typed_text(tagged.text)
    resolved_by_name: dict[str, str] = {}
    pending_options: dict[str, dict[str, tuple[str, str]]] = {}
    _preresolve_contacts(exact_book, entries, entries_by_ph, resolved_by_name)

    messages: list[dict[str, str]] = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": tagged.text},
    ]
    transcript.extend(dict(m) for m in messages)

    for _turn in range(MAX_PLANNER_TURNS):
        kind, payload = _call_with_retry(
            model_llm,
            messages,
            transcript,
            lambda r: _validate_turn(
                r, entries, entries_by_ph, pending_options, attachment_ids, typed_text, resolved_by_name
            ),
            "Output EXACTLY ONE valid YAML document matching the protocol.",
            slot=slot,
        )
        if kind == "error":
            if payload["error"] == "unknown_contact":
                raw_missing = _render_question_for_user(payload["missing"], entries_by_ph).strip()
                if (
                    len(raw_missing) >= 2
                    and raw_missing[0] == raw_missing[-1]
                    and raw_missing[0] in ('"', "'")
                ):
                    raw_missing = raw_missing[1:-1].strip()
                m_sentence = _NO_CONTACT_SENTENCE_RE.fullmatch(raw_missing)
                if m_sentence:
                    raw_missing = m_sentence.group(1).strip().strip("\"'").strip()
                # The model writes `missing`; show it only if the user typed that exact name, so a
                # model cannot put its own sentence (e.g. a phishing line) into the app's message.
                if raw_missing and _typed_by_user(raw_missing, typed_text, entries_by_ph):
                    msg = f'No contact named "{raw_missing}" in your address book.'
                else:
                    raw_missing = ""
                    msg = "That contact isn't in your address book."
                raise ModuleError(
                    MOD,
                    "unknown_contact",
                    msg,
                    {"error": "unknown_contact", "missing": payload["missing"], "name": raw_missing},
                )
            raise ModuleError(
                MOD,
                "planner_error",
                f"{payload['error']}: {payload['missing']}" if payload["missing"] else payload["error"],
                {"error": payload["error"], "missing": payload["missing"]},
            )
        if kind == "dag":
            raw_dag_text = messages[-1]["content"]
            return payload["nodes"], entries, raw_dag_text, bool(payload["preview"])
        reply_block = _handle_lookup(
            payload["names"],
            exact_book,
            entries,
            entries_by_ph,
            resolved_by_name,
        )

        user_msg = {"role": "user", "content": reply_block}
        messages.append(user_msg)
        transcript.append(user_msg)

    raise ModuleError(
        MOD,
        "too_many_turns",
        f"planner did not produce a DAG or error within {MAX_PLANNER_TURNS} turns",
        {"max_turns": MAX_PLANNER_TURNS},
    )


def plan(
    tagged: TaggedRequest,
    address_book: dict[str, str],
    llm: LlmCall,
    choose: Callable[[str, list[str]], str | None],
    *,
    cloud_llm: LlmCall | None = None,
    threshold: int = 5,
    confirm_cloud: Callable[[str], bool] | None = None,
    rpc: Any = None,
    fallback_to_cloud: bool = True,
    disabled_tools: Collection[str] = (),
) -> PlanResult:
    """Run the one-model planner (with complexity routing and cloud escalation) and validate the DAG.

    The cloud model plans when the complexity score reaches `threshold` (threshold 0: always).
    With fallback_to_cloud=True (the default, used in the app's "Local" planner mode), a local
    plan_failed, too_many_turns, an unreachable local server, a local timeout, or an HTTP error from
    the local server (for example 400 when its context size is too small) escalates once to cloud_llm
    after confirm_cloud approves; fallback_to_cloud=False disables that escalation.
    """
    if not isinstance(tagged, TaggedRequest):
        raise ModuleError(MOD, "bad_input", "tagged must be a TaggedRequest")
    if not isinstance(address_book, dict):
        raise ModuleError(MOD, "bad_input", "address_book must be a dict")
    if not callable(llm) or not callable(choose):
        raise ModuleError(MOD, "bad_input", "llm and choose must be callable")
    if cloud_llm is not None and not callable(cloud_llm):
        raise ModuleError(MOD, "bad_input", "cloud_llm must be callable or None")
    if confirm_cloud is not None and not callable(confirm_cloud):
        raise ModuleError(MOD, "bad_input", "confirm_cloud must be callable or None")
    if isinstance(threshold, bool) or not isinstance(threshold, int):
        raise ModuleError(MOD, "bad_input", "threshold must be an integer")

    exact_book = _normalize_exact_book(address_book)

    # Validate duplicate entry placeholders up front before loading prompts or calling models.
    seen_phs: set[str] = set()
    for entry in tagged.entries:
        if entry.placeholder in seen_phs:
            raise ModuleError(MOD, "bad_input", f"duplicate entry placeholder {entry.placeholder}")
        seen_phs.add(entry.placeholder)

    tagged = resolve_tagged_ens(tagged, rpc)
    c = compute_complexity(tagged)
    prompt = prompt_without_tools(_load_prompt("one_model.txt"), disabled_tools)
    transcript: list[dict[str, str]] = []
    cloud_approved = False

    def _ensure_cloud_approved(reason: str) -> None:
        nonlocal cloud_approved
        if cloud_approved:
            return
        if confirm_cloud is not None and not bool(confirm_cloud(reason)):
            raise ModuleError(
                MOD,
                "cloud_declined",
                "The request was not sent to the cloud model. Try a simpler request, or rephrase it.",
                {"reason": reason},
            )
        cloud_approved = True

    use_cloud_first = cloud_llm is not None and c >= threshold
    active_llm = cloud_llm if use_cloud_first else llm
    used: Literal["local", "cloud"] = "cloud" if use_cloud_first else "local"
    if use_cloud_first:
        _ensure_cloud_approved("complex")

    try:
        nodes, entries, dag_text, preview = _run_attempt(
            tagged, exact_book, active_llm, prompt, transcript, slot=used
        )
    except ModuleError as exc:
        llm_exc = exc.module == "front.llm"
        local_unreachable = llm_exc and exc.code == "request_failed"
        # FIX67 follow-up: a slow local model (timeout) and an HTTP error from the local server (for
        # example 400 when the request is longer than its context size) are local failures too.
        local_timeout = llm_exc and exc.code == "timeout"
        # A reply cut at its token limit: the local model kept writing without finishing.
        local_runaway = llm_exc and exc.code == "output_limit" and exc.details.get("local") is True
        local_http_error = (
            llm_exc
            and exc.code == "http_error"
            and exc.details.get("local") is True
            and not exc.details.get("key_rejected")
        )
        if (
            fallback_to_cloud
            and not use_cloud_first
            and cloud_llm is not None
            and (
                (exc.module == MOD and exc.code in ("plan_failed", "too_many_turns"))
                or local_unreachable
                or local_timeout
                or local_runaway
                or local_http_error
            )
        ):
            if local_unreachable:
                fallback_reason = "local_unreachable"
            elif local_timeout:
                fallback_reason = "local_timeout"
            elif local_runaway:
                fallback_reason = "local_runaway"
            elif local_http_error:
                fallback_reason = "local_context" if exc.details.get("status") == 400 else "local_error"
            else:
                fallback_reason = "local_failed"
            _ensure_cloud_approved(fallback_reason)
            used = "cloud"
            nodes, entries, dag_text, preview = _run_attempt(
                tagged, exact_book, cloud_llm, prompt, transcript, slot="cloud"
            )
        else:
            raise

    return PlanResult(
        nodes=nodes,
        entries=entries,
        dag_text=dag_text,
        transcript=transcript,
        used=used,
        complexity=c,
        preview=preview,
    )
