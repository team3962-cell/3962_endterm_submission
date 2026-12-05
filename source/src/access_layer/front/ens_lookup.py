"""Pre-resolve tagged ENS placeholders (<ens_i>) to <crypto_address_j> before planning.

Purpose:
    Resolve every `<ens_i>` entry in a `TaggedRequest` using the shared
    `access_layer.core.ens.resolve_ens` helper before any planner LLM sees the
    request. Replaces `<ens_i>` in `tagged.text` with `<crypto_address_j>`, keeps
    the original `user`/`paste` origin alongside `ens`, and stores `meta["ens"]`
    so approval cards and chat messages can display `name.eth (0x...)`.

Failure codes (ModuleError):
    - core.ens.bad_ens: non-ASCII or malformed ENS name (before any RPC call).
    - front.ens_lookup.missing_context: rpc is None when `<ens_i>` entries exist.
    - front.ens_lookup.ens_not_found: ENS name has no resolver or zero address.
"""
from __future__ import annotations

import re
from typing import Any

from ..core import ModuleError
from ..core.ens import ENS_REGISTRY, resolve_ens
from ..dag import DictEntry
from .tagger import TaggedRequest

MOD = "front.ens_lookup"
_ENS_PH_RE = re.compile(r"^<ens_(\d+)>$")
_ADDR_PH_RE = re.compile(r"^<crypto_address_(\d+)>$")


def has_ens_entries(tagged: TaggedRequest) -> bool:
    """Return True if *tagged* contains any unresolved `<ens_i>` placeholder entry."""
    return any(_ENS_PH_RE.fullmatch(e.placeholder) is not None for e in tagged.entries)


def resolve_tagged_ens(
    tagged: TaggedRequest,
    rpc: Any,
    *,
    ens_registry: str = ENS_REGISTRY,
    network: str | None = None,
) -> TaggedRequest:
    """Resolve every `<ens_i>` entry in *tagged* into `<crypto_address_j>` before planning.

    `network` (e.g. "Sepolia") is named in the `ens_not_found` message, because a name that
    resolves on mainnet may not resolve on a test network (HC-16).
    """
    if not has_ens_entries(tagged):
        return tagged

    max_addr_idx = 0
    for entry in tagged.entries:
        m = _ADDR_PH_RE.fullmatch(entry.placeholder)
        if m:
            max_addr_idx = max(max_addr_idx, int(m.group(1)))

    new_entries: list[DictEntry] = []
    replacements: dict[str, str] = {}
    for entry in tagged.entries:
        if _ENS_PH_RE.fullmatch(entry.placeholder) is None:
            new_entries.append(entry)
            continue
        raw_name = entry.value
        try:
            res = resolve_ens(raw_name, rpc, ens_registry=ens_registry)
        except ModuleError as exc:
            if exc.code in ("no_resolver", "no_address"):
                disp_name = str(raw_name).strip().lower() if isinstance(raw_name, str) else str(raw_name)
                where = f" on {network}" if network else ""
                raise ModuleError(
                    MOD,
                    "ens_not_found",
                    f"{disp_name} does not point to an address{where}.",
                    {"ens": disp_name, "reason": exc.code, **({"network": network} if network else {})},
                ) from exc
            if exc.code == "missing_context":
                raise ModuleError(
                    MOD,
                    "missing_context",
                    "rpc is required to resolve ENS names before planning",
                ) from exc
            raise
        max_addr_idx += 1
        addr_ph = f"<crypto_address_{max_addr_idx}>"
        replacements[entry.placeholder] = addr_ph
        new_entries.append(
            DictEntry(
                placeholder=addr_ph,
                value=res.address,
                origins=set(entry.origins) | {"ens"},
                meta={**entry.meta, "ens": res.name},
            )
        )

    new_text = tagged.text
    for old_ph, new_ph in replacements.items():
        new_text = new_text.replace(old_ph, new_ph)

    return tagged.model_copy(update={"text": new_text, "entries": new_entries})
