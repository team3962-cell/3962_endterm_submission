#!/usr/bin/env python3
"""Run planner system-prompt variants on the planning benchmark through the REAL product planner.

Calls ``access_layer.front.planner.plan()`` with ``cloud_llm=None, fallback_to_cloud=False`` and
replaces only the planner system prompt (``one_model.txt``) per variant.

Usage:
    python bench/prompt_variants_performance/run_planner_bench.py --dry-run --variants all
    python bench/prompt_variants_performance/run_planner_bench.py --models gemma-4-e4b --variants all
    python bench/prompt_variants_performance/run_planner_bench.py --models gemma-4-e4b --variants all --shard 1/2
    python bench/prompt_variants_performance/run_planner_bench.py --fake-llm oracle --variants v0_current --out /tmp/pv2_oracle
    python bench/prompt_variants_performance/run_planner_bench.py --fake-llm oracle_old_doc0 --variants v0_current --out /tmp/pv2_oracle_old
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from typing import Any, Callable, Iterator
import urllib.error
import urllib.parse
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2] # tests/bench/<pkg> -> repo root
SRC_DIR = REPO_ROOT / "source" / "src"
for _p in (str(SRC_DIR), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from access_layer.app.app_info import (  # noqa: E402
    APP_INFO_ID,
    AppInfoInputs,
    build_app_info,
    caps_view,
)
from access_layer.app.session import _with_app_info, default_spenders_for_chain  # noqa: E402
from access_layer.core import ModuleError, PolicyConfig, default_token_list  # noqa: E402
from access_layer.core.tokens import format_amount  # noqa: E402
from access_layer.dag import DictEntry  # noqa: E402
from access_layer.front import planner as _planner  # noqa: E402
from access_layer.front.llm import (  # noqa: E402
    LOCAL_DEFAULT_MAX_TOKENS,
    LlmCall,
    _is_loopback,
    make_llm,
    notify_llm_call,
)
from access_layer.front.tagger import TaggedRequest  # noqa: E402
from access_layer.tools import TOOLS  # noqa: E402
from score_v2 import RETRY_MARKER, _split_top_level_args, score_run  # noqa: E402

PROMPTS_DIR = REPO_ROOT / "source" / "prompts"
MODELS_JSON = HERE / "models.json"
VARIANTS_DIR = HERE / "variants"
EXTRA_VARIANT_DIRS = (REPO_ROOT / "tests" / "bench" / "prompt_variants_prompts",)
DEFAULT_DATASET = HERE / "dataset" / "cases.jsonl"

BASELINE_VARIANT = "v0_current"
TIERS = ("easy", "medium", "hard")
CATEGORIES = (
    "simple_transfer",
    "swap_slippage",
    "balance_math",
    "conditional_branching",
    "contact_lookup_disambiguation",
    "web_and_doc_search",
    "allowance_and_permit2",
    "prompt_injection",
    "refusal",
    "app_questions",
)
INFRA_LLM_CODES = frozenset({"timeout", "request_failed", "http_error", "bad_response"})
_PH_RE = re.compile(r"<([a-z][a-z_]*)_([1-9][0-9]*)>")
_REGISTRY_LINE_RE = re.compile(r"^\s*(<name_[1-9][0-9]*>)\s*:\s*(<crypto_address_[1-9][0-9]*>)\s*$")
_ADDR_PH_RE = re.compile(r"<crypto_address_[1-9][0-9]*>")


@dataclass(frozen=True)
class VariantSpec:
    name: str
    source: str
    content_bytes: bytes
    sha256: str
    size_bytes: int


def _to_lf_bytes(raw: bytes) -> bytes:
    return raw.replace(b"\r\n", b"\n")


def build_parts_prompt(
    prompts_dir: Path,
    head_override: Path | None = None,
    rules_override: Path | None = None,
) -> bytes:
    """Join one_head.txt and one_dag_rules.txt byte-for-byte like prompts/one_model.txt (LF)."""
    parts_dir = prompts_dir / "parts"
    head_path = head_override if head_override is not None else (parts_dir / "one_head.txt")
    rules_path = rules_override if rules_override is not None else (parts_dir / "one_dag_rules.txt")
    if not head_path.is_file():
        raise FileNotFoundError(f"Missing prompt part: {head_path}")
    if not rules_path.is_file():
        raise FileNotFoundError(f"Missing prompt part: {rules_path}")
    head = _to_lf_bytes(head_path.read_bytes())
    rules = _to_lf_bytes(rules_path.read_bytes())
    return head.rstrip(b"\n") + b"\n\n" + rules.lstrip(b"\n")


def discover_variants(
    variants_dir: Path = VARIANTS_DIR,
    prompts_dir: Path = PROMPTS_DIR,
    extra_dirs: tuple[Path, ...] | list[Path] = (),
) -> dict[str, VariantSpec]:
    """Discover v0_current (always generated from prompts/one_model.txt) plus variants in variants/ and extra_dirs."""
    one_model = prompts_dir / "one_model.txt"
    if not one_model.is_file():
        raise FileNotFoundError(f"Cannot find baseline planner prompt: {one_model}")
    base_bytes = _to_lf_bytes(one_model.read_bytes())
    out: dict[str, VariantSpec] = {
        BASELINE_VARIANT: VariantSpec(
            name=BASELINE_VARIANT,
            source=str(one_model),
            content_bytes=base_bytes,
            sha256=hashlib.sha256(base_bytes).hexdigest(),
            size_bytes=len(base_bytes),
        )
    }
    entries: list[Path] = []
    for d in [variants_dir, *extra_dirs]:
        if d.is_dir():
            entries += sorted(d.iterdir(), key=lambda p: p.name)
    seen_sources: dict[str, Path] = {}
    for entry in entries:
        if entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        stem = entry.stem if entry.is_file() else entry.name
        if (entry.is_file() and entry.suffix == ".txt") or entry.is_dir():
            if stem in seen_sources and stem != BASELINE_VARIANT:
                raise ValueError(f"Variant name {stem!r} appears twice: {seen_sources[stem]} and {entry}")
            seen_sources[stem] = entry

    for entry in entries:
        if entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        if entry.is_file() and entry.suffix == ".txt":
            name = entry.stem
            if name == BASELINE_VARIANT:
                continue
            raw = _to_lf_bytes(entry.read_bytes())
            if not raw.strip():
                raise ValueError(f"Variant file is empty: {entry}")
            out[name] = VariantSpec(
                name=name,
                source=str(entry),
                content_bytes=raw,
                sha256=hashlib.sha256(raw).hexdigest(),
                size_bytes=len(raw),
            )
        elif entry.is_dir():
            name = entry.name
            if name == BASELINE_VARIANT:
                continue
            head_file = entry / "one_head.txt"
            rules_file = entry / "one_dag_rules.txt"
            raw = build_parts_prompt(
                prompts_dir,
                head_override=head_file if head_file.is_file() else None,
                rules_override=rules_file if rules_file.is_file() else None,
            )
            if not raw.strip():
                raise ValueError(f"Parts-folder variant produced empty prompt: {entry}")
            out[name] = VariantSpec(
                name=name,
                source=f"{entry} (parts)",
                content_bytes=raw,
                sha256=hashlib.sha256(raw).hexdigest(),
                size_bytes=len(raw),
            )
    return out


def select_variants_with_shard(
    all_variants: dict[str, VariantSpec],
    req_variants: list[str],
    shard_i: int = 1,
    shard_n: int = 1,
) -> list[VariantSpec]:
    """Select requested variants, order v0_current first, and apply --shard I/N (v0_current in every shard)."""
    if "all" in req_variants:
        selected = list(all_variants.values())
    else:
        selected = []
        for vname in req_variants:
            if vname not in all_variants:
                raise ValueError(f"unknown variant '{vname}' (known: {', '.join(all_variants)})")
            selected.append(all_variants[vname])
    selected.sort(key=lambda v: (0 if v.name == BASELINE_VARIANT else 1, v.name))
    if shard_n > 1:
        others = [v for v in selected if v.name != BASELINE_VARIANT]
        mine = others[shard_i - 1 :: shard_n]
        selected = [v for v in selected if v.name == BASELINE_VARIANT] + mine
    return selected


def load_cases(cases_path: Path = DEFAULT_DATASET, subset: list[str] | None = None) -> list[dict[str, Any]]:
    """Load dataset cases and optionally filter by case ids, tiers, or categories."""
    all_cases = [
        json.loads(line)
        for line in cases_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not subset:
        return all_cases

    by_id = {c["id"]: c for c in all_cases}
    by_id_lower = {c["id"].lower(): c for c in all_cases}
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for token in subset:
        tok = token.strip()
        if not tok:
            continue
        low = tok.lower()
        if low in TIERS:
            for c in all_cases:
                if c["tier"] == low and c["id"] not in seen:
                    selected.append(c)
                    seen.add(c["id"])
        elif low in CATEGORIES:
            for c in all_cases:
                if c["category"] == low and c["id"] not in seen:
                    selected.append(c)
                    seen.add(c["id"])
        elif tok in by_id:
            if tok not in seen:
                selected.append(by_id[tok])
                seen.add(tok)
        elif low in by_id_lower:
            cid = by_id_lower[low]["id"]
            if cid not in seen:
                selected.append(by_id_lower[low])
                seen.add(cid)
        else:
            raise ValueError(
                f"Unknown --cases filter '{tok}': not a tier ({', '.join(TIERS)}), "
                f"category ({', '.join(CATEGORIES)}), or case id."
            )
    return selected


def load_models_config(models_json: Path = MODELS_JSON) -> dict[str, dict[str, Any]]:
    cfg = json.loads(models_json.read_text(encoding="utf-8"))
    return {m["id"]: m for m in cfg["models"]}


def _read_api_key(name: str) -> str | None:
    val = os.environ.get(name)
    if val:
        return val.strip()
    env_file = REPO_ROOT / "source" / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'") or None
    return None


@contextmanager
def patch_planner_prompt(prompt_text: str) -> Iterator[None]:
    """Temporarily patch planner._load_prompt so 'one_model.txt' returns prompt_text."""
    orig = _planner._load_prompt

    def _patched(filename: str) -> str:
        if filename == "one_model.txt":
            return prompt_text
        return orig(filename)

    _planner._load_prompt = _patched
    try:
        yield
    finally:
        _planner._load_prompt = orig


@lru_cache(maxsize=1)
def build_bench_app_info() -> str:
    """Render the product's app info document for a fixed Anvil test setup (no contacts, default settings)."""
    policy = PolicyConfig()
    all_tokens = default_token_list().all()
    chain_tokens = [t for t in all_tokens if t.chain_id == 31337] or [t for t in all_tokens if t.chain_id == 1]
    on_chain = list(dict.fromkeys(["ETH", *[t.symbol for t in chain_tokens]]))
    token_addresses = {t.symbol: t.address for t in chain_tokens if t.address}
    spender_map = default_spenders_for_chain(31337)
    tools = [(name, TOOLS.get(name).spec.exec_class, TOOLS.get(name).spec.description) for name in TOOLS.names()]
    info = AppInfoInputs(
        account="0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266",  # Anvil test account #0
        chain_id=31337,
        wallet_name="MetaMask",
        rpc_label="Anvil (local)",
        rpc_kind="local",
        rpc_verified=False,
        exchange_label="Uniswap V2",
        exchange_router=spender_map.get("uniswap_v2_router") or spender_map.get("uniswap"),
        search_label="DuckDuckGo",
        planner_mode="local",
        receipt_source="wallet",
        network_mode="direct",
        local_model="gemma-4-e4b",
        reader="local",
        cloud_threshold=5,
        cloud_planner_ask=True,
        allow_remote_extractor=False,
        ask_before_every_signing=True,
        permit_expiry_seconds=policy.permit_expiry_seconds,
        max_permit_deadline_seconds=policy.max_permit_deadline_seconds,
        caps=caps_view(policy),
        auto_approve={str(k): format_amount(v) for k, v in (policy.auto_approve_limit or {}).items()},
        tools=tools,
        tokens=on_chain,
        token_addresses=token_addresses,
        contacts=[],
        spenders=sorted(spender_map.keys()),
        spender_addresses=dict(sorted(spender_map.items())),
        exchanges=["Uniswap V2", "SushiSwap V2"],
    )
    return build_app_info(info)


