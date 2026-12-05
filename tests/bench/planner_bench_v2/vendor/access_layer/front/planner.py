"""One-model planner driver: tagged request (+ manifest) -> turns -> validated DAG.

Purpose:
    Orchestrate the single-model planning protocol (`prompts/one_model.txt`) over
    local and optional cloud `LlmCall` callables, routing by `complexity(tagged)`
    against `threshold` and escalating once from local to cloud on `plan_failed`
    or `too_many_turns` (never on `planner_error`). Resolves `check_registry`
    lookups from `address_book` in code and disambiguates multiple matches via
    `choose`. Only placeholders, manifest lines, and tagged `<user>` text ever
    reach either model; attachment contents and Dict values never leave local
    execution.

Inputs / Outputs:
    - PlanResult(nodes, entries, dag_text, transcript, used, complexity)
    - plan(tagged, address_book, llm, choose, *, cloud_llm=None, threshold=10) -> PlanResult

Failure codes (ModuleError with module="front.planner"):
    - bad_input: invalid arguments, non-callable callbacks, or duplicate entry placeholder.
    - missing_prompt: `prompts/one_model.txt` could not be read from disk.
    - bad_address: matched `address_book` entry fails `check_address`.
    - no_choice: `choose` returned None or raised a non-ModuleError exception.
    - invalid_choice: `choose` returned an option that was not offered.
    - planner_error: model returned `action: error` with a known error code.
    - too_many_turns: planner exceeded 6 turns without a DAG or error.
    - plan_failed: a planner turn or DAG failed validation twice.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Literal

import yaml
from pydantic import BaseModel, Field

from .. import screening
from ..core import ModuleError
from ..core.abi import check_address
from ..dag import DictEntry, Node, check_dag, parse_call, parse_dag
from ..dag.preflight import match_contact_prefix
from .complexity import complexity as compute_complexity
from .llm import LlmCall
from .tagger import TaggedRequest

MOD = "front.planner"
MAX_PLANNER_TURNS = 6
ALLOWED_ERROR_CODES = frozenset({
    "ambiguous_prompt",
    "unknown_contact",
    "forbidden_flow",
    "needs_explicit_steps",
})
_PROMPTS_DIR = Path(__file__).resolve().parents[3] / "prompts"
_PH_RE = re.compile(r"<([a-z][a-z_]*)_(\d+)>")
_ADDR_PH_RE = re.compile(r"^<crypto_address_(\d+)>$")
_FENCE_OPEN_RE = re.compile(r"^```(?:ya?ml)?[ \t]*$", re.IGNORECASE)


class PlanResult(BaseModel):
    nodes: list[Node]
    entries: list[DictEntry]
    dag_text: str
    transcript: list[dict[str, str]] = Field(default_factory=list)
    used: Literal["local", "cloud"] = "local"
    complexity: int = 0


class _TurnError(Exception):
    """Internal failure for a single invalid model turn before retry."""


def _load_prompt(filename: str) -> str:
    path = _PROMPTS_DIR / filename
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ModuleError(MOD, "missing_prompt", f"cannot read prompt file {filename}: {exc}") from exc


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


def _render_question_for_user(question: str, entries_by_ph: dict[str, DictEntry]) -> str:
    return _PH_RE.sub(
        lambda m: str(entries_by_ph[m.group(0)].value) if m.group(0) in entries_by_ph else m.group(0),
        question,
    )


def _call_with_retry(
    llm: LlmCall,
    messages: list[dict[str, str]],
    transcript: list[dict[str, str]],
    validator: Callable[[str], Any],
    retry_hint: str,
) -> Any:
    first_err: str | None = None
    for attempt in range(2):
        reply = llm(list(messages))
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
            raise ModuleError(
                MOD,
                "plan_failed",
                f"model output failed twice: (1) {first_err}; (2) {err_msg}",
                {"errors": [first_err, err_msg]},
            )
    raise AssertionError("unreachable")


def _validate_turn(
    raw_reply: str,
    entries: list[DictEntry],
    entries_by_ph: dict[str, DictEntry],
    pending_options: dict[str, dict[str, tuple[str, str]]],
    attachment_ids: set[str],
) -> tuple[str, Any]:
    doc, yaml_text = _parse_yaml_dict(raw_reply)
    action = doc.get("action")

    if action == "lookup":
        if set(doc) - {"action", "calls"}:
            raise _TurnError("unexpected keys in lookup")
        calls = doc.get("calls")
        if not isinstance(calls, list) or not calls:
            raise _TurnError("lookup requires a non-empty calls list")
        _check_known_placeholders(calls, entries_by_ph)
        names: list[str] = []
        for item in calls:
            if not isinstance(item, str):
                raise _TurnError("each lookup call must be a string")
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
        if set(doc) - {"action", "questions"}:
            raise _TurnError("unexpected keys in ask_user")
        questions = doc.get("questions")
        if not isinstance(questions, list) or not questions:
            raise _TurnError("ask_user requires a non-empty questions list")
        if not pending_options:
            raise _TurnError("ask_user is only allowed after a MULTIPLE registry response")
        validated_qs: list[tuple[str, str, list[str]]] = []
        seen_names: set[str] = set()
        for q in questions:
            if not isinstance(q, dict) or set(q) - {"question", "options"}:
                raise _TurnError("invalid question entry in ask_user")
            q_text = q.get("question")
            opts = q.get("options")
            if not isinstance(q_text, str) or not q_text.strip():
                raise _TurnError("question must be a non-empty string")
            _check_known_placeholders(q_text, entries_by_ph)
            if not isinstance(opts, list) or len(opts) < 2 or not all(isinstance(o, str) for o in opts):
                raise _TurnError("options must be a list of at least 2 placeholders")
            if len(set(opts)) != len(opts):
                raise _TurnError("duplicate options in ask_user")
            matched_name: str | None = None
            for name_ph, opt_map in pending_options.items():
                if set(opts) == set(opt_map):
                    matched_name = name_ph
                    break
            if matched_name is None:
                raise _TurnError("ask_user options do not match any offered MULTIPLE options")
            if matched_name in seen_names:
                raise _TurnError(f"duplicate ask_user question for {matched_name}")
            seen_names.add(matched_name)
            validated_qs.append((matched_name, q_text, list(opts)))
        return "ask_user", {"questions": validated_qs}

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
        _check_known_placeholders(missing, entries_by_ph, attachment_ids=attachment_ids)
        return "error", {"error": code, "missing": missing}

    if action == "dag":
        if set(doc) - {"action", "thought", "nodes"}:
            raise _TurnError("unexpected keys in dag")
        if pending_options:
            raise _TurnError("cannot output dag while MULTIPLE contacts remain unresolved")
        thought = doc.get("thought", "")
        if not isinstance(thought, str):
            raise _TurnError("thought must be a string")

        valid_keys = set(entries_by_ph) | set(attachment_ids)
        p_check = screening.validate_dag_placeholders(doc, valid_keys, allow_dag_outputs=True)
        if not p_check.valid:
            detail = p_check.parse_error or "; ".join(
                f"{path or '<root>'}: {tag} ({reason})" for path, tag, reason in p_check.violations
            )
            raise _TurnError(f"placeholder_malformed: {detail}")

        _check_known_placeholders(doc, entries_by_ph, allow_output=True, attachment_ids=attachment_ids)

        try:
            nodes = parse_dag(yaml_text)
        except ModuleError as exc:
            raise _TurnError(f"[{exc.module}] {exc.code}: {exc.message}") from exc

        for n in nodes:
            if n.type == "tool":
                try:
                    pc = parse_call(n.call)
                except ModuleError:
                    continue
                if pc.tool == "check_registry":
                    raise _TurnError(f"{n.id} must not call check_registry; use resolved address placeholder")

        try:
            check_dag(nodes, entries, attachments=attachment_ids)
        except ModuleError as exc:
            raise _TurnError(f"[{exc.module}] {exc.code}: {exc.message}") from exc

        return "dag", nodes

    raise _TurnError(f"unknown action {action!r}")


def _handle_lookup(
    names: list[str],
    address_book: dict[str, str],
    entries: list[DictEntry],
    entries_by_ph: dict[str, DictEntry],
    resolved_by_name: dict[str, str],
    pending_options: dict[str, dict[str, tuple[str, str]]],
) -> str:
    opt_counter = 0
    lines: list[str] = []
    for name_ph in names:
        if name_ph in resolved_by_name:
            lines.append(f"{name_ph}: {resolved_by_name[name_ph]}")
            continue
        raw_name = entries_by_ph[name_ph].value
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ModuleError(MOD, "bad_input", f"placeholder {name_ph} is not a non-empty name")
        book_entries = [
            (orig_key.strip().lower(), orig_key, addr)
            for orig_key, addr in address_book.items()
            if isinstance(orig_key, str) and orig_key.strip()
        ]
        matches = match_contact_prefix(raw_name, book_entries)
        if not matches:
            lines.append(f"{name_ph}: NONE")
        elif len(matches) == 1:
            addr_ph = _add_resolved_address(matches[0][1], name_ph, entries, entries_by_ph, resolved_by_name)
            lines.append(f"{name_ph}: {addr_ph}")
        else:
            opt_map: dict[str, tuple[str, str]] = {}
            opt_phs: list[str] = []
            for orig_key, addr in matches:
                try:
                    checked = check_address(addr, f"address book entry for {name_ph}")
                except ModuleError as exc:
                    raise ModuleError(
                        MOD, "bad_address", f"invalid address in address_book for {name_ph}", {"placeholder": name_ph}
                    ) from exc
                opt_counter += 1
                opt_ph = f"<option_{opt_counter}>"
                opt_map[opt_ph] = (orig_key, checked)
                opt_phs.append(opt_ph)
            pending_options[name_ph] = opt_map
            lines.append(f"{name_ph}: MULTIPLE " + " | ".join(opt_phs))
    return "<registry>\n" + "\n".join(lines) + "\n</registry>"


def _handle_ask_user(
    questions: list[tuple[str, str, list[str]]],
    entries: list[DictEntry],
    entries_by_ph: dict[str, DictEntry],
    resolved_by_name: dict[str, str],
    pending_options: dict[str, dict[str, tuple[str, str]]],
    choose: Callable[[str, list[str]], str | None],
) -> str:
    choice_lines: list[str] = []
    for name_ph, q_text, opts in questions:
        opt_map = pending_options[name_ph]
        display_names = [opt_map[o][0] for o in opts]
        prompt_q = _render_question_for_user(q_text, entries_by_ph)
        try:
            picked = choose(prompt_q, display_names)
        except ModuleError:
            raise
        except Exception as exc:
            raise ModuleError(MOD, "no_choice", f"choose callback failed: {exc}") from exc
        if picked is None:
            raise ModuleError(MOD, "no_choice", f"user cancelled contact choice for {name_ph}")
        if not isinstance(picked, str) or not picked.strip():
            raise ModuleError(MOD, "invalid_choice", "choose callback returned an empty choice")
        selected: tuple[str, str] | None = None
        for opt_ph in opts:
            orig_key, addr = opt_map[opt_ph]
            if picked == orig_key:
                selected = (orig_key, addr)
                break
        if selected is None:
            raise ModuleError(MOD, "invalid_choice", f"selected option {picked!r} was not offered")
        addr_ph = _add_resolved_address(selected[1], name_ph, entries, entries_by_ph, resolved_by_name)
        pending_options.pop(name_ph, None)
        choice_lines.append(f"{name_ph}: {addr_ph}")
    return "<choice>\n" + "\n".join(choice_lines) + "\n</choice>"


def _run_attempt(
    tagged: TaggedRequest,
    address_book: dict[str, str],
    model_llm: LlmCall,
    choose: Callable[[str, list[str]], str | None],
    prompt: str,
    transcript: list[dict[str, str]],
) -> tuple[list[Node], list[DictEntry], str]:
    entries = list(tagged.entries)
    entries_by_ph: dict[str, DictEntry] = {}
    for entry in entries:
        if entry.placeholder in entries_by_ph:
            raise ModuleError(MOD, "bad_input", f"duplicate entry placeholder {entry.placeholder}")
        entries_by_ph[entry.placeholder] = entry

    attachment_ids = set(tagged.attachments)
    resolved_by_name: dict[str, str] = {}
    pending_options: dict[str, dict[str, tuple[str, str]]] = {}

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
            lambda r: _validate_turn(r, entries, entries_by_ph, pending_options, attachment_ids),
            "Output EXACTLY ONE valid YAML document matching one of the four protocol shapes.",
        )
        if kind == "error":
            raise ModuleError(
                MOD,
                "planner_error",
                f"{payload['error']}: {payload['missing']}" if payload["missing"] else payload["error"],
                {"error": payload["error"], "missing": payload["missing"]},
            )
        if kind == "dag":
            raw_dag_text = messages[-1]["content"]
            return payload, entries, raw_dag_text
        if kind == "lookup":
            reply_block = _handle_lookup(
                payload["names"],
                address_book,
                entries,
                entries_by_ph,
                resolved_by_name,
                pending_options,
            )
        else:  # kind == "ask_user"
            reply_block = _handle_ask_user(
                payload["questions"],
                entries,
                entries_by_ph,
                resolved_by_name,
                pending_options,
                choose,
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
    threshold: int = 10,
) -> PlanResult:
    """Run the one-model planner (with complexity routing and cloud escalation) and validate the DAG."""
    if not isinstance(tagged, TaggedRequest):
        raise ModuleError(MOD, "bad_input", "tagged must be a TaggedRequest")
    if not isinstance(address_book, dict):
        raise ModuleError(MOD, "bad_input", "address_book must be a dict")
    if not callable(llm) or not callable(choose):
        raise ModuleError(MOD, "bad_input", "llm and choose must be callable")
    if cloud_llm is not None and not callable(cloud_llm):
        raise ModuleError(MOD, "bad_input", "cloud_llm must be callable or None")
    if isinstance(threshold, bool) or not isinstance(threshold, int):
        raise ModuleError(MOD, "bad_input", "threshold must be an integer")

    # Validate duplicate entry placeholders up front before loading prompts or calling models.
    seen_phs: set[str] = set()
    for entry in tagged.entries:
        if entry.placeholder in seen_phs:
            raise ModuleError(MOD, "bad_input", f"duplicate entry placeholder {entry.placeholder}")
        seen_phs.add(entry.placeholder)

    c = compute_complexity(tagged)
    prompt = _load_prompt("one_model.txt")
    transcript: list[dict[str, str]] = []

    use_cloud_first = cloud_llm is not None and c >= threshold
    active_llm = cloud_llm if use_cloud_first else llm
    used: Literal["local", "cloud"] = "cloud" if use_cloud_first else "local"

    try:
        nodes, entries, dag_text = _run_attempt(
            tagged, address_book, active_llm, choose, prompt, transcript
        )
    except ModuleError as exc:
        if (
            not use_cloud_first
            and cloud_llm is not None
            and exc.module == MOD
            and exc.code in ("plan_failed", "too_many_turns")
        ):
            used = "cloud"
            nodes, entries, dag_text = _run_attempt(
                tagged, address_book, cloud_llm, choose, prompt, transcript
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
    )
