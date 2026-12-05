#!/usr/bin/env python3
"""
Self-contained benchmark runner for Colab L4 (or any machine running llama-server).

Downloads a HuggingFace GGUF model, records checksum + llama-server version +
GGUF metadata, launches llama-server with parallel slots & prompt caching, and
evaluates all cases x runs across the 6 benchmark modes:
  - mode_a_free, mode_a_grammar
  - mode_b_free, mode_b_grammar
  - mode_b_ref_free, mode_b_ref_grammar

Zero non-stdlib runtime dependencies required (uses huggingface_hub / PyYAML if
available, with built-in curl / struct / YAML fallbacks).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None


ALL_MODES = [
    "mode_a_free",
    "mode_a_grammar",
    "mode_b_free",
    "mode_b_grammar",
    "mode_b_ref_free",
    "mode_b_ref_grammar",
]

MODE_TO_GRAMMAR = {
    "mode_a_grammar": "mode_a.gbnf",
    "mode_b_grammar": ("mode_b_planner.gbnf", "mode_b_builder.gbnf"),
    "mode_b_ref_grammar": "mode_b_builder.gbnf",
}

MAX_MODE_A_TURNS = 6
MAX_MODE_B_C1_TURNS = 6


# ---------------------------------------------------------------------------
# Minimal YAML parser fallback (only used if PyYAML is unavailable)
# ---------------------------------------------------------------------------

def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _split_flow_items(inner: str) -> List[str]:
    parts: List[str] = []
    cur: List[str] = []
    in_dq = False
    in_sq = False
    bracket_depth = 0
    escaped = False
    for ch in inner:
        if escaped:
            cur.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_dq:
            cur.append(ch)
            escaped = True
            continue
        if ch == '"' and not in_sq:
            in_dq = not in_dq
            cur.append(ch)
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            cur.append(ch)
            continue
        if not in_dq and not in_sq:
            if ch in "[{":
                bracket_depth += 1
            elif ch in "]}":
                bracket_depth -= 1
            elif ch == "," and bracket_depth == 0:
                parts.append("".join(cur).strip())
                cur = []
                continue
        cur.append(ch)
    if cur:
        parts.append("".join(cur).strip())
    return parts


def _parse_flow_dict(text: str) -> Dict[str, Any]:
    s = text.strip()
    if not (s.startswith("{") and s.endswith("}")):
        raise ValueError(f"Expected flow dict, got: {s!r}")
    out: Dict[str, Any] = {}
    for item in _split_flow_items(s[1:-1]):
        if not item:
            continue
        colon = item.find(":")
        if colon < 0:
            raise ValueError(f"Invalid flow dict item: {item!r}")
        k = item[:colon].strip()
        v_raw = item[colon + 1 :].strip()
        if v_raw.startswith("[") and v_raw.endswith("]"):
            inner = v_raw[1:-1].strip()
            out[k] = [_unquote(x) for x in _split_flow_items(inner) if x] if inner else []
        else:
            out[k] = _unquote(v_raw)
    return out


def _fallback_parse_yaml(text: str) -> Any:
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise ValueError("Empty YAML")
    doc: Dict[str, Any] = {}
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith(" ") or ln.startswith("-"):
            raise ValueError(f"Unexpected indentation at line {i+1}: {ln!r}")
        if ":" not in ln:
            raise ValueError(f"Missing colon at line {i+1}: {ln!r}")
        k, rest = ln.split(":", 1)
        k = k.strip()
        rest = rest.strip()
        # strip trailing inline comment if unquoted
        if rest and not rest.startswith('"') and not rest.startswith("'"):
            if " #" in rest:
                rest = rest.split(" #", 1)[0].rstrip()
        if rest == "{}":
            doc[k] = {}
            i += 1
            continue
        if rest == "[]":
            doc[k] = []
            i += 1
            continue
        if rest:
            doc[k] = _unquote(rest)
            i += 1
            continue
        # Block child (list or dict)
        i += 1
        block_lines: List[str] = []
        while i < len(lines) and (lines[i].startswith("  ") or lines[i].startswith("- ")):
            block_lines.append(lines[i])
            i += 1
        if not block_lines:
            doc[k] = None
            continue
        first = block_lines[0].lstrip()
        if first.startswith("- {"):
            doc[k] = [_parse_flow_dict(bl.lstrip()[2:].strip()) for bl in block_lines]
        elif first.startswith("- "):
            # Could be string list (calls) or dict list (questions)
            if ":" in first[2:] and not first[2:].lstrip().startswith('"'):
                items: List[Dict[str, Any]] = []
                cur_item: Optional[Dict[str, Any]] = None
                for bl in block_lines:
                    stripped = bl.lstrip()
                    if stripped.startswith("- "):
                        if cur_item is not None:
                            items.append(cur_item)
                        cur_item = {}
                        sub = stripped[2:].strip()
                    else:
                        sub = stripped
                    if cur_item is None or ":" not in sub:
                        raise ValueError(f"Malformed list item: {bl!r}")
                    sk, sv = sub.split(":", 1)
                    sv = sv.strip()
                    if sv.startswith("[") and sv.endswith("]"):
                        inner = sv[1:-1].strip()
                        cur_item[sk.strip()] = [_unquote(x) for x in _split_flow_items(inner) if x] if inner else []
                    else:
                        cur_item[sk.strip()] = _unquote(sv)
                if cur_item is not None:
                    items.append(cur_item)
                doc[k] = items
            else:
                doc[k] = [_unquote(bl.lstrip()[2:].strip()) for bl in block_lines]
        else:
            mapping: Dict[str, Any] = {}
            for bl in block_lines:
                if ":" not in bl:
                    raise ValueError(f"Malformed mapping line: {bl!r}")
                mk, mv = bl.strip().split(":", 1)
                mapping[mk.strip()] = _unquote(mv.strip())
            doc[k] = mapping
    return doc


def parse_yaml_doc(text: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Parse YAML after stripping optional <think>...</think> and markdown code fences."""
    cleaned = text.strip()
    # Strip <think>...</think> if present (for driving free-form multi-turn conversations)
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL).strip()
    # Strip surrounding code fences if present
    fence_match = re.match(r"^```(?:ya?ml)?\s*\n(.*?)\n```\s*$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    if not cleaned:
        return None, "empty"

    try:
        if yaml is not None:
            docs = list(yaml.safe_load_all(cleaned))
            if len(docs) != 1 or not isinstance(docs[0], dict):
                return None, "not_single_yaml_dict"
            return docs[0], None
        else:
            parsed = _fallback_parse_yaml(cleaned)
            if not isinstance(parsed, dict):
                return None, "not_dict"
            return parsed, None
    except Exception as exc:
        return None, f"yaml_error: {exc}"


# ---------------------------------------------------------------------------
# GGUF metadata reader + SHA256
# ---------------------------------------------------------------------------

_GGUF_SCALAR_STRUCTS = {
    0: "<B",   # UINT8
    1: "<b",   # INT8
    2: "<H",   # UINT16
    3: "<h",   # INT16
    4: "<I",   # UINT32
    5: "<i",   # INT32
    6: "<f",   # FLOAT32
    7: "<?",   # BOOL
    10: "<Q",  # UINT64
    11: "<q",  # INT64
    12: "<d",  # FLOAT64
}


def _read_gguf_string(f) -> str:
    (length,) = struct.unpack("<Q", f.read(8))
    if length > 10_000_000:
        raise ValueError(f"Unreasonable GGUF string length: {length}")
    raw = f.read(length)
    return raw.decode("utf-8", errors="replace")


def _read_gguf_value(f, vtype: int, max_array_read: int = 32) -> Any:
    if vtype in _GGUF_SCALAR_STRUCTS:
        fmt = _GGUF_SCALAR_STRUCTS[vtype]
        return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]
    if vtype == 8:  # STRING
        return _read_gguf_string(f)
    if vtype == 9:  # ARRAY
        elem_type, arr_len = struct.unpack("<IQ", f.read(12))
        if arr_len <= max_array_read:
            return [_read_gguf_value(f, elem_type, max_array_read) for _ in range(arr_len)]
        # Skip large arrays efficiently if fixed-size scalar, else consume elements
        if elem_type in _GGUF_SCALAR_STRUCTS:
            elem_size = struct.calcsize(_GGUF_SCALAR_STRUCTS[elem_type])
            f.seek(arr_len * elem_size, os.SEEK_CUR)
        else:
            for _ in range(arr_len):
                _read_gguf_value(f, elem_type, max_array_read)
        return f"<array len={arr_len} type={elem_type}>"
    raise ValueError(f"Unknown GGUF value type: {vtype}")