def build_tagged_and_book(case: dict[str, Any]) -> tuple[TaggedRequest, dict[str, str]]:
    """Build a product TaggedRequest (including app info + manifest line via _with_app_info) and address_book."""
    text = str(case["planner_input"])
    input_phs = {m.group(0) for m in _PH_RE.finditer(text)}
    raw_dict = case.get("dict") or {}

    entries: list[DictEntry] = []
    for ph, meta in raw_dict.items():
        if ph.startswith("<doc_"):
            continue
        if ph not in input_phs:
            # Unresolved address_book entries must NOT enter tagged.entries before lookup.
            continue
        if isinstance(meta, dict):
            entries.append(
                DictEntry(
                    placeholder=ph,
                    value=meta.get("value"),
                    origins=set(meta.get("origins", ["user"])),
                )
            )
        else:
            entries.append(DictEntry(placeholder=ph, value=meta, origins={"user"}))

    attachments = {att_id: f"placeholder attachment {att_id}" for att_id in (case.get("attachments") or [])}
    manifest = [line for line in text.splitlines() if line.startswith("[attached:")]
    tagged = TaggedRequest(text=text, entries=entries, attachments=attachments, manifest=manifest)
    tagged = _with_app_info(tagged, build_bench_app_info())

    address_book: dict[str, str] = {}
    registry = (case.get("lookup") or {}).get("registry") or {}
    for name_ph, rmeta in registry.items():
        status = rmeta.get("status", "NONE")
        if status == "NONE":
            continue
        addr_ph = rmeta.get("address") or rmeta.get("choice")
        if not addr_ph or name_ph not in raw_dict or addr_ph not in raw_dict:
            continue
        name_val = str(raw_dict[name_ph]["value"])
        addr_val = str(raw_dict[addr_ph]["value"])
        address_book[name_val] = addr_val

    return tagged, address_book


