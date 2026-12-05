"""The app's own live information document, read by product_info (and legacy doc_search on <doc_0>).

Purpose:
    Questions about the app and the current session ("tell me about this app", "what is my address",
    "which network am I on", "how many tools are there", "which model is planning") are answered
    from this document: every run carries it as the reserved attachment <doc_0>, and the planner
    reads it with product_info("...") (legacy doc_search(<doc_0>, 'text', "...") stays accepted).

    In local-reader mode, the document is rebuilt for every run from the live session, so it
    shows the current wallet, network, node, models, settings, tools and token caps. In
    cloud-reader mode, a zero-fingerprint static template with ``{{slot}}`` placeholders is sent
    to the cloud reader and expanded locally after reading, so no user/session data leaves the
    computer. Saved contacts and address book entries are never included in <doc_0>.

Safety:
    - Read only as type 'text' through product_info or doc_search(<doc_0>, 'text', ...) (enforced
      in doc_search and dag.static_checks), whose answer is only shown to the user; no action can
      take a value from it.
    - No secrets: API keys, ticket codes and the pincode are never included (only whether set).
    - No contacts: contact names, counts, and addresses are never included (check_registry answers
      contact lookups; Settings -> Help guides users to their Address Book and missing details).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Iterable, Optional

from ..core.tokens import chain_name, format_amount
from ..core.help_topics import HELP_SECTIONS

APP_INFO_ID = "<doc_0>"
APP_INFO_NAME = "app info"
HELP_SECTION_GUIDANCE = "You can check Help in Settings (Settings -> Help) for this."
HELP_LINK_MARKER = "[[OPEN_HELP]]"


def help_link(topic_id: str) -> str:
    """Marker that opens Settings -> Help at one section or answer (ids in app/help_topics.py)."""
    return f"[[OPEN_HELP:{topic_id}]]"
MANIFEST_LINE = (
    '[app info: use product_info("...") for questions about this app or the current session: about the app, '
    "the connected wallet address, network, RPC node, exchange, web search provider, AI models, "
    "settings, planner mode, transaction tracking, outbound network mode, the tools and their count, "
    "token caps, supported tokens and their contract addresses, built-in router and spender addresses, "
    "and guidance to Settings -> Help for the address book, the blocklist or any info not available in this document]"
)

ABOUT = (
    "Kibo is a local Ethereum wallet assistant (the Access Layer). You type a request in plain words; "
    "a planner AI model turns it into a plan (a graph of tool calls); deterministic checks verify the plan "
    "against your request and your policy; you approve the plan, and every signing step is signed by you "
    "in your own browser wallet (MetaMask, Rabby, ...). The app never holds your keys and never signs anything itself. "
    "Names, amounts and addresses are replaced with placeholders before any AI model sees the request, "
    "so a cloud model never sees your contacts' addresses. Values from documents and web pages are treated "
    "as untrusted and are shown on the approval card. Token caps and auto-approve limits come from your "
    "policy file. It works on the local Anvil test chain, the Sepolia testnet and Ethereum mainnet."
)

STATIC_PLACEHOLDER_NOTE = (
    "Placeholder tokens written as {{slot}} represent live local session values substituted by the app "
    "locally after reading; copy the exact {{slot}} token verbatim when answering about that field."
)

ADDRESS_BOOK_AND_HELP_LINES: tuple[str, ...] = (
    "# Address book and Help section",
    f"Address book and saved contacts: {HELP_SECTION_GUIDANCE} {help_link('contacts')}",
    "Blocklist: addresses you never pay or give permission to. Add or remove them in Settings -> Blocklist, "
    "then press Save. It is checked only at signing steps (send, approve, permit, swap) on the address the "
    "step would use, so asking whether a blocked address is valid or checking its balance still runs. "
    f"Blocked addresses are not listed in this document. {help_link('blocklist')}",
    f"Anything else not listed above: {HELP_SECTION_GUIDANCE} {HELP_LINK_MARKER}",
)


def _help_topic_lines() -> list[str]:
    """One line per Help section and answer, each with the marker that opens it, so a question about
    how to do something is answered with a link to the exact Help answer."""
    out = [
        "# Help topics",
        "Each line is a question that Settings -> Help answers. When the user asks about one of these, answer "
        "with that line's Help sentence and copy its [[OPEN_HELP:...]] marker exactly.",
    ]
    for sid, title, items in HELP_SECTIONS:
        out.append(f"{title}: see Settings -> Help. {help_link(sid)}")
        for iid, question in items:
            out.append(f"- {question} Settings -> Help explains it. {help_link(iid)}")
    out.append(f"Messages the app shows and what to do: see Settings -> Help. {help_link('messages')}")
    return out


HELP_TOPIC_LINES: tuple[str, ...] = tuple(_help_topic_lines())

_SLOT_RE = re.compile(r"\{\{([a-z0-9_]+)\}\}")


@dataclass
class AppInfoInputs:
    account: str
    chain_id: int
    wallet_name: str = ""
    rpc_label: str = ""
    rpc_kind: str = ""
    rpc_verified: Optional[bool] = None
    rpc_options: list[str] = field(default_factory=list)
    exchange_label: Optional[str] = None
    search_label: Optional[str] = None
    local_model: Optional[str] = None
    cloud_model: Optional[str] = None
    cloud_kind: Optional[str] = None
    cloud_effort: Optional[str] = None
    model_options: list[str] = field(default_factory=list)
    reader: str = "local"
    cloud_threshold: Optional[int] = None
    cloud_planner_ask: Optional[bool] = None
    allow_remote_extractor: Optional[bool] = None
    ask_before_every_signing: Optional[bool] = None
    permit_expiry_seconds: Optional[int] = None
    max_permit_deadline_seconds: Optional[int] = None
    permit_expiry_mode: Optional[str] = None  # "default" or "ask" (Permit2 expiry set every time)
    caps: dict[str, tuple[str, str]] = field(default_factory=dict)  # symbol -> (per request, per recipient)
    auto_approve: dict[str, str] = field(default_factory=dict)
    tools: list[tuple[str, str, str]] = field(default_factory=list)  # (name, kind, description)
    tokens: list[str] = field(default_factory=list)
    contacts: list[str] = field(default_factory=list)
    spenders: list[str] = field(default_factory=list)  # protocol names usable as spender on this network
    exchanges: list[str] = field(default_factory=list)  # exchanges available on this network
    exchange_router: Optional[str] = None
    planner_mode: Optional[str] = None  # "local" or "cloud"
    receipt_source: Optional[str] = None  # "wallet" or "public"
    network_mode: Optional[str] = None  # "tor" or "direct"
    own_ip_fallback: Optional[str] = None  # "ask" or "never" (net.transport.OWN_IP_FALLBACKS)
    spender_addresses: dict[str, str] = field(default_factory=dict)  # named protocol/router -> 0x address on this chain
    token_addresses: dict[str, str] = field(default_factory=dict)  # ERC-20 symbol -> 0x address on this chain


def _yes_no(value: Optional[bool]) -> str:
    return "unknown" if value is None else ("yes" if value else "no")


def _expiry_mode(mode: Optional[str]) -> str:
    """Settings -> Signing -> Permits: the Permit2 expiry switch, in the words the page uses."""
    return "set every time (you pick a date and time)" if mode == "ask" else "default (the expiry above)"


def _minutes(seconds: Optional[int]) -> str:
    if seconds is None:
        return "unknown"
    mins = seconds / 60
    return f"{int(mins)} minutes" if mins == int(mins) else f"{mins:g} minutes"


def _lines(items: Iterable[str]) -> list[str]:
    return [f"- {i}" for i in items]


_KIND_WORDS = {"read": "reads data", "sign": "needs your signature", "compute": "computes", "ask": "asks you"}

# Tool groups for questions such as "list the smart contract tools". A tool not listed here falls under
# "Other tools", so a new tool still appears in the document.
TOOL_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Sending tokens (ETH transfer, or the token contract for ERC-20)", ("send",)),
    (
        "Swaps (page's exchange by default, or another exchange named in the request that settings offer: Uniswap V2 or SushiSwap V2)",
        ("swap", "swap_and_send", "get_exchange_Rate"),
    ),
    (
        "Approvals and permits (ERC-20 token contracts, EIP-2612)",
        ("approve", "permit", "revoke_allowance", "allowance", "transferfrom"),
    ),
    (
        "Permit2 (the Permit2 contract)",
        (
            "approve_permit2",
            "set_permit2_allowance",
            "sign_permit2_permit",
            "permit2_transferfrom",
            "get_permit2_allowance",
            "get_permit2_expiry_time",
        ),
    ),
    ("Balances (reads the chain)", ("get_bal",)),
    ("Your approvals record (this app's own list)", ("list_approvals",)),
    ("Helpers (no blockchain call)", ("math", "ask_user", "check_registry", "doc_search", "product_info", "websearch", "ens_resolve")),
)
# Tools that call a smart contract or build a call/signature for one.
SMART_CONTRACT_TOOLS = frozenset(
    {
        "approve", "permit", "revoke_allowance", "allowance", "transferfrom",
        "approve_permit2", "set_permit2_allowance", "sign_permit2_permit", "permit2_transferfrom",
        "get_permit2_allowance", "get_permit2_expiry_time", "swap", "swap_and_send", "get_exchange_Rate",
    }
)


def _receipt_source_text(receipt_source: Optional[str]) -> str:
    if receipt_source == "public":
        return "public RPC"
    if receipt_source == "wallet":
        return "browser wallet (with public RPC fallback)"
    return "unknown"


def _network_mode_text(network_mode: Optional[str]) -> str:
    if network_mode == "tor":
        return "Tor"
    if network_mode == "direct":
        return "Direct (own IP)"
    return "unknown"


def _planner_mode_text(planner_mode: Optional[str]) -> str:
    if planner_mode == "cloud":
        return "cloud (always use cloud planner)"
    if planner_mode == "local":
        return "local (cloud only above complexity threshold)"
    return "unknown"


def _network_type_text(chain_id: int) -> str:
    if chain_id == 31337:
        return "local test chain"
    if chain_id == 11155111:
        return "testnet"
    if chain_id == 1:
        return "Ethereum mainnet (real money)"
    return "network"


def _cloud_model_text(info: AppInfoInputs) -> str:
    base = info.cloud_model or "none configured"
    if info.cloud_model and info.cloud_kind:
        return f"{base} ({info.cloud_kind})"
    return base


def _tools_section_lines(
    tools: list[tuple[str, str, str]],
    *,
    enabled_tools_line: Optional[str] = None,
) -> list[str]:
    names = [name for name, _kind, _desc in tools]
    out: list[str] = [
        "# Tools",
        f"Number of tools available: {len(tools)}",
        f"Tool names: {', '.join(names)}",
    ]
    if enabled_tools_line is not None:
        out.append(enabled_tools_line)
    signing = [n for n, kind, _d in tools if kind == "sign"]
    reading = [n for n, kind, _d in tools if kind != "sign"]
    out.append(f"Tools that need your signature ({len(signing)}): {', '.join(signing) or 'none'}")
    out.append(f"Tools that only read or compute, no signature ({len(reading)}): {', '.join(reading) or 'none'}")
    contract = [n for n in names if n in SMART_CONTRACT_TOOLS]
    out.append(
        f"Smart contract tools, which call a token, Permit2 or exchange router contract "
        f"(Uniswap V2 or SushiSwap V2) ({len(contract)}): "
        f"{', '.join(contract) or 'none'}"
    )
    out.append("send moves ETH directly, or calls the token contract when the token is an ERC-20.")
    grouped: set[str] = set()
    out.append("Tools by group:")
    for title, members in TOOL_GROUPS:
        present = [n for n in members if n in names]
        if present:
            grouped.update(present)
            out.append(f"- {title}: {', '.join(present)}")
    other = [n for n in names if n not in grouped]
    if other:
        out.append(f"- Other tools: {', '.join(other)}")
    out.append("What each tool does:")
    out += _lines(f"{name} ({_KIND_WORDS.get(kind, kind)}): {desc}" for name, kind, desc in tools)
    out.append("")
    return out


def build_app_info_slots(info: AppInfoInputs) -> dict[str, str]:
    """Return the local-only substitution map for {{slot}} tokens in build_static_app_info().

    Never includes contacts (names or counts), secrets, raw URLs, or local file paths.
    """
    net = chain_name(info.chain_id)
    own_ip_fallback = (
        info.own_ip_fallback
        if info.network_mode == "tor" and info.own_ip_fallback
        else "not applicable (Direct mode)"
        if info.network_mode == "direct"
        else info.own_ip_fallback or "unknown"
    )
    enabled_names = [name for name, _kind, _desc in info.tools]
    return {
        "account": info.account,
        "wallet_name": info.wallet_name or "browser wallet",
        "network": net,
        "chain_id": str(info.chain_id),
        "network_type": _network_type_text(info.chain_id),
        "rpc_in_use": f"{info.rpc_label or 'unknown'} ({info.rpc_kind or 'unknown'})",
        "rpc_verified": _yes_no(info.rpc_verified),
        "rpc_options": ", ".join(info.rpc_options) if info.rpc_options else "none",
        "exchange": info.exchange_label or "none on this network",
        "exchange_router": info.exchange_router or "none on this network",
        "exchanges": ", ".join(info.exchanges) if info.exchanges else "none",
        "search": info.search_label or "default",
        "receipt_source": _receipt_source_text(info.receipt_source),
        "network_mode": _network_mode_text(info.network_mode),
        "own_ip_fallback": own_ip_fallback,
        "planner_mode": _planner_mode_text(info.planner_mode),
        "local_model": info.local_model or "none",
        "cloud_model": _cloud_model_text(info),
        "cloud_effort": info.cloud_effort or "provider default",
        "reader": "cloud model" if info.reader == "cloud" else "local model",
        "cloud_threshold": str(info.cloud_threshold) if info.cloud_threshold is not None else "unknown",
        "cloud_planner_ask": _yes_no(info.cloud_planner_ask),
        "allow_remote_extractor": _yes_no(info.allow_remote_extractor),
        "model_options": ", ".join(info.model_options) if info.model_options else "none",
        "ask_before_every_signing": _yes_no(info.ask_before_every_signing),
        "permit_expiry": _minutes(info.permit_expiry_seconds),
        "permit_expiry_mode": _expiry_mode(info.permit_expiry_mode),
        "caps": (
            ", ".join(f"{sym}: {req} / {rec}" for sym, (req, rec) in sorted(info.caps.items()))
            if info.caps
            else "none set"
        ),
        "auto_approve": (
            ", ".join(f"{sym}: {lim}" for sym, lim in sorted(info.auto_approve.items()))
            if info.auto_approve
            else "none (every signing step asks you)"
        ),
        "tokens": ", ".join(info.tokens) if info.tokens else "none",
        "token_addresses": (
            ", ".join(f"{sym}: {addr}" for sym, addr in sorted(info.token_addresses.items()))
            if info.token_addresses
            else "none"
        ),
        "spenders": ", ".join(info.spenders) if info.spenders else "none",
        "spender_addresses": (
            ", ".join(f"{name}: {addr}" for name, addr in sorted(info.spender_addresses.items()))
            if info.spender_addresses
            else "none"
        ),
        "enabled_tools": ", ".join(enabled_names) if enabled_names else "none",
    }


def expand_app_info_slots(text: str, slots: dict[str, str]) -> str:
    """Substitute {{slot}} placeholders in text using local session slot values."""
    if not text or not slots:
        return text
    return _SLOT_RE.sub(lambda m: slots.get(m.group(1), m.group(0)), text)


def build_static_app_info() -> str:
    """Render the zero-fingerprint static <doc_0> template for cloud-reader mode.

    Takes zero per-user arguments so the resulting document is byte-for-byte identical
    for every user and session (0 bits of user/config/wallet/contact fingerprint).
    """
    from ..tools import TOOLS

    static_tools: list[tuple[str, str, str]] = []
    static_names: list[str] = []
    for name in TOOLS.names():
        spec = TOOLS.get(name).spec
        static_tools.append((name, spec.exec_class, spec.description))
        static_names.append(name)

    out: list[str] = [
        "# About this app",
        ABOUT,
        STATIC_PLACEHOLDER_NOTE,
        "",
        "# Wallet and network",
        "Connected wallet address: {{account}}",
        "Wallet app: {{wallet_name}}",
        "Network: {{network}}",
        "Network chain id: {{chain_id}}",
        "Network type: {{network_type}}",
        "RPC node in use: {{rpc_in_use}}",
        "Chain data verified by Helios light client: {{rpc_verified}}",
        "Exchange used for swaps: {{exchange}}",
        "Active exchange router address: {{exchange_router}}",
        "Web search provider: {{search}}",
        "Transaction tracking (receipts): {{receipt_source}}",
        "Outbound network mode: {{network_mode}}",
        "When a site blocks Tor (own-IP fallback): {{own_ip_fallback}}",
        "Networks you can switch to (Anvil / Sepolia / Mainnet buttons under the wallet card): Anvil (31337), Sepolia (11155111), Mainnet (1)",
        "RPC nodes configured: {{rpc_options}}",
        "",
        "# AI models",
        "Planner mode: {{planner_mode}}",
        "Local planner model: {{local_model}}",
        "Cloud planner model: {{cloud_model}}",
        "Cloud model reasoning effort: {{cloud_effort}}",
        "Document and web page reader for this request: {{reader}}",
        "Complexity score threshold for the cloud planner: {{cloud_threshold}}",
        "Ask before sending a request to the cloud model: {{cloud_planner_ask}}",
        "Cloud model may read documents and web pages: {{allow_remote_extractor}}",
        "Models configured: {{model_options}}",
        "",
        "# Settings",
        "Ask before every signing action: {{ask_before_every_signing}}",
        "Permit and Permit2 allowance expiry: {{permit_expiry}}",
        "Permit2 expiry: {{permit_expiry_mode}}",
        "Token caps (per request / per recipient): {{caps}}",
        "Auto-approve limits (signing below this needs no extra approval): {{auto_approve}}",
        "",
    ]

    out += _tools_section_lines(static_tools, enabled_tools_line="Active enabled tools: {{enabled_tools}}")

    out += [
        "# Tokens",
        "Tokens supported on {{network}}: {{tokens}}",
        "Token contract addresses on {{network}} (ETH is native, no contract address): {{token_addresses}}",
        "",
        "# Built-in contract addresses",
        "Active swap router ({{exchange}}): {{exchange_router}}",
        "Named spender and router addresses on {{network}}: {{spender_addresses}}",
        "",
    ]

    out += _capabilities_lines(static_names, "{{network}}", "{{exchanges}}", "{{spenders}}")
    out += list(ADDRESS_BOOK_AND_HELP_LINES)
    out += ["", *HELP_TOPIC_LINES]
    return "\n".join(out) + "\n"


def build_app_info(info: AppInfoInputs) -> str:
    """Render the live app information document (for local-reader mode)."""
    net = chain_name(info.chain_id)
    out: list[str] = ["# About this app", ABOUT, ""]

    out += [
        "# Wallet and network",
        f"Connected wallet address: {info.account}",
        f"Wallet app: {info.wallet_name or 'browser wallet'}",
        f"Network: {net}",
        f"Network chain id: {info.chain_id}",
        f"Network type: {_network_type_text(info.chain_id)}",
        f"RPC node in use: {info.rpc_label or 'unknown'} ({info.rpc_kind or 'unknown'})",
        f"Chain data verified by Helios light client: {_yes_no(info.rpc_verified)}",
        f"Exchange used for swaps: {info.exchange_label or 'none on this network'}",
    ]
    if info.exchange_router:
        out.append(f"Active exchange router address: {info.exchange_router}")
    out += [
        f"Web search provider: {info.search_label or 'default'}",
        f"Transaction tracking (receipts): {_receipt_source_text(info.receipt_source)}",
        f"Outbound network mode: {_network_mode_text(info.network_mode)}",
    ]
    if info.network_mode == "tor" and info.own_ip_fallback:
        out.append(f"When a site blocks Tor (own-IP fallback): {info.own_ip_fallback}")
    out.append(
        "Networks you can switch to (Anvil / Sepolia / Mainnet buttons under the wallet card): Anvil (31337), Sepolia (11155111), Mainnet (1)"
    )
    if info.rpc_options:
        out.append("RPC nodes configured:")
        out += _lines(info.rpc_options)
    out.append("")

    out += [
        "# AI models",
        f"Planner mode: {_planner_mode_text(info.planner_mode)}",
        f"Local planner model: {info.local_model or 'none'}",
        f"Cloud planner model: {_cloud_model_text(info)}",
        f"Cloud model reasoning effort: {info.cloud_effort or 'provider default'}",
        f"Document and web page reader for this request: {'cloud model' if info.reader == 'cloud' else 'local model'}",
        f"Complexity score threshold for the cloud planner: {info.cloud_threshold if info.cloud_threshold is not None else 'unknown'}",
        f"Ask before sending a request to the cloud model: {_yes_no(info.cloud_planner_ask)}",
        f"Cloud model may read documents and web pages: {_yes_no(info.allow_remote_extractor)}",
    ]
    if info.model_options:
        out.append("Models configured:")
        out += _lines(info.model_options)
    out.append("")

    out += [
        "# Settings",
        f"Ask before every signing action: {_yes_no(info.ask_before_every_signing)}",
        f"Permit and Permit2 allowance expiry: {_minutes(info.permit_expiry_seconds)}",
        f"Permit2 expiry: {_expiry_mode(info.permit_expiry_mode)}",
    ]
    if info.caps:
        out.append("Token caps (per request / per recipient):")
        out += _lines(f"{sym}: {req} / {rec}" for sym, (req, rec) in sorted(info.caps.items()))
    else:
        out.append("Token caps: none set")
    if info.auto_approve:
        out.append("Auto-approve limits (signing below this needs no extra approval):")
        out += _lines(f"{sym}: {lim}" for sym, lim in sorted(info.auto_approve.items()))
    else:
        out.append("Auto-approve limits: none (every signing step asks you)")
    out.append("")

    names = [name for name, _kind, _desc in info.tools]
    out += _tools_section_lines(info.tools)

    out += ["# Tokens", f"Tokens supported on {net}: {', '.join(info.tokens) if info.tokens else 'none'}"]
    if info.token_addresses:
        out.append(f"Token contract addresses on {net} (ETH is native, no contract address):")
        out += _lines(f"{sym}: {addr}" for sym, addr in sorted(info.token_addresses.items()))
    out.append("")

    out.append("# Built-in contract addresses")
    if info.exchange_router:
        ex_name = info.exchange_label or "Active exchange"
        out.append(f"Active swap router ({ex_name}): {info.exchange_router}")
    if info.spender_addresses:
        out.append(f"Named spender and router addresses on {net}:")
        out += _lines(f"{name}: {addr}" for name, addr in sorted(info.spender_addresses.items()))
    else:
        out.append(f"Named spender and router addresses on {net}: none")
    out.append("")

    out += capabilities(info, net, names)
    out += list(ADDRESS_BOOK_AND_HELP_LINES)
    out += ["", *HELP_TOPIC_LINES]
    return "\n".join(out) + "\n"


def _capabilities_lines(
    tool_names: list[str],
    net: str,
    exchanges_text: str,
    spenders_text: str,
) -> list[str]:
    """What the app can and cannot do, so "do you support X?" has a written answer."""
    has = set(tool_names).__contains__
    can: list[str] = []
    if has("send"):
        can.append("Send ETH or an ERC-20 token to an address, an ENS name or a contact")
    if has("swap"):
        can.append(
            f"Swap one token for another (exchanges on {net}: {exchanges_text}); "
            "the page's choice is the default, and a request may name another exchange the settings offer for this network "
            "(Uniswap V2 or SushiSwap V2)"
        )
    if has("swap_and_send"):
        can.append("Swap and send the result to someone in one step")
    if has("get_bal"):
        can.append("Check your token balances")
    if has("get_exchange_Rate"):
        can.append("Get the exchange rate between two tokens")
    if has("approve") or has("permit"):
        can.append(
            "Approve or sign a permit so a spender can use an exact amount of your tokens (never unlimited); "
            f"named spenders on {net}: {spenders_text}, or any address "
            "(SushiSwap can be approved, revoked or checked as a spender)"
        )
    if has("revoke_allowance"):
        can.append("Revoke an approval")
    if has("allowance"):
        can.append("Check an allowance")
    if has("transferfrom"):
        can.append("Move tokens someone approved you to spend (transferFrom)")
    if has("approve_permit2") or has("sign_permit2_permit") or has("set_permit2_allowance"):
        can.append("Permit2: approve Permit2, give a Permit2 allowance, sign a Permit2 permit, check one and its expiry")
    if has("permit2_transferfrom"):
        can.append("Use a Permit2 allowance someone gave you (Permit2 transferFrom)")
    if has("check_registry"):
        can.append("Look up contacts in your address book")
    if has("doc_search"):
        can.append("Read values from an attached document (PDF, text or CSV) or pasted text")
    if has("websearch"):
        can.append("Search the web or read a web page and answer from it")
    if has("math"):
        can.append("Do calculations and conditions (for example: if my balance is above X, then send Y)")
    can.append("Show a plan without signing anything (preview)")
    can.append("Answer questions about this app and your session")
    cannot = [
        "Buy, mint or transfer NFTs",
        "Stake ETH or tokens",
        "Bridge tokens to another chain",
        "Lend, borrow or deposit on Aave or any lending protocol (Aave can only be approved as a spender)",
        "Swap through the Uniswap Universal Router (it can only be approved as a spender)",
        "Limit orders, recurring or scheduled payments",
        "Unlimited token approvals",
        "Networks other than Anvil, Sepolia and Ethereum mainnet",
        "Sign anything by itself: every signature is yours, in your wallet",
    ]
    return [
        "# What this app can and cannot do",
        "Supported:",
        *_lines(can),
        "Not supported:",
        *_lines(cannot),
        "",
    ]


def capabilities(info: AppInfoInputs, net: str, tool_names: list[str]) -> list[str]:
    """What the app can and cannot do, so "do you support X?" has a written answer."""
    return _capabilities_lines(
        tool_names,
        net,
        ", ".join(info.exchanges) or "none",
        ", ".join(info.spenders) or "none",
    )


def caps_view(policy: Any) -> dict[str, tuple[str, str]]:
    caps = getattr(policy, "caps", None) or {}
    out: dict[str, tuple[str, str]] = {}
    for sym, cap in caps.items():
        try:
            out[str(sym)] = (format_amount(cap.per_request), format_amount(cap.per_recipient))
        except Exception:  # noqa: BLE001 - informational only
            continue
    return out