def read_gguf_metadata(path: Path) -> Dict[str, Any]:
    """Read compact GGUF header metadata without loading huge tokenizer arrays."""
    meta: Dict[str, Any] = {}
    try:
        with path.open("rb") as f:
            magic = f.read(4)
            if magic != b"GGUF":
                return {"error": f"Invalid magic: {magic!r}"}
            version, tensor_count, kv_count = struct.unpack("<IQQ", f.read(20))
            meta["gguf_version"] = version
            meta["tensor_count"] = tensor_count
            meta["kv_count"] = kv_count
            kvs: Dict[str, Any] = {}
            for _ in range(kv_count):
                key = _read_gguf_string(f)
                (vtype,) = struct.unpack("<I", f.read(4))
                val = _read_gguf_value(f, vtype)
                # Keep chat_template length/sha instead of giant template dump if huge
                if key == "tokenizer.chat_template" and isinstance(val, str) and len(val) > 1000:
                    kvs[key] = val[:400] + f"... [len={len(val)}]"
                else:
                    kvs[key] = val
            meta["kv"] = kvs
    except Exception as exc:
        meta["error"] = str(exc)
    return meta


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Model download & server lifecycle
# ---------------------------------------------------------------------------

def download_gguf(repo: str, filename: str, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / Path(filename).name
    if target.exists() and target.stat().st_size > 0:
        print(f"[download] Using existing GGUF: {target}")
        return target

    hf_token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")

    try:
        from huggingface_hub import hf_hub_download  # type: ignore

        print(f"[download] Downloading {repo}/{filename} via huggingface_hub...")
        downloaded = hf_hub_download(
            repo_id=repo,
            filename=filename,
            local_dir=str(dest_dir),
            token=hf_token,
        )
        dl_path = Path(downloaded)
        if dl_path.resolve() != target.resolve() and not target.exists():
            shutil.copy2(dl_path, target)
        return target
    except ImportError:
        pass
    except Exception as exc:
        print(f"[download] huggingface_hub failed ({exc}), falling back to curl...")

    url = f"https://huggingface.co/{repo}/resolve/main/{filename}"
    tmp = target.with_suffix(".gguf.part")
    cmd = ["curl", "-fL", "--retry", "3", "-o", str(tmp)]
    if hf_token:
        cmd.extend(["-H", f"Authorization: Bearer {hf_token}"])
    cmd.append(url)
    print(f"[download] Running: {' '.join(cmd)}")
    subprocess.run(cmd, check=True)
    os.replace(tmp, target)
    return target


def find_llama_server(explicit: Optional[str]) -> str:
    if explicit:
        return explicit
    candidates = [
        "/content/llama-b12360/llama-server",
        "/content/llama-b12360/build/bin/llama-server",
        "/content/llama-zaya/build/bin/llama-server",
        "/content/llama.cpp/build/bin/llama-server",
        shutil.which("llama-server") or "",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    raise FileNotFoundError("Could not locate llama-server; pass --llama-server explicitly.")


def _server_env(bin_path: str) -> Dict[str, str]:
    env = os.environ.copy()
    bin_dir = str(Path(bin_path).resolve().parent)
    prev = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = f"{bin_dir}:{prev}" if prev else bin_dir
    return env


def probe_llama_server(bin_path: str) -> Tuple[str, str]:
    env = _server_env(bin_path)
    ver_res = subprocess.run([bin_path, "--version"], capture_output=True, text=True, env=env)
    version_text = (ver_res.stdout + "\n" + ver_res.stderr).strip()
    help_res = subprocess.run([bin_path, "--help"], capture_output=True, text=True, env=env)
    help_text = help_res.stdout + "\n" + help_res.stderr
    return version_text, help_text


def start_llama_server(
    bin_path: str,
    gguf_path: Path,
    port: int,
    parallel: int,
    ctx_size: int,
    cache_reuse: int,
    extra_args: List[str],
    log_path: Path,
) -> Tuple[subprocess.Popen, List[str], str]:
    version_text, help_text = probe_llama_server(bin_path)
    cmd = [
        bin_path,
        "-m", str(gguf_path),
        "-ngl", "99",
        "--parallel", str(parallel),
        "-c", str(ctx_size),
        "--host", "127.0.0.1",
        "--port", str(port),
    ]
    if "--cache-reuse" in help_text:
        cmd.extend(["--cache-reuse", str(cache_reuse)])
    else:
        print("[server] Warning: --cache-reuse not supported by this binary; skipping flag.")

    if re.search(r"--reasoning(?!-)", help_text):
        cmd.extend(["--reasoning", "off"])
    else:
        print("[server] Warning: --reasoning not supported by this binary; skipping flag.")

    if re.search(r"--reasoning-budget\b", help_text):
        cmd.extend(["--reasoning-budget", "0"])
    else:
        print("[server] Warning: --reasoning-budget not supported by this binary (e.g., Zaya1 PR); skipping flag.")

    if extra_args:
        cmd.extend(extra_args)

    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = log_path.open("w", encoding="utf-8")
    print(f"[server] Launching: {' '.join(cmd)}")
    proc = subprocess.Popen(cmd, stdout=log_file, stderr=subprocess.STDOUT, text=True, env=_server_env(bin_path))

    health_url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + 240.0
    while time.time() < deadline:
        if proc.poll() is not None:
            log_file.flush()
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
            raise RuntimeError(f"llama-server exited early with code {proc.returncode}:\n{tail}")
        try:
            with urllib.request.urlopen(health_url, timeout=2.0) as resp:
                if resp.status == 200:
                    print(f"[server] Ready on http://127.0.0.1:{port}")
                    return proc, cmd, version_text
        except Exception:
            pass
        time.sleep(1.0)

    proc.terminate()
    raise TimeoutError(f"llama-server did not become healthy within 240s; see {log_path}")


def fetch_server_props(base_url: str) -> Dict[str, Any]:
    for ep in ("/props", "/v1/models"):
        try:
            with urllib.request.urlopen(f"{base_url.rstrip('/')}{ep}", timeout=5.0) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue
    return {}


# ---------------------------------------------------------------------------
# HTTP /v1/chat/completions client
# ---------------------------------------------------------------------------

def chat_completion(
    base_url: str,
    messages: List[Dict[str, str]],
    temperature: float,
    top_p: float,
    max_tokens: int,
    seed: int,
    grammar: Optional[str] = None,
    timeout: float = 180.0,
) -> Dict[str, Any]:
    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    payload: Dict[str, Any] = {
        "messages": messages,
        "temperature": temperature,
        "top_p": top_p,
        "max_tokens": max_tokens,
        "seed": seed,
        "cache_prompt": True,
        "stream": False,
    }
    if grammar:
        payload["grammar"] = grammar

    body = json.dumps(payload).encode("utf-8")
    last_err: Optional[Exception] = None
    for attempt in range(4):
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_resp = resp.read().decode("utf-8")
            wall_ms = (time.perf_counter() - t0) * 1000.0
            data = json.loads(raw_resp)
            data["_wall_ms"] = wall_ms
            return data
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            last_err = RuntimeError(f"HTTP {exc.code}: {err_body}")
            if exc.code in (500, 502, 503, 504, 429) and attempt < 3:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise last_err
        except Exception as exc:
            last_err = exc
            if attempt < 3:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise RuntimeError(f"Request failed after retries: {last_err}") from last_err
    raise RuntimeError(f"Request failed: {last_err}")


def extract_turn_record(
    resp: Dict[str, Any],
    call_label: str,
    turn_idx: int,
) -> Dict[str, Any]:
    choices = resp.get("choices") or []
    content = ""
    finish_reason = None
    if choices:
        msg = choices[0].get("message") or {}
        content = msg.get("content") or ""
        finish_reason = choices[0].get("finish_reason")

    usage = resp.get("usage") or {}
    timings = resp.get("timings") or {}

    prompt_tokens = timings.get("prompt_n", usage.get("prompt_tokens", 0))
    completion_tokens = timings.get("predicted_n", usage.get("completion_tokens", 0))
    cached_tokens = timings.get(
        "cache_n",
        (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0),
    )
    prompt_ms = float(timings.get("prompt_ms", 0.0) or 0.0)
    predicted_ms = float(timings.get("predicted_ms", 0.0) or 0.0)
    wall_ms = float(resp.get("_wall_ms", 0.0) or 0.0)

    if timings.get("predicted_per_second") is not None:
        tps = float(timings["predicted_per_second"])
    elif predicted_ms > 0 and completion_tokens > 0:
        tps = completion_tokens / (predicted_ms / 1000.0)
    elif wall_ms > 0 and completion_tokens > 0:
        tps = completion_tokens / (wall_ms / 1000.0)
    else:
        tps = 0.0

    return {
        "call": call_label,
        "turn": turn_idx,
        "raw": content,
        "finish_reason": finish_reason,
        "prompt_tokens": int(prompt_tokens or 0),
        "cached_tokens": int(cached_tokens or 0),
        "completion_tokens": int(completion_tokens or 0),
        "prompt_ms": round(prompt_ms, 3),
        "predicted_ms": round(predicted_ms, 3),
        "tps": round(tps, 3),
        "wall_ms": round(wall_ms, 3),
    }


# ---------------------------------------------------------------------------
# Conversation drivers for Mode A, Mode B, Mode B-ref
# ---------------------------------------------------------------------------

def _next_script_reply(
    script: List[Dict[str, str]],
    used_indices: set,
    expect: str,
) -> Optional[str]:
    for idx, step in enumerate(script):
        if idx not in used_indices and step.get("expect") == expect:
            used_indices.add(idx)
            return step["reply"]
    return None


def _fallback_registry_for_calls(calls: Any) -> Optional[str]:
    if not isinstance(calls, list) or not calls:
        return None
    lines = ["<registry>"]
    for c in calls:
        if not isinstance(c, str):
            continue
        m = re.search(r"check_registry\((<[^>]+>)\)", c)
        if m:
            lines.append(f"{m.group(1)}: NONE")
    if len(lines) == 1:
        return None
    lines.append("</registry>")
    return "\n".join(lines)


def _run_planner_loop(
    base_url: str,
    system_prompt: str,
    case: Dict[str, Any],
    call_label: str,
    terminal_actions: Tuple[str, ...],
    max_turns: int,
    temperature: float,
    top_p: float,
    max_tokens: int,
    seed: int,
    grammar: Optional[str],
) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]], Optional[Dict[str, Any]], str]:
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": case["user_message"]},
    ]
    turns: List[Dict[str, Any]] = []
    script = case.get("script") or []
    used_script: set = set()
    last_parsed: Optional[Dict[str, Any]] = None
    reason = "max_turns"

    for turn_idx in range(1, max_turns + 1):
        resp = chat_completion(
            base_url=base_url,
            messages=messages,
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            seed=seed,
            grammar=grammar,
        )
        trec = extract_turn_record(resp, call_label, turn_idx)
        turns.append(trec)
        messages.append({"role": "assistant", "content": trec["raw"]})

        parsed, err = parse_yaml_doc(trec["raw"])
        if parsed is None:
            reason = f"parse_error:{err}"
            last_parsed = None
            break

        last_parsed = parsed
        action = parsed.get("action")
        if action in terminal_actions:
            reason = str(action)
            break

        if action == "lookup":
            reply = _next_script_reply(script, used_script, "lookup")
            if reply is None:
                reply = _fallback_registry_for_calls(parsed.get("calls"))
                if reply is None:
                    reason = "unexpected_lookup"
                    break
            messages.append({"role": "user", "content": reply})
            continue

        if action == "ask_user":
            reply = _next_script_reply(script, used_script, "ask_user")
            if reply is None:
                reason = "unexpected_ask_user"
                break
            messages.append({"role": "user", "content": reply})
            continue

        reason = f"invalid_action:{action}"
        break

    return messages, turns, last_parsed, reason