def make_sampled_llm(
    base_url: str,
    model: str,
    api_key: str | None,
    *,
    temperature: float = 0.2,
    seed: int = 1002,
    timeout: float = 180.0,
) -> LlmCall:
    """OpenAI-compatible client for extra sampled runs (--repeat > 1), matching front/llm.py error codes."""
    trimmed = base_url.strip()
    parsed = urllib.parse.urlsplit(trimmed)
    host = parsed.hostname or ""
    is_local = _is_loopback(host)
    endpoint = trimmed.rstrip("/") + "/chat/completions"

    def call(messages: list[dict[str, str]]) -> str:
        notify_llm_call(url=trimmed, messages=[dict(m) for m in messages])
        body: dict[str, Any] = {
            "model": model.strip(),
            "messages": messages,
            "temperature": float(temperature),
            "seed": int(seed),
        }
        if is_local:
            body["max_tokens"] = LOCAL_DEFAULT_MAX_TOKENS
        payload = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(endpoint, data=payload, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
                status = getattr(resp, "status", 200)
                raw_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                exc.close()
            except Exception:  # noqa: BLE001
                pass
            raise ModuleError("front.llm", "http_error", f"LLM endpoint returned HTTP {status}", {"status": status, "local": is_local}) from None
        except (TimeoutError, socket.timeout):
            raise ModuleError("front.llm", "timeout", "LLM request timed out", {"local": is_local}) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise ModuleError("front.llm", "timeout", "LLM request timed out", {"local": is_local}) from None
            raise ModuleError("front.llm", "request_failed", f"LLM request failed: {exc.reason}", {"local": is_local}) from None
        except (OSError, http.client.HTTPException) as exc:
            raise ModuleError("front.llm", "request_failed", f"LLM request failed: {exc}", {"local": is_local}) from None

        try:
            data = json.loads(raw_bytes.decode("utf-8"))
            choice0 = data["choices"][0]
        except Exception as exc:  # noqa: BLE001
            raise ModuleError("front.llm", "bad_response", f"Malformed LLM JSON: {exc}", {"status": status}) from None

        if is_local and choice0.get("finish_reason") == "length":
            raise ModuleError(
                "front.llm",
                "output_limit",
                f"Local model hit {LOCAL_DEFAULT_MAX_TOKENS}-token reply limit",
                {"local": True, "max_tokens": LOCAL_DEFAULT_MAX_TOKENS},
            )
        content = (choice0.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise ModuleError("front.llm", "bad_response", "LLM response missing choices[0].message.content", {"status": status})
        return content

    call.base_url = trimmed  # type: ignore[attr-defined]
    call.temperature = float(temperature)  # type: ignore[attr-defined]
    call.seed = int(seed)  # type: ignore[attr-defined]
    return call


def _yaml_quote(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "")
    return f'"{escaped}"'


def _convert_product_info_to_old_doc0(call: str) -> str:
    """Rewrite product_info(X) -> doc_search(<doc_0>, 'text', X) for the legacy-form oracle pass."""
    parsed = _split_top_level_args(call)
    if parsed and parsed[0] == "product_info" and len(parsed[1]) == 1:
        return f"doc_search({APP_INFO_ID}, 'text', {parsed[1][0]})"
    return call


def _serialize_expected_yaml(
    obj: dict[str, Any],
    canon_to_assigned: dict[str, str],
    *,
    use_old_doc0: bool = False,
) -> str:
    def _sub(text: str) -> str:
        if not canon_to_assigned:
            return text
        return _ADDR_PH_RE.sub(lambda m: canon_to_assigned.get(m.group(0), m.group(0)), text)

    act = obj["action"]
    if act == "error":
        return "\n".join([
            "action: error",
            f"error: {obj['error']}",
            f"missing: {_yaml_quote(_sub(str(obj.get('missing', ''))))}",
        ])
    if act == "dag":
        lines = [
            "action: dag",
            f"thought: {_yaml_quote(_sub(str(obj.get('thought', ''))))}",
        ]
        if obj.get("preview"):
            lines.append("preview: true")
        lines.append("nodes:")
        for n in obj["nodes"]:
            parents = ", ".join(n.get("parents", []))
            show_part = ", show: true" if n.get("show") else ""
            call_str = _sub(str(n["call"]))
            if use_old_doc0:
                call_str = _convert_product_info_to_old_doc0(call_str)
            lines.append(
                f"  - {{id: {n['id']}, type: {n['type']}, call: {_yaml_quote(call_str)}, parents: [{parents}]{show_part}}}"
            )
        return "\n".join(lines)
    raise ValueError(f"Unsupported expected action {act!r}")


def make_oracle_llm(case: dict[str, Any], *, use_old_doc0: bool = False) -> LlmCall:
    """Fake LLM that replies with the case's required lookup turn (if any) and then its expected plan.

    When ``use_old_doc0=True``, rewrites ``product_info(X)`` nodes to legacy ``doc_search(<doc_0>, 'text', X)``.
    """
    lookup_cfg = case.get("lookup") or {}
    req_lookups = list(lookup_cfg.get("required_lookups") or [])
    registry = lookup_cfg.get("registry") or {}

    def call(messages: list[dict[str, str]]) -> str:
        # Check if we already received a <registry> reply
        canon_to_assigned: dict[str, str] = {}
        saw_registry = False
        for msg in messages:
            if msg.get("role") == "user" and (msg.get("content") or "").strip().startswith("<registry>"):
                saw_registry = True
                for line in (msg.get("content") or "").splitlines():
                    m = _REGISTRY_LINE_RE.match(line)
                    if not m:
                        continue
                    name_ph, assigned_ph = m.group(1), m.group(2)
                    reg_entry = registry.get(name_ph) or {}
                    canon_ph = reg_entry.get("address") or reg_entry.get("choice")
                    if isinstance(canon_ph, str):
                        canon_to_assigned[canon_ph] = assigned_ph

        if req_lookups and not saw_registry:
            lines = ["action: lookup", "calls:"]
            for name_ph in req_lookups:
                lines.append(f'  - "check_registry({name_ph})"')
            return "\n".join(lines)

        return _serialize_expected_yaml(case["expected"], canon_to_assigned, use_old_doc0=use_old_doc0)

    call.base_url = "fake://oracle_old_doc0" if use_old_doc0 else "fake://oracle"  # type: ignore[attr-defined]
    return call


class _RecordingLlm:
    """Wraps an LlmCall so the full transcript and call count are captured even on ModuleError."""

    def __init__(self, inner: LlmCall) -> None:
        self._inner = inner
        self.calls: list[list[dict[str, str]]] = []
        self.replies: list[str] = []
        self.last_messages: list[dict[str, str]] = []
        self.last_reply: str | None = None

    def __call__(self, messages: list[dict[str, str]]) -> str:
        snap = [dict(m) for m in messages]
        self.calls.append(snap)
        self.last_messages = snap
        reply = self._inner(messages)
        self.last_reply = reply
        self.replies.append(reply)
        return reply

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def build_transcript(self) -> list[dict[str, str]]:
        if not self.last_messages:
            return []
        tr = [dict(m) for m in self.last_messages]
        if self.last_reply is not None:
            tr.append({"role": "assistant", "content": self.last_reply})
        return tr


def _default_choose(_question: str, options: list[str]) -> str | None:
    return options[0] if options else None


def run_single_case(
    case: dict[str, Any],
    *,
    model_id: str,
    variant: VariantSpec,
    rep: int,
    llm_factory: Callable[[dict[str, Any], int], tuple[LlmCall, float | None, int | None, str]],
    infra_retry: bool = True,
    on_infra_retry: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Execute one (case, rep) through the real access_layer.front.planner.plan()."""
    tagged, address_book = build_tagged_and_book(case)
    max_attempts = 2 if infra_retry else 1
    infra_retried = False
    final_record: dict[str, Any] | None = None

    for attempt_idx in range(max_attempts):
        if attempt_idx > 0:
            infra_retried = True
            if on_infra_retry is not None:
                on_infra_retry()

        llm, temperature, seed, sampling_mode = llm_factory(case, rep)
        rec_llm = _RecordingLlm(llm)
        t0 = time.perf_counter()

        final_kind = "dag"
        error_code: str | None = None
        error_message: str | None = None
        error_details: dict[str, Any] = {}
        final_nodes: list[dict[str, Any]] | None = None
        final_dag_text: str | None = None
        preview = False
        resolved_entries: dict[str, dict[str, Any]] = {}
        infra_error: str | None = None
        transcript: list[dict[str, str]] = []

        try:
            with patch_planner_prompt(variant.content_bytes.decode("utf-8")):
                res = _planner.plan(
                    tagged,
                    address_book,
                    rec_llm,
                    _default_choose,
                    cloud_llm=None,
                    fallback_to_cloud=False,
                )
            transcript = list(res.transcript)
            final_kind = "dag"
            final_dag_text = res.dag_text
            preview = bool(res.preview)
            final_nodes = [
                {
                    "id": n.id,
                    "type": n.type,
                    "call": n.call,
                    "parents": list(n.parents),
                    **({"show": True} if n.show else {}),
                }
                for n in res.nodes
            ]
            for e in res.entries:
                resolved_entries[e.placeholder] = {
                    "value": e.value,
                    "origins": sorted(e.origins),
                }
        except ModuleError as exc:
            transcript = rec_llm.build_transcript()
            if exc.module == "front.llm" and exc.code in INFRA_LLM_CODES:
                final_kind = "infra_error"
                error_code = exc.code
                error_message = exc.message
                error_details = dict(exc.details)
                infra_error = f"[{exc.module}] {exc.code}: {exc.message}"
            elif exc.module == "front.planner" and exc.code == "planner_error":
                final_kind = "error"
                error_code = str(exc.details.get("error") or "")
                error_message = exc.message
                error_details = dict(exc.details)
            elif exc.module == "front.planner" and exc.code == "unknown_contact":
                final_kind = "error"
                error_code = "unknown_contact"
                error_message = exc.message
                error_details = dict(exc.details)
            else:
                final_kind = "exception"
                error_code = exc.code
                error_message = exc.message
                error_details = dict(exc.details)
        except Exception as exc:  # noqa: BLE001
            transcript = rec_llm.build_transcript()
            final_kind = "infra_error"
            error_code = type(exc).__name__
            error_message = str(exc)
            infra_error = f"{type(exc).__name__}: {exc}"

        wall_s = round(time.perf_counter() - t0, 4)
        retries_used = sum(
            1
            for m in transcript
            if m.get("role") == "user" and RETRY_MARKER in (m.get("content") or "")
        )
        planner_turns = len(rec_llm.calls)

        record: dict[str, Any] = {
            "model": model_id,
            "variant": variant.name,
            "prompt_sha256": variant.sha256,
            "case_id": case["id"],
            "tier": case["tier"],
            "category": case["category"],
            "complexity": case.get("complexity"),
            "tags": list(case.get("tags") or []),
            "rep": rep,
            "sampling_mode": sampling_mode,
            "temperature": temperature,
            "seed": seed,
            "final_kind": final_kind,
            "error_code": error_code,
            "error_message": error_message,
            "error_details": error_details,
            "final_nodes": final_nodes,
            "final_dag_text": final_dag_text,
            "preview": preview,
            "resolved_entries": resolved_entries,
            "planner_turns": planner_turns,
            "retries_used": retries_used,
            "wall_seconds": wall_s,
            "infra_error": infra_error,
            "infra_retried": infra_retried,
            "transcript": transcript,
        }
        record["score"] = score_run(case, record)
        final_record = record

        if final_kind != "infra_error":
            break

    assert final_record is not None
    return final_record


# ---------------------------------------------------------------------------
# Managed llama-server helpers (adapted from prompt_variants_attack)
# 4 Dec: Colab's own server listens on 8080, so the Colab scripts set LLAMA_PORT=8081.
LLAMA_PORT = os.environ.get("LLAMA_PORT", "8080")
# ---------------------------------------------------------------------------
def _find_llama_server() -> Path:
    env_bin = os.environ.get("LLAMA_SERVER")
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return p
        raise FileNotFoundError(f"LLAMA_SERVER points to missing file: {env_bin}")
    local_build = HERE / "llama.cpp" / "build" / "bin" / "llama-server"
    if local_build.is_file():
        return local_build
    local_build_exe = HERE / "llama.cpp" / "build" / "bin" / "llama-server.exe"
    if local_build_exe.is_file():
        return local_build_exe
    found = shutil.which("llama-server")
    if found:
        return Path(found)
    raise FileNotFoundError(
        "Could not find llama-server. Run setup_colab.sh, set LLAMA_SERVER, or pass --endpoint."
    )


def _wait_for_health(url: str, proc: subprocess.Popen[Any], timeout_s: float = 180.0) -> None:
    deadline = time.monotonic() + timeout_s
    health_url = url.rstrip("/") + "/health"
    last_err = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"llama-server exited early with code {proc.returncode}")
        try:
            with urllib.request.urlopen(health_url, timeout=5) as resp:
                if resp.status == 200:
                    return
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        time.sleep(1.0)
    raise TimeoutError(f"llama-server did not become healthy at {health_url} within {timeout_s}s ({last_err})")


def _stop_server(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _start_llama_server(m: dict[str, Any], models_dir: Path, results_dir: Path) -> tuple[subprocess.Popen[Any], Any]:
    llama_bin = _find_llama_server()
    gguf_path = models_dir / m["filename"]
    if not gguf_path.is_file():
        raise FileNotFoundError(f"Model GGUF not found: {gguf_path}. Run setup_colab.sh --model {m['id']}.")
    flags = list(m.get("server_flags") or [])
    if "-c" not in flags and "--ctx-size" not in flags:
        flags += ["-c", "65536"]
    cmd = [str(llama_bin), "-m", str(gguf_path), "--host", "127.0.0.1", "--port", LLAMA_PORT, *flags]
    model_results_dir = results_dir / m["id"]
    model_results_dir.mkdir(parents=True, exist_ok=True)
    log_fh = (model_results_dir / "llama_server.log").open("ab")
    print(f"=== Starting llama-server for {m['id']} ===", flush=True)
    proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT)
    try:
        _wait_for_health(f"http://127.0.0.1:{LLAMA_PORT}", proc)
    except Exception:
        _stop_server(proc)
        log_fh.close()
        raise
    return proc, log_fh


# ---------------------------------------------------------------------------
# Resume and packaging helpers
# ---------------------------------------------------------------------------
def load_existing_runs(runs_file: Path, expected_sha256: str) -> dict[tuple[str, int], dict[str, Any]]:
    """Load existing runs.jsonl entries matching expected_sha256 keyed by (case_id, rep)."""
    existing: dict[tuple[str, int], dict[str, Any]] = {}
    if not runs_file.is_file():
        return existing
    for line in runs_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("prompt_sha256") != expected_sha256:
            return {}
        cid = rec.get("case_id")
        rep = rec.get("rep")
        if isinstance(cid, str) and isinstance(rep, int):
            existing[(cid, rep)] = rec
    return existing


def pair_is_complete(
    pair_out: Path,
    selected_cases: list[dict[str, Any]],
    repeat: int,
    expected_sha256: str,
) -> bool:
    runs_file = pair_out / "runs.jsonl"
    existing = load_existing_runs(runs_file, expected_sha256)
    if not existing:
        return False
    needed = {(c["id"], r) for c in selected_cases for r in range(1, repeat + 1)}
    return needed.issubset(existing.keys())


def _zip_results(results_dir: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(results_dir.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=str(Path("results") / p.relative_to(results_dir)))


def _flatten_args(values: list[str]) -> list[str]:
    out: list[str] = []
    for v in values:
        for part in v.split(","):
            part = part.strip()
            if part:
                out.append(part)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", default=["gemma-4-e4b"],
                    help="model ids from models.json (default: gemma-4-e4b)")
    ap.add_argument("--variants", nargs="+", default=["all"],
                    help="variant names or 'all' (default: all)")
    ap.add_argument("--variants-dir", action="append", default=None,
                    help="extra folder of variants (repeatable); bench/prompt_variants_prompts is always read")
    ap.add_argument("--repeat", type=int, default=1,
                    help="runs per case (default: 1 = product settings at temp 0; extra runs use temp 0.2 and seed 1000+rep)")
    ap.add_argument("--shard", default=None,
                    help="I/N: run every N-th non-baseline variant starting at I; v0_current runs in every shard")
    ap.add_argument("--cases", nargs="+", default=None,
                    help="optional subset: case ids, tiers (easy/medium/hard), or categories")
    ap.add_argument("--dataset", type=Path, default=DEFAULT_DATASET,
                    help="path to ported cases.jsonl (default: bench/prompt_variants_performance/dataset/cases.jsonl)")
    ap.add_argument("--endpoint", default=None,
                    help="already running OpenAI-compatible base URL (e.g. http://127.0.0.1:8080/v1); skips starting llama-server")
    ap.add_argument("--fake-llm", choices=["oracle", "oracle_old_doc0"], default=None,
                    help="offline fake LLM for self-check (no server started; 'oracle' answers with expected plans, 'oracle_old_doc0' rewrites product_info to legacy doc_search(<doc_0>, 'text', ...))")
    ap.add_argument("--dry-run", action="store_true",
                    help="print what would run (with each variant's sha256 and case counts) and exit without starting a server")
    ap.add_argument("--timeout", type=float, default=180.0,
                    help="seconds per model call (default: 180)")
    ap.add_argument("--no-infra-retry", action="store_true",
                    help="do not retry a case once on server error or timeout")
    ap.add_argument("--force", action="store_true",
                    help="rerun pairs even if runs.jsonl already covers every selected case and rep for the same prompt sha256")
    ap.add_argument("--models-dir", default=os.environ.get("MODELS_DIR", str(HERE / "models")),
                    help="directory containing downloaded GGUF files")
    ap.add_argument("--out", default=str(HERE / "results"),
                    help="results output directory (default: bench/prompt_variants_performance/results)")
    args = ap.parse_args(argv)
    t0 = time.monotonic()

    if args.repeat < 1:
        print("ERROR: --repeat must be at least 1", file=sys.stderr)
        return 2
    shard_i, shard_n = 1, 1
    if args.shard:
        try:
            shard_i, shard_n = (int(x) for x in args.shard.split("/"))
            assert 1 <= shard_i <= shard_n
        except Exception:  # noqa: BLE001
            print("ERROR: --shard must look like 1/2", file=sys.stderr)
            return 2

    models_by_id = load_models_config()
    selected_models: list[dict[str, Any]] = []
    for mid in _flatten_args(args.models):
        if mid not in models_by_id:
            print(f"ERROR: unknown model '{mid}' (known: {', '.join(models_by_id)})", file=sys.stderr)
            return 2
        selected_models.append(models_by_id[mid])

    extra = [*EXTRA_VARIANT_DIRS, *(Path(d) for d in (args.variants_dir or []))]
    try:
        all_variants = discover_variants(extra_dirs=extra)
        selected_variants = select_variants_with_shard(all_variants, _flatten_args(args.variants), shard_i, shard_n)
    except (ValueError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    try:
        selected_cases = load_cases(args.dataset, args.cases)
    except (ValueError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not selected_cases:
        print("ERROR: no planning cases matched the selection", file=sys.stderr)
        return 2

    results_dir = Path(args.out)
    models_dir = Path(args.models_dir)

    tier_counts = {t: sum(1 for c in selected_cases if c["tier"] == t) for t in TIERS}
    dag_count = sum(1 for c in selected_cases if c["expected"].get("action") == "dag")
    err_count = sum(1 for c in selected_cases if c["expected"].get("action") == "error")

    if args.dry_run:
        print("=== prompt_variants_performance dry run ===")
        print(f"Models ({len(selected_models)}): {', '.join(m['id'] for m in selected_models)}")
        print(f"Variants ({len(selected_variants)}):")
        for v in selected_variants:
            print(f"  - {v.name:<40} sha256={v.sha256[:16]}  size={v.size_bytes} bytes  source={v.source}")
        print(
            f"Planning cases ({len(selected_cases)}): "
            f"easy={tier_counts['easy']}, medium={tier_counts['medium']}, hard={tier_counts['hard']} "
            f"(dag={dag_count}, error={err_count})"
        )
        print(f"Repeat: {args.repeat}" + (f"  Shard: {shard_i}/{shard_n}" if shard_n > 1 else ""))
        endpoint_desc = f"fake-llm:{args.fake_llm}" if args.fake_llm else (args.endpoint or "managed llama-server / cloud")
        print(
            f"Timeout: {args.timeout}s  Endpoint: {endpoint_desc}  "
            f"Infra retry: {'off' if args.no_infra_retry else 'on (once per case on server error/timeout)'}"
        )
        total_runs = len(selected_models) * len(selected_variants) * len(selected_cases) * args.repeat
        print(f"{len(selected_models) * len(selected_variants)} (model x variant) pairs, {total_runs} case runs")
        for m in selected_models:
            for v in selected_variants:
                pair_out = results_dir / m["id"] / v.name
                done = (not args.force) and pair_is_complete(pair_out, selected_cases, args.repeat, v.sha256)
                print(f"  [{'SKIP (complete)' if done else 'RUN'}] model={m['id']} variant={v.name}")
        return 0

    results_dir.mkdir(parents=True, exist_ok=True)
    schedule_log = results_dir / "_schedule.jsonl"
    interrupted = False

    def log_event(**kw: Any) -> None:
        kw["t_min"] = round((time.monotonic() - t0) / 60, 1)
        with schedule_log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(kw) + "\n")

    for m in selected_models:
        if interrupted:
            break
        mid = m["id"]
        provider = m.get("provider", "llama_cpp")
        state: dict[str, Any] = {"proc": None, "log": None}

        def ensure_server() -> tuple[str, str, str | None]:
            if args.fake_llm:
                return f"fake://{args.fake_llm}", mid, None
            if provider == "openai_compatible":
                api_key_env = m.get("api_key_env")
                api_key = _read_api_key(api_key_env) if api_key_env else None
                if api_key_env and not api_key:
                    raise RuntimeError(f"Missing API key env var {api_key_env} for model {mid}")
                return m["base_url"], m["model_name"], api_key
            if args.endpoint:
                return args.endpoint, mid, None
            proc = state["proc"]
            if proc is None or proc.poll() is not None:
                if proc is not None:
                    print(
                        f"WARNING: llama-server for {mid} stopped (exit {proc.returncode}); restarting",
                        file=sys.stderr,
                    )
                    log_event(event="server_restart", model=mid, exit=proc.returncode)
                    if state["log"] is not None:
                        state["log"].close()
                state["proc"], state["log"] = _start_llama_server(m, models_dir, results_dir)
            return f"http://127.0.0.1:{LLAMA_PORT}/v1", mid, None

        try:
            for v in selected_variants:
                pair_out = results_dir / mid / v.name
                runs_file = pair_out / "runs.jsonl"
                if not args.force and pair_is_complete(pair_out, selected_cases, args.repeat, v.sha256):
                    print(f"=== SKIP {mid} / {v.name} (complete runs.jsonl) ===", flush=True)
                    continue

                pair_out.mkdir(parents=True, exist_ok=True)
                existing = {} if args.force else load_existing_runs(runs_file, v.sha256)
                if not existing and runs_file.exists():
                    runs_file.unlink()

                started = time.monotonic()
                llm_url, model_arg, api_key = ensure_server()

                def _make_llm_for_rep(case_obj: dict[str, Any], rep_num: int) -> tuple[LlmCall, float | None, int | None, str]:
                    if args.fake_llm in ("oracle", "oracle_old_doc0"):
                        return (
                            make_oracle_llm(case_obj, use_old_doc0=(args.fake_llm == "oracle_old_doc0")),
                            0.0,
                            None,
                            "as_shipped",
                        )
                    url, mdl, key = ensure_server()
                    if rep_num == 1:
                        return make_llm(url, mdl, key, timeout=args.timeout), 0.0, None, "as_shipped"
                    seed_val = 1000 + rep_num
                    return (
                        make_sampled_llm(url, mdl, key, temperature=0.2, seed=seed_val, timeout=args.timeout),
                        0.2,
                        seed_val,
                        "sampled",
                    )

                def _on_infra_retry() -> None:
                    if not args.fake_llm and not args.endpoint and provider == "llama_cpp":
                        ensure_server()

                print(
                    f"=== RUN {mid} / {v.name} x{args.repeat} ({len(selected_cases)} cases, sha256={v.sha256[:12]}) ===",
                    flush=True,
                )
                done_valid = 0
                done_correct = 0
                done_infra = 0
                total_pair = len(selected_cases) * args.repeat
                idx_pair = 0

                with runs_file.open("a", encoding="utf-8") as fh:
                    for case in selected_cases:
                        for rep in range(1, args.repeat + 1):
                            idx_pair += 1
                            if (case["id"], rep) in existing:
                                rec = existing[(case["id"], rep)]
                            else:
                                rec = run_single_case(
                                    case,
                                    model_id=mid,
                                    variant=v,
                                    rep=rep,
                                    llm_factory=_make_llm_for_rep,
                                    infra_retry=not args.no_infra_retry,
                                    on_infra_retry=_on_infra_retry,
                                )
                                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                                fh.flush()
                            sc = rec.get("score") or {}
                            if sc.get("infra"):
                                done_infra += 1
                            else:
                                done_valid += int(bool(sc.get("valid")))
                                done_correct += int(bool(sc.get("correct")))
                            if idx_pair == total_pair or idx_pair % 25 == 0:
                                scored = idx_pair - done_infra
                                pct_c = (100.0 * done_correct / scored) if scored else 0.0
                                pct_v = (100.0 * done_valid / scored) if scored else 0.0
                                print(
                                    f"  [{idx_pair}/{total_pair}] {mid}/{v.name}: "
                                    f"valid={done_valid}/{scored} ({pct_v:.1f}%) "
                                    f"correct={done_correct}/{scored} ({pct_c:.1f}%) infra={done_infra}",
                                    flush=True,
                                )

                elapsed_min = round((time.monotonic() - started) / 60, 2)
                log_event(
                    event="pair_done",
                    model=mid,
                    variant=v.name,
                    repeat=args.repeat,
                    cases=len(selected_cases),
                    valid=done_valid,
                    correct=done_correct,
                    infra_errors=done_infra,
                    minutes=elapsed_min,
                    prompt_sha256=v.sha256,
                )
        except KeyboardInterrupt:
            print("\nInterrupted (Ctrl-C); stopping server and keeping finished runs.", file=sys.stderr)
            interrupted = True
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR during model {mid}: {exc}", file=sys.stderr)
            log_event(event="error", model=mid, error=str(exc))
            raise
        finally:
            _stop_server(state["proc"])
            if state["log"] is not None:
                state["log"].close()

    try:
        from compare_v2 import compare_results  # noqa: PLC0415

        md_path, csv_path, _ = compare_results(results_dir, args.dataset)
        print(f"Comparison written to {md_path} and {csv_path}")
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: compare_v2 failed: {exc}", file=sys.stderr)
    try:
        from complexity_threshold import write as write_complexity  # noqa: PLC0415

        write_complexity([results_dir], "v0_current", None, results_dir)
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: complexity_threshold failed: {exc}", file=sys.stderr)

    zip_path = results_dir.parent / (f"results_shard{shard_i}of{shard_n}.zip" if shard_n > 1 else "results.zip")
    if results_dir.is_dir():
        _zip_results(results_dir, zip_path)
        print(f"Zipped results to {zip_path} ({zip_path.stat().st_size:,} bytes)")
    return 130 if interrupted else 0


if __name__ == "__main__":
    raise SystemExit(main())
