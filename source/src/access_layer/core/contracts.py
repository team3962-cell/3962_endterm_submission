"""Shared typed contracts for tools. Style follows the team prototype module_contracts_v2.py (pydantic models).

Purpose:
    Define tool specifications, unsigned sign requests, tool results, and ToolContext.

Inputs / Outputs:
    - ArgSpec / ToolSpec: tool signature contracts.
    - SignRequest / ToolResult: unsigned wallet requests and tool execution outputs.
    - ToolContext: dependency-injection container passed into every tool run.

Failure codes:
    - ModuleError("core.contracts", "bad_spec", ...): non-trailing optional arguments in ToolSpec.
    - ModuleError("core.contracts", "bad_origin", ...): unknown origin name in ToolResult.origins.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from .errors import ModuleError
from .policy_config import PolicyConfig
from .rpc import RpcClient
from .tokens import TokenList, default_token_list

ExecClass = Literal["read", "compute", "sign"]
ALLOWED_ORIGINS: frozenset[str] = frozenset(
    {"user", "paste", "doc", "web", "address_book", "ens", "chain", "planner"}
)  # "planner": a number the planner wrote itself (math literal); never trusted, never a source on its own

# Accepted-kind vocabulary for an argument position (addendum 7.3):
#   "currency" "name" "ens" "crypto_address" "amount" "number" "url" "doc"
#                     -> placeholder types <currency_i>, <number_i>, <url_i>, <doc_i> etc.
#   "output:<tool>"   -> an <output_k> produced by that tool ("output:math" = a type: math node)
#   "output:<tool>:<type>" -> typed output from websearch or doc_search (e.g. "output:doc_search:amount")
#   "string"          -> quoted free string (websearch / doc_search / product_info / ask_user / protocol name)
#   "literal"         -> bare literal (math only)


class ArgSpec(BaseModel):
    name: str
    accepted: list[str]
    description: str = ""
    optional: bool = False


class ToolSpec(BaseModel):
    name: str
    description: str
    exec_class: ExecClass
    args: list[ArgSpec] = Field(default_factory=list)
    output_trusted: bool = False  # 7.4: RPC reads, websearch, ens, rates are untrusted

    @field_validator("args")
    @classmethod
    def _validate_optional_trailing(cls, args: list[ArgSpec]) -> list[ArgSpec]:
        seen_optional = False
        for arg in args:
            if arg.optional:
                seen_optional = True
            elif seen_optional:
                raise ModuleError(
                    "core.contracts",
                    "bad_spec",
                    f"non-optional argument {arg.name!r} follows an optional argument",
                    {"arg": arg.name},
                )
        return args


class SignRequest(BaseModel):
    """Unsigned request handed to the bridge. Python never signs."""
    kind: Literal["transaction", "typed_data"]
    chain_id: int
    summary: str
    tx: Optional[dict[str, Any]] = None          # {"to","value" (0x hex wei),"data" (0x hex)}; wallet fills from/nonce/gas
    typed_data: Optional[dict[str, Any]] = None  # {"domain","types","primaryType","message"} (EIP-712)
    display: dict[str, Any] = Field(default_factory=dict)  # resolved recipient/amount/token for the approval window


class ToolResult(BaseModel):
    tool: str
    value: Any = None                           # the node output (<output_k>)
    trusted: bool = False
    origins: set[str] = Field(default_factory=set)
    sign_request: Optional[SignRequest] = None  # set by sign tools; the executor forwards it to the bridge
    reset_sign_request: Optional[SignRequest] = None  # zero-reset approve(spender, 0) run before sign_request
    meta: dict[str, Any] = Field(default_factory=dict)

    @property
    def sign_requests(self) -> list[SignRequest]:
        """Return signing requests in execution order (reset first if present, then main request)."""
        return [req for req in (self.reset_sign_request, self.sign_request) if req is not None]

    @field_validator("origins", mode="before")
    @classmethod
    def _validate_origins(cls, v: Any) -> set[str]:
        if isinstance(v, (str, bytes)) or not isinstance(v, (set, frozenset, list, tuple)):
            raise ModuleError(
                "core.contracts",
                "bad_origin",
                f"origins must be a set of origin names, got {v!r}",
            )
        out: set[str] = set()
        for item in v:
            if not isinstance(item, str) or item not in ALLOWED_ORIGINS:
                raise ModuleError(
                    "core.contracts",
                    "bad_origin",
                    f"unknown origin {item!r}",
                    {"origin": item, "allowed": sorted(ALLOWED_ORIGINS)},
                )
            out.add(item)
        return out


@dataclass
class ToolContext:
    """Everything a tool may touch. Tools use no globals."""
    rpc: Optional[RpcClient] = None
    chain_id: int = 31337
    account: Optional[str] = None                               # user's address, reported by the page after connect
    tokens: TokenList = field(default_factory=default_token_list)
    address_book: dict[str, str] = field(default_factory=dict)  # name (lowercase) -> 0x address
    spenders: dict[str, str] = field(default_factory=dict)      # protocol name (lowercase) -> spender/router address
    ask_user: Optional[Callable[[str], str]] = None
    web_search: Optional[Callable[[str], str]] = None
    config: dict[str, Any] = field(default_factory=dict)
    run_id: str = ""
    fetch_url: Optional[Callable[[str], str]] = None
    search: Optional[Callable[[str], str]] = None
    extract: Optional[Callable[[str, str, str], str]] = None
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    attachments: dict[str, str] = field(default_factory=dict)  # "<doc_1>" / "<paste_1>" -> visible text
    attachment_names: dict[str, str] = field(default_factory=dict)  # "<doc_1>" -> "document1.pdf"
    # FIX64: "<doc_1>" -> {"rendered_text": OCR of the rendered pages or None, "rendered_complete": bool,
    # "from_image": bool (the text itself came from OCR), "is_pdf": bool}
    attachment_views: dict[str, dict[str, Any]] = field(default_factory=dict)