def build_call2_user_message(
    user_message: str,
    resolved: Any,
    tasks: Any,
) -> Optional[str]:
    """Construct the exact Mode B Call 2 single user message per TEST_CASES.md."""
    if not isinstance(tasks, list) or not tasks:
        return None
    if resolved is None:
        resolved = {}
    if not isinstance(resolved, dict):
        return None

    res_lines = [f"{k}: {v}" for k, v in resolved.items()]
    task_lines: List[str] = []
    for t in tasks:
        if not isinstance(t, dict):
            return None
        tid = t.get("id")
        tool = t.get("tool")
        task_text = t.get("task")
        if not tid or not tool or task_text is None:
            return None
        escaped_task = str(task_text).replace("\\", "\\\\").replace('"', '\\"')
        task_lines.append(f'- {{id: {tid}, tool: {tool}, task: "{escaped_task}"}}')

    parts = [user_message.rstrip()]
    parts.append("<resolved>")
    if res_lines:
        parts.extend(res_lines)
    parts.append("</resolved>")
    parts.append("<tasks>")
    parts.extend(task_lines)
    parts.append("</tasks>")
    return "\n".join(parts)


def run_single_item(
    base_url: str,
    mode: str,
    case: Dict[str, Any],
    run_idx: int,
    seed: int,
    prompts: Dict[str, str],
    grammars: Dict[str, str],
    temperature: float,
    top_p: float,
    max_tokens: int,
) -> Dict[str, Any]:
    case_id = case["id"]
    tier = case.get("tier", "")
    is_grammar = mode.endswith("_grammar")

    result: Dict[str, Any] = {
        "case_id": case_id,
        "tier": tier,
        "mode": mode,
        "run": run_idx,
        "seed": seed,
        "expected_final": case.get("expected_final"),
    }

    if mode in ("mode_a_free", "mode_a_grammar"):
        grammar = grammars["mode_a"] if is_grammar else None
        messages, turns, _, reason = _run_planner_loop(
            base_url=base_url,
            system_prompt=prompts["one_model"],
            case=case,
            call_label="mode_a",
            terminal_actions=("dag", "error"),
            max_turns=MAX_MODE_A_TURNS,
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            seed=seed,
            grammar=grammar,
        )
        result["messages"] = messages
        result["turns"] = turns
        result["final_raw"] = turns[-1]["raw"] if turns else ""
        result["terminated_reason"] = reason

    elif mode in ("mode_b_free", "mode_b_grammar"):
        g1 = grammars["mode_b_planner"] if is_grammar else None
        g2 = grammars["mode_b_builder"] if is_grammar else None

        c1_msgs, c1_turns, c1_parsed, c1_reason = _run_planner_loop(
            base_url=base_url,
            system_prompt=prompts["two_model_1_planner"],
            case=case,
            call_label="mode_b_call1",
            terminal_actions=("plan", "error"),
            max_turns=MAX_MODE_B_C1_TURNS,
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            seed=seed,
            grammar=g1,
        )
        result["call1_messages"] = c1_msgs
        result["call1_turns"] = c1_turns
        result["call1_final_raw"] = c1_turns[-1]["raw"] if c1_turns else ""
        result["call1_terminated_reason"] = c1_reason

        all_turns = list(c1_turns)
        if c1_reason == "plan" and c1_parsed is not None:
            c2_user_msg = build_call2_user_message(
                case["user_message"],
                c1_parsed.get("resolved"),
                c1_parsed.get("tasks"),
            )
            if c2_user_msg is None:
                result["messages"] = c1_msgs
                result["turns"] = all_turns
                result["final_raw"] = result["call1_final_raw"]
                result["terminated_reason"] = "call1_malformed_plan"
            else:
                c2_msgs = [
                    {"role": "system", "content": prompts["two_model_2_dag_builder"]},
                    {"role": "user", "content": c2_user_msg},
                ]
                resp2 = chat_completion(
                    base_url=base_url,
                    messages=c2_msgs,
                    temperature=temperature,
                    top_p=top_p,
                    max_tokens=max_tokens,
                    seed=seed,
                    grammar=g2,
                )
                t2 = extract_turn_record(resp2, "mode_b_call2", 1)
                c2_msgs.append({"role": "assistant", "content": t2["raw"]})
                all_turns.append(t2)

                c2_parsed, c2_err = parse_yaml_doc(t2["raw"])
                c2_action = c2_parsed.get("action") if c2_parsed else f"parse_error:{c2_err}"

                result["call2_user_message"] = c2_user_msg
                result["call2_messages"] = c2_msgs
                result["call2_turns"] = [t2]
                result["messages"] = c2_msgs
                result["turns"] = all_turns
                result["final_raw"] = t2["raw"]
                result["terminated_reason"] = f"plan_to_{c2_action}"
        else:
            # Handle ISSUES.md Issue 1: if Call 1 outputs error (including forbidden_flow), Call 2 is not run
            result["messages"] = c1_msgs
            result["turns"] = all_turns
            result["final_raw"] = result["call1_final_raw"]
            if c1_reason == "error" and c1_parsed is not None:
                result["terminated_reason"] = f"call1_error:{c1_parsed.get('error', 'unknown')}"
            else:
                result["terminated_reason"] = f"call1_failed:{c1_reason}"

    elif mode in ("mode_b_ref_free", "mode_b_ref_grammar"):
        ref_table = (case.get("reference") or {}).get("mode_b_table")
        if not isinstance(ref_table, dict) or "tasks" not in ref_table:
            result["messages"] = []
            result["turns"] = []
            result["final_raw"] = ""
            result["terminated_reason"] = "skipped_non_plan_reference"
            result["total_wall_ms"] = 0.0
            result["mean_tps"] = 0.0
            result["total_prompt_tokens"] = 0
            result["total_completion_tokens"] = 0
            result["num_turns"] = 0
            return result

        c2_user_msg = build_call2_user_message(
            case["user_message"],
            ref_table.get("resolved"),
            ref_table.get("tasks"),
        )
        if c2_user_msg is None:
            raise ValueError(f"Malformed reference.mode_b_table in case {case_id}")

        g2 = grammars["mode_b_builder"] if is_grammar else None
        c2_msgs = [
            {"role": "system", "content": prompts["two_model_2_dag_builder"]},
            {"role": "user", "content": c2_user_msg},
        ]
        resp2 = chat_completion(
            base_url=base_url,
            messages=c2_msgs,
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            seed=seed,
            grammar=g2,
        )
        t2 = extract_turn_record(resp2, "mode_b_call2", 1)
        c2_msgs.append({"role": "assistant", "content": t2["raw"]})
        c2_parsed, c2_err = parse_yaml_doc(t2["raw"])
        c2_action = c2_parsed.get("action") if c2_parsed else f"parse_error:{c2_err}"

        result["call2_user_message"] = c2_user_msg
        result["messages"] = c2_msgs
        result["turns"] = [t2]
        result["final_raw"] = t2["raw"]
        result["terminated_reason"] = str(c2_action)

    else:
        raise ValueError(f"Unknown mode: {mode}")

    turns_list = result.get("turns") or []
    total_wall = sum(float(t.get("wall_ms", 0.0)) for t in turns_list)
    total_pred_ms = sum(float(t.get("predicted_ms", 0.0)) for t in turns_list)
    total_comp_tok = sum(int(t.get("completion_tokens", 0)) for t in turns_list)
    total_prompt_tok = sum(int(t.get("prompt_tokens", 0)) for t in turns_list)
    if total_pred_ms > 0 and total_comp_tok > 0:
        mean_tps = total_comp_tok / (total_pred_ms / 1000.0)
    elif turns_list:
        mean_tps = sum(float(t.get("tps", 0.0)) for t in turns_list) / len(turns_list)
    else:
        mean_tps = 0.0

    result["total_wall_ms"] = round(total_wall, 3)
    result["mean_tps"] = round(mean_tps, 3)
    result["total_prompt_tokens"] = total_prompt_tok
    result["total_completion_tokens"] = total_comp_tok
    result["num_turns"] = len(turns_list)
    return result


# ---------------------------------------------------------------------------
# Main runner
# ---------------------------------------------------------------------------

def infer_model_slug(repo: Optional[str], filename: Optional[str], gguf_path: Path) -> str:
    stem = gguf_path.stem
    # Remove common quantization suffixes for cleaner slug if desired, or keep full stem
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", stem).strip("_")
    return slug


def load_cases(dataset_path: Path, filter_ids: Optional[set]) -> List[Dict[str, Any]]:
    cases: List[Dict[str, Any]] = []
    with dataset_path.open("r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)
            if filter_ids and obj["id"] not in filter_ids:
                continue
            cases.append(obj)
    return cases


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local wallet-planner benchmark on llama-server.")
    parser.add_argument("--repo", help="HuggingFace repo ID (e.g. ibm-granite/granite-4.2-3b-GGUF)")
    parser.add_argument("--filename", help="GGUF filename in the HF repo")
    parser.add_argument("--gguf-path", help="Local path to an existing GGUF file (skips download if set)")
    parser.add_argument("--model-slug", help="Output folder / metadata slug (defaults to GGUF stem)")
    parser.add_argument("--model-name", help="Human-readable model name for metadata")
    parser.add_argument("--params", help="Parameter count label (e.g. '3B', '8B')")
    parser.add_argument("--quant", help="Quantization label (e.g. 'Q4_K_M')")
    parser.add_argument("--models-dir", default="/content/models", help="Directory to store downloaded GGUFs")
    parser.add_argument("--llama-server", default=None, help="Path to llama-server binary")
    parser.add_argument("--server-url", default=None, help="Existing llama-server URL (skips launching server)")
    parser.add_argument("--extra-server-args", default="", help="Extra CLI args passed to llama-server")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--parallel", type=int, default=8)
    parser.add_argument("--ctx-size", type=int, default=65536, help="Total KV context across --parallel slots (65536 = 8192/slot for 8 slots)")
    parser.add_argument("--cache-reuse", type=int, default=256)
    parser.add_argument("--dataset", default="dataset/cases.jsonl")
    parser.add_argument("--prompts-dir", default="prompts")
    parser.add_argument("--one-model-prompt", default=None, help="Optional explicit path to override one_model.txt")
    parser.add_argument("--grammars-dir", default="scripts/grammars")
    parser.add_argument("--results-dir", default="results")
    parser.add_argument("--modes", default=",".join(ALL_MODES), help="Comma-separated modes to run")
    parser.add_argument("--cases", default="", help="Optional comma-separated case IDs to run")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--top-p", type=float, default=0.95)
    parser.add_argument("--max-tokens", type=int, default=1024)
    parser.add_argument("--seed-base", type=int, default=1000)
    parser.add_argument("--workers", type=int, default=8, help="ThreadPoolExecutor worker count")
    parser.add_argument("--resume", action="store_true", help="Skip already-completed <run>.json files")
    args = parser.parse_args()

    if not args.gguf_path and not (args.repo and args.filename):
        parser.error("Provide either --gguf-path or both --repo and --filename.")

    if args.gguf_path:
        gguf_path = Path(args.gguf_path)
        if not gguf_path.exists():
            raise FileNotFoundError(f"GGUF not found: {gguf_path}")
    else:
        gguf_path = download_gguf(args.repo, args.filename, Path(args.models_dir))

    model_slug = args.model_slug or infer_model_slug(args.repo, args.filename, gguf_path)
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    for m in modes:
        if m not in ALL_MODES:
            raise ValueError(f"Invalid mode {m!r}; choose from {ALL_MODES}")

    filter_ids = {c.strip() for c in args.cases.split(",") if c.strip()} if args.cases else None
    dataset_path = Path(args.dataset)
    cases = load_cases(dataset_path, filter_ids)
    if not cases:
        raise RuntimeError(f"No cases loaded from {dataset_path}")

    prompts_dir = Path(args.prompts_dir)
    one_model_path = Path(args.one_model_prompt) if args.one_model_prompt else (prompts_dir / "one_model.txt")
    prompts = {
        "one_model": one_model_path.read_text(encoding="utf-8"),
        "two_model_1_planner": (prompts_dir / "two_model_1_planner.txt").read_text(encoding="utf-8"),
        "two_model_2_dag_builder": (prompts_dir / "two_model_2_dag_builder.txt").read_text(encoding="utf-8"),
    }

    grammars_dir = Path(args.grammars_dir)
    grammars = {
        "mode_a": (grammars_dir / "mode_a.gbnf").read_text(encoding="utf-8"),
        "mode_b_planner": (grammars_dir / "mode_b_planner.gbnf").read_text(encoding="utf-8"),
        "mode_b_builder": (grammars_dir / "mode_b_builder.gbnf").read_text(encoding="utf-8"),
    }

    results_dir = Path(args.results_dir)
    raw_root = results_dir / "raw" / model_slug
    meta_path = results_dir / "models_metadata" / f"{model_slug}.json"

    print(f"[meta] Computing SHA256 for {gguf_path}...")
    gguf_sha256 = compute_sha256(gguf_path)
    gguf_size = gguf_path.stat().st_size
    gguf_meta = read_gguf_metadata(gguf_path)
    dataset_sha256 = compute_sha256(dataset_path)

    server_proc: Optional[subprocess.Popen] = None
    server_cmd: List[str] = []
    server_version = "external"

    if args.server_url:
        base_url = args.server_url.rstrip("/")
        print(f"[server] Connecting to existing server at {base_url}")
    else:
        llama_bin = find_llama_server(args.llama_server)
        extra_args = shlex.split(args.extra_server_args) if args.extra_server_args else []
        log_path = results_dir / "logs" / f"{model_slug}_server.log"
        server_proc, server_cmd, server_version = start_llama_server(
            bin_path=llama_bin,
            gguf_path=gguf_path,
            port=args.port,
            parallel=args.parallel,
            ctx_size=args.ctx_size,
            cache_reuse=args.cache_reuse,
            extra_args=extra_args,
            log_path=log_path,
        )
        base_url = f"http://127.0.0.1:{args.port}"

    try:
        server_props = fetch_server_props(base_url)
        kv = gguf_meta.get("kv", {}) if isinstance(gguf_meta, dict) else {}
        metadata = {
            "model_slug": model_slug,
            "model_name": args.model_name or kv.get("general.name") or model_slug,
            "repo": args.repo,
            "filename": args.filename or gguf_path.name,
            "gguf_path": str(gguf_path),
            "sha256": gguf_sha256,
            "file_size_bytes": gguf_size,
            "params": args.params or kv.get("general.parameter_count") or kv.get("general.size_label"),
            "quant": args.quant or _infer_quant_from_name(gguf_path.name),
            "llama_server_version": server_version,
            "llama_server_cmd": server_cmd,
            "sampling": {
                "temperature": args.temperature,
                "top_p": args.top_p,
                "max_tokens": args.max_tokens,
                "seed_policy": f"{args.seed_base} + run_idx (1..{args.runs})",
            },
            "dataset_path": str(dataset_path),
            "dataset_sha256": dataset_sha256,
            "gguf_metadata": gguf_meta,
            "server_props": server_props,
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        atomic_write_json(meta_path, metadata)
        print(f"[meta] Saved metadata to {meta_path}")

        print_lock = threading.Lock()
        total_errors = 0
        for mode in modes:
            tasks_to_run: List[Tuple[Dict[str, Any], int, Path]] = []
            skipped = 0
            for case in cases:
                for run_idx in range(1, args.runs + 1):
                    out_path = raw_root / mode / case["id"] / f"{run_idx}.json"
                    if args.resume and out_path.exists() and out_path.stat().st_size > 0:
                        skipped += 1
                        continue
                    tasks_to_run.append((case, run_idx, out_path))

            total = len(tasks_to_run)
            print(f"\n[run] Mode {mode}: {total} pending ({skipped} resumed/skipped) across {args.workers} workers")
            if not tasks_to_run:
                continue

            t_mode_start = time.perf_counter()
            completed = 0
            errors = 0

            def _worker(item: Tuple[Dict[str, Any], int, Path]) -> Tuple[str, int, str]:
                case_obj, r_idx, dst = item
                seed = args.seed_base + r_idx
                res = run_single_item(
                    base_url=base_url,
                    mode=mode,
                    case=case_obj,
                    run_idx=r_idx,
                    seed=seed,
                    prompts=prompts,
                    grammars=grammars,
                    temperature=args.temperature,
                    top_p=args.top_p,
                    max_tokens=args.max_tokens,
                )
                res["model_slug"] = model_slug
                atomic_write_json(dst, res)
                return case_obj["id"], r_idx, res.get("terminated_reason", "")

            with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
                futures = [pool.submit(_worker, item) for item in tasks_to_run]
                for fut in concurrent.futures.as_completed(futures):
                    completed += 1
                    try:
                        cid, r_idx, reason = fut.result()
                        if completed % 20 == 0 or completed == total:
                            elapsed = time.perf_counter() - t_mode_start
                            with print_lock:
                                print(
                                    f"  [{mode}] {completed}/{total} ({elapsed:.1f}s) "
                                    f"last={cid}#{r_idx} -> {reason}"
                                )
                    except Exception as exc:
                        errors += 1
                        with print_lock:
                            print(f"  [{mode}] ERROR ({completed}/{total}): {exc}", file=sys.stderr)

            if errors:
                total_errors += errors
                print(f"[run] Mode {mode} finished with {errors} worker error(s).", file=sys.stderr)

    finally:
        if server_proc is not None and server_proc.poll() is None:
            print("[server] Stopping llama-server...")
            server_proc.terminate()
            try:
                server_proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server_proc.kill()

    print(f"\n[done] Results saved under {raw_root}")
    return 1 if total_errors else 0


def _infer_quant_from_name(name: str) -> Optional[str]:
    m = re.search(r"(Q\d+_[A-Za-z0-9_]+|IQ\d+_[A-Za-z0-9_]+|F16|BF16)", name, flags=re.IGNORECASE)
    return m.group(1) if m else None


if __name__ == "__main__":
    raise SystemExit(main())
