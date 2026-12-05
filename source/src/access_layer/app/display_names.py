"""Shared human-readable display names, formatting helpers, and plain-English error messages.

Purpose:
    Provide one authoritative Python-side lookup for turning raw Ethereum addresses, token
    contracts, spender keys, chain IDs, allowances, timestamps, transaction hashes, and error
    codes into friendly, plain-English labels for the page.

Inputs / Outputs:
    - DisplayNames.build(...) -> DisplayNames
    - DisplayNames.lookup_name(addr, ens_hint=None) -> str | None
    - DisplayNames.format_address(addr, with_address=False, ens_hint=None) -> str
    - DisplayNames.to_wire_map() -> dict[str, str]
    - friendly_error_message(code, raw_message="", *, module="") -> str

Failure codes:
    - None (pure best-effort formatting; unknown values fall back safely).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Mapping, Optional, Sequence

from ..core.tokens import TokenList, default_token_list, format_amount
from ..tools.base import DEFAULT_SPENDERS_BY_CHAIN, PERMIT2, default_spenders_for_chain

_ADDR_RE = re.compile(r"0x[0-9a-fA-F]{40}")
_HASH_RE = re.compile(r"0x[0-9a-fA-F]{64}")

# Friendly labels for built-in spender keys in tools/base.py.
SPENDER_KEY_LABELS: dict[str, str] = {
    "uniswap": "Uniswap V2",
    "uniswap_v2_router": "Uniswap V2",
    "sushiswap": "SushiSwap V2",
    "aave": "Aave V3",
    "permit2": "Permit2",
    "uniswap_universal_router": "Uniswap Universal Router",
}

_CHAIN_DISPLAY_NAMES: dict[int, str] = {
    1: "Ethereum mainnet",
    11155111: "Sepolia test network",
    31337: "local test chain (Anvil)",
    17000: "Holesky test network",
}

_EXPLORER_TX_BASE: dict[int, str] = {
    1: "https://etherscan.io/tx/",
    11155111: "https://sepolia.etherscan.io/tx/",
    17000: "https://holesky.etherscan.io/tx/",
}

# Human-readable service names for known outbound hostnames (used in own-IP prompts and status lines).
# Tool names that may be shown in an 'unsupported' message (never model-written text).
_KNOWN_TOOL_NAMES = frozenset({
    "send", "swap", "swap_and_send", "approve", "permit", "approve_permit2", "sign_permit2_permit",
    "set_permit2_allowance", "transferfrom", "permit2_transferfrom", "revoke_allowance",
    "reset_allowance", "get_bal", "allowance", "get_exchange_rate", "get_permit2_allowance",
    "get_permit2_expiry_time", "list_approvals", "math", "websearch", "doc_search",
    "check_registry", "product_info", "ask_user",
})

HOST_DISPLAY_NAMES: dict[str, str] = {
    "eth-sepolia-testnet.api.pocket.network": "Pocket Network",
    "ethereum-sepolia-rpc.publicnode.com": "PublicNode",
    "ethereum-rpc.publicnode.com": "PublicNode",
    "rpc.ankr.com": "Ankr",
    "lb.drpc.org": "dRPC",
    "generativelanguage.googleapis.com": "Google Gemini",
    "api.openai.com": "OpenAI",
    "api.x.ai": "Grok (xAI)",
    "api.anthropic.com": "Anthropic Claude",
    "openrouter.ai": "OpenRouter (OA chat)",
    "org.openanonymity.ai": "Open Anonymity (OA chat)",
    "api.tavily.com": "Tavily",
    "html.duckduckgo.com": "DuckDuckGo",
}


def format_host_name(host: str, *, label: Optional[str] = None) -> str:
    """Return a plain-English service name for a hostname, falling back to label or host."""
    cleaned = (host or "").strip().lower()
    if cleaned in HOST_DISPLAY_NAMES:
        return HOST_DISPLAY_NAMES[cleaned]
    if isinstance(label, str) and label.strip():
        return label.strip()
    return (host or "").strip()

# Thresholds for treating an allowance as "unlimited" (max uint256 or Permit2 max uint160).
_UNLIMITED_INT_THRESHOLD = 2**159
_UNLIMITED_DEC_THRESHOLD = Decimal("1e27")


def short_address(addr: str) -> str:
    """Shorten a 0x address to 0x1234…abcd."""
    s = addr.strip()
    if s.startswith("0x") and len(s) >= 12:
        return f"{s[:6]}…{s[-4:]}"
    return s


def short_hash(tx_hash: str) -> str:
    """Shorten a 0x transaction hash to 0x1234…abcd."""
    return short_address(tx_hash)


def explorer_tx_url(tx_hash: str, chain_id: Optional[int] = None) -> Optional[str]:
    """Return an Etherscan transaction URL for known public networks, else None."""
    if not isinstance(tx_hash, str) or not _HASH_RE.fullmatch(tx_hash.strip()):
        return None
    if chain_id is None:
        return None
    base = _EXPLORER_TX_BASE.get(chain_id)
    return f"{base}{tx_hash.strip()}" if base else None


def format_chain_name(chain_id: Optional[int]) -> str:
    """Return a plain-English network name for a chain ID."""
    if isinstance(chain_id, int) and not isinstance(chain_id, bool):
        return _CHAIN_DISPLAY_NAMES.get(chain_id, f"network {chain_id}")
    return "unknown network"


def format_spender_key(key: str) -> str:
    """Turn an internal spender key like 'uniswap_v2_router' into 'Uniswap V2'."""
    cleaned = key.strip()
    hit = SPENDER_KEY_LABELS.get(cleaned.lower())
    if hit is not None:
        return hit
    return cleaned


def is_unlimited_allowance(val: Any) -> bool:
    """Return True when a raw or human-unit allowance represents a max/unlimited approval."""
    if isinstance(val, bool) or val is None:
        return False
    if isinstance(val, int):
        return val >= _UNLIMITED_INT_THRESHOLD
    if isinstance(val, Decimal):
        return val.is_finite() and val >= _UNLIMITED_DEC_THRESHOLD
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("unlimited", "max", "infinite", "infinity"):
            return True
        try:
            d = Decimal(s)
            return d.is_finite() and d >= _UNLIMITED_DEC_THRESHOLD
        except (InvalidOperation, ValueError):
            return False
    return False


def format_allowance_amount(val: Any, *, unlimited: bool = False) -> str:
    """Format an allowance amount cleanly, turning max-uint values into 'unlimited'."""
    if unlimited or is_unlimited_allowance(val):
        return "unlimited"
    if isinstance(val, Decimal):
        return format_amount(val)
    if isinstance(val, int) and not isinstance(val, bool):
        return format_amount(val)
    if isinstance(val, str):
        try:
            return format_amount(val)
        except Exception:  # noqa: BLE001
            return val.strip()
    return str(val)


def format_timestamp(ts: int | float) -> str:
    """Format Unix seconds as a readable local date such as '3 Dec, 14:05'."""
    try:
        dt = datetime.fromtimestamp(float(ts))
    except (OSError, OverflowError, ValueError):
        return str(ts)
    return f"{dt.day} {dt.strftime('%b, %H:%M')}"


@dataclass(frozen=True)
class DisplayNames:
    """Authoritative exact-match lookup from 0x addresses to human-readable names.

    Lookup order (case-insensitive exact match only):
      1. Address book contact name for the wallet's network.
      2. The user's own wallet ("your wallet").
      3. Known contracts from settings (exchanges, Permit2, Aave V3, Universal Router, tokens).
      4. ENS name from the user's request or an ENS resolve in this run.
      5. Otherwise None (callers fall back to short form 0x1234…abcd).
    """

    contacts: dict[str, str] = field(default_factory=dict)
    wallet_address: Optional[str] = None
    contracts: dict[str, str] = field(default_factory=dict)
    tokens_by_addr: dict[str, str] = field(default_factory=dict)
    ens_by_addr: dict[str, str] = field(default_factory=dict)
    chain_id: Optional[int] = None

    @classmethod
    def build(
        cls,
        *,
        address_book: Optional[Mapping[str, str]] = None,
        wallet_address: Optional[str] = None,
        chain_id: Optional[int] = None,
        exchange_options: Sequence[Any] = (),
        spenders: Optional[Mapping[str, str]] = None,
        tokens: Optional[TokenList] = None,
        ens_by_address: Optional[Mapping[str, str]] = None,
    ) -> DisplayNames:
        contacts: dict[str, str] = {}
        if address_book:
            for name, addr in address_book.items():
                if isinstance(name, str) and isinstance(addr, str):
                    cleaned = addr.strip()
                    if _ADDR_RE.fullmatch(cleaned) and name.strip():
                        contacts[cleaned.lower()] = name.strip()

        own_lower: Optional[str] = None
        if isinstance(wallet_address, str) and _ADDR_RE.fullmatch(wallet_address.strip()):
            own_lower = wallet_address.strip().lower()

        contracts: dict[str, str] = {}
        # 1. Exchange options from settings (matching chain_id when known)
        for opt in exchange_options or ():
            router = getattr(opt, "router", None)
            label = getattr(opt, "label", None)
            opt_chain = getattr(opt, "chain_id", None)
            if not isinstance(router, str) or not isinstance(label, str):
                continue
            if chain_id is not None and opt_chain is not None and opt_chain != chain_id:
                if not (opt_chain == 1 and chain_id == 31337):
                    continue
            cleaned = router.strip()
            if _ADDR_RE.fullmatch(cleaned) and label.strip():
                contracts.setdefault(cleaned.lower(), label.strip())

        # 2. Built-in spenders (for active chain, or all default chains if chain_id is unknown)
        if chain_id is not None:
            spender_tables = [default_spenders_for_chain(chain_id)]
        else:
            spender_tables = list(DEFAULT_SPENDERS_BY_CHAIN.values())
        for table in spender_tables:
            for key, addr in table.items():
                if isinstance(addr, str) and _ADDR_RE.fullmatch(addr.strip()):
                    contracts.setdefault(addr.strip().lower(), format_spender_key(key))
        # Permit2 is canonical at the same address across EVM chains.
        contracts.setdefault(PERMIT2.lower(), "Permit2")

        # 3. Extra spenders if supplied
        if spenders:
            for key, addr in spenders.items():
                if isinstance(key, str) and isinstance(addr, str) and _ADDR_RE.fullmatch(addr.strip()):
                    contracts.setdefault(addr.strip().lower(), format_spender_key(key))

        # 4. Token contracts -> symbol
        tokens_by_addr: dict[str, str] = {}
        tok_list = tokens if tokens is not None else default_token_list()
        for tok in tok_list.all():
            if tok.address and _ADDR_RE.fullmatch(tok.address.strip()):
                if chain_id is None or tok.chain_id == chain_id:
                    tokens_by_addr.setdefault(tok.address.strip().lower(), tok.symbol)

        # 5. ENS names from this run
        ens_map: dict[str, str] = {}
        if ens_by_address:
            for addr, ens in ens_by_address.items():
                if isinstance(addr, str) and isinstance(ens, str):
                    cleaned = addr.strip()
                    if _ADDR_RE.fullmatch(cleaned) and ens.strip():
                        ens_map[cleaned.lower()] = ens.strip()

        return cls(
            contacts=contacts,
            wallet_address=own_lower,
            contracts=contracts,
            tokens_by_addr=tokens_by_addr,
            ens_by_addr=ens_map,
            chain_id=chain_id,
        )

    def with_ens(self, ens_by_address: Optional[Mapping[str, str]]) -> DisplayNames:
        """Return a copy merged with additional exact-match ENS address mappings."""
        if not ens_by_address:
            return self
        merged = dict(self.ens_by_addr)
        changed = False
        for addr, ens in ens_by_address.items():
            if isinstance(addr, str) and isinstance(ens, str):
                cleaned = addr.strip()
                if _ADDR_RE.fullmatch(cleaned) and ens.strip():
                    key = cleaned.lower()
                    if key not in merged:
                        merged[key] = ens.strip()
                        changed = True
        if not changed:
            return self
        return DisplayNames(
            contacts=self.contacts,
            wallet_address=self.wallet_address,
            contracts=self.contracts,
            tokens_by_addr=self.tokens_by_addr,
            ens_by_addr=merged,
            chain_id=self.chain_id,
        )

    def lookup_name(self, addr: str, *, ens_hint: Optional[str] = None) -> Optional[str]:
        """Exact case-insensitive lookup of an address to a human name, or None."""
        if not isinstance(addr, str):
            return None
        cleaned = addr.strip()
        if not _ADDR_RE.fullmatch(cleaned):
            return None
        key = cleaned.lower()
        if key in self.contacts:
            return self.contacts[key]
        if self.wallet_address is not None and key == self.wallet_address:
            return "your wallet"
        if key in self.contracts:
            return self.contracts[key]
        if key in self.tokens_by_addr:
            return self.tokens_by_addr[key]
        if key in self.ens_by_addr:
            return self.ens_by_addr[key]
        if isinstance(ens_hint, str) and ens_hint.strip():
            return ens_hint.strip()
        return None

    def format_address(
        self,
        addr: str,
        *,
        with_address: bool = False,
        ens_hint: Optional[str] = None,
    ) -> str:
        """Format an address using the shared lookup.

        When `with_address=True` (required for signing and approval displays), a known name
        is always shown next to the short address: e.g. 'Alice (0x7099…79C8)'.
        """
        if not isinstance(addr, str):
            return str(addr)
        cleaned = addr.strip()
        name = self.lookup_name(cleaned, ens_hint=ens_hint)
        if name is not None:
            if with_address and _ADDR_RE.fullmatch(cleaned):
                return f"{name} ({short_address(cleaned)})"
            return name
        if _ADDR_RE.fullmatch(cleaned):
            return short_address(cleaned)
        return cleaned

    def format_token(self, token_or_addr: str) -> str:
        """Return the token symbol when given a token contract address, else the cleaned symbol."""
        if not isinstance(token_or_addr, str):
            return str(token_or_addr)
        cleaned = token_or_addr.strip()
        if _ADDR_RE.fullmatch(cleaned):
            sym = self.tokens_by_addr.get(cleaned.lower())
            if sym:
                return sym
            return short_address(cleaned)
        return cleaned

    def to_wire_map(self) -> dict[str, str]:
        """Export exact-match {lowercase_address: display_name} for the browser page."""
        out: dict[str, str] = {}
        # Lowest priority first so higher priority overwrites
        out.update(self.ens_by_addr)
        out.update(self.tokens_by_addr)
        out.update(self.contracts)
        if self.wallet_address:
            out[self.wallet_address] = "your wallet"
        out.update(self.contacts)
        return out


# ---------------------------------------------------------------------------
# Plain-English error messages for every error code that can reach the page
# ---------------------------------------------------------------------------

ERROR_MESSAGES: dict[str, str] = {
    # User actions / cancellations
    "denied": "I didn't send it because you said no.",
    "rejected": "I didn't send it because you said no.",
    "plan_declined": "I didn't run anything because you declined the plan.",
    "stopped": "You stopped the run. Nothing more was sent after that; a transaction you had already approved in your wallet still goes through (see the activity log).",
    "cancelled": "The run was cancelled. Nothing more was sent after that; a transaction you had already approved in your wallet still goes through (see the activity log).",
    "run_cancelled": "The run was cancelled. Nothing more was sent after that; a transaction you had already approved in your wallet still goes through (see the activity log).",
    "no_submit_configured": "I couldn't send this because no wallet connection is set up to sign transactions.",
    "wallet_changed": "I stopped because your wallet account or network changed while this was running. Try again once it's settled.",
    "search_name_declined": "I didn't search or send anything because the search would have included your contact's name.",
    "cloud_declined": "I didn't send this to the cloud model. Try a simpler request or rephrase it; to keep complex requests local, raise the cloud threshold in Settings.",
    "approval_timeout": "You didn't approve or decline in time, so nothing was sent. Try again when you're ready.",
    "clarification_cancelled": "Cancelled. Nothing was done.",
    "clarification_timeout": "You didn't answer the question in time, so I stopped. Send your request again when you're ready.",
    "timeout": "That took too long and timed out before finishing. Try again in a moment.",

    # Wallet / balance / gas / on-chain execution
    "not_connected": "Your wallet isn't connected right now. Connect your wallet and try again.",
    "wallet_no_answer": "Your wallet didn't answer in time. Check your wallet window and try again.",
    "insufficient_balance": "I stopped because your wallet doesn't have enough balance to cover this.",
    "insufficient_for_gas": "I stopped because there isn't enough ETH to cover this and the network fee.",
    "insufficient_allowance": "This contract doesn't have enough permission to spend that token yet. Approve it first and try again.",
    "tx_reverted": "The network rejected the transaction, so nothing was transferred. Check your balance and try again.",
    "tx_failed": "Your wallet couldn't send the transaction. Check your wallet window and try again.",
    "tx_pending": "The transaction was sent and is still waiting to be confirmed. Check your wallet before trying again.",
    "tx_not_found": "I couldn't find that transaction on this network. Check that your wallet is on the same network as the app.",
    "tx_stuck_nonce_gap": "Your wallet sent this with a transaction number ahead of the network, so it's stuck waiting. Clear your wallet's activity history and try again.",
    "no_liquidity": "There isn't enough liquidity on this exchange for that swap right now. Try a smaller amount or a different pair.",
    "no_contract_code": "That token or exchange contract isn't deployed on this network. Switch to a supported network and try again.",
    "unsupported_pair": "That token pair isn't supported for swapping on this exchange. Try a different pair.",
    "permit_unsupported": "This token doesn't support gasless permits. Try a standard approval instead.",
    "permit2_allowance_expired": "That Permit2 allowance has expired. Set a new allowance and try again.",
    "native_not_approvable": "ETH doesn't need an approval because it's the network's native currency.",
    "allowance_failed": "I couldn't check the token allowance right now. Check your network connection and try again.",
    "token_not_on_chain": "That token isn't available on the selected network. Switch networks or choose another token.",
    "unknown_token": "I don't recognise that token on this network. Check the token symbol and try again.",
    "spender_not_on_chain": "That protocol isn't available on the selected network. Switch networks and try again.",
    "unknown_spender": "I don't recognise that protocol or spender. Choose a known protocol and try again.",
    "raw_spender_rejected": "For your safety, approvals can only go to a named protocol, not a raw wallet address.",
    "exchange_not_on_chain": "The selected exchange isn't available on this network. Choose another exchange in Settings or switch networks.",

    # Policy & safety checks
    "over_request_cap": "I stopped because this amount is higher than your per-request spending limit. Adjust your limits in Settings if you want to allow it.",
    "over_request_cap_total": "I stopped because the total across this request is higher than your spending limit. Adjust your limits in Settings if you want to allow it.",
    "over_recipient_cap": "I stopped because this amount is higher than your per-recipient spending limit. Adjust your limits in Settings if you want to allow it.",
    "no_cap_set": "I stopped because no spending limit is set for that token yet. Set a limit in Settings first.",
    "unlimited_rejected": "For your safety, unlimited approvals aren't allowed. Give an exact amount instead.",
    "action_not_requested": "I stopped because the plan tried to do something you didn't ask for. Try rephrasing your request.",
    "token_not_requested": "I stopped because the plan used a token you didn't mention. Try stating the token clearly.",
    "contact_not_paid": "I stopped because the plan tried to pay a different address than the contact you named.",
    "protocol_not_used": "I stopped because the plan tried to give spending rights to an address from a document or web page instead of the protocol you named.",
    "duplicate_action": "I stopped because the plan tried to repeat the same action more than once. Try rephrasing your request.",
    "planner_only_amount": "I stopped because the amount didn't come from your message or document. State the exact amount you want and try again.",
    "text_output_used": "For your safety, text read from a document or web page can't be fed straight into another step. Type the value yourself if you want to use it.",
    "tool_disabled": "That feature is turned off right now.",
    "injection_blocked": "I stopped because the request, document, or web page looked like it was trying to override your instructions.",
    "secret_in_request": "Please remove the private key or seed phrase before sending. Never type or paste a secret into the app.",

    # Address book / ENS / input validation
    "unknown_contact": "That contact isn't in your address book. Add them in Settings or paste their address.",
    "duplicate_contact": "Your address book has two contacts with the same name. Fix the duplicate in Settings and try again.",
    "ens_not_found": "That ENS name doesn't point to an Ethereum address. Check the spelling and try again.",
    "bad_ens": "That ENS name isn't valid. Check the spelling and try again.",
    "bad_address": "That doesn't look like a valid Ethereum address. Check it and try again.",
    "malformed_address": "An address in your request looks incomplete or joined to nearby text. Put spaces around it and try again.",
    "bad_amount": "That amount isn't a valid number. Enter a positive number and try again.",
    "too_many_decimals": "That amount has more decimal places than this token supports. Round it slightly and try again.",
    "division_by_zero": "I couldn't calculate that because it tried to divide by zero. Check the numbers and try again.",
    "empty_request": "Type what you'd like to do before sending.",
    "request_too_long": "Your request is too long. Shorten it a little and try again.",
    "bad_prompt": "Your request or attachment couldn't be accepted. Check its length and format, then try again.",
    "bad_paste_block": "A pasted block in your request is malformed or there are too many pasted blocks. Clear it and try again.",
    "bad_clarification": "Your answer needs to be between 1 and 500 characters of plain text. Try answering again.",
    "still_unclear": "I'm still not sure what you'd like to do after five questions. Start a fresh request with the missing detail.",
    "document_needs_explanation": "Tell me what this document is and what you'd like me to do with it.",

    # Attachments & PDFs
    "empty_attachment": "That file is empty, so I couldn't attach it.",
    "too_many_attachments": "You can attach up to 2 files per request. Remove an extra file and try again.",
    "unsupported_attachment_type": "That file type isn't supported. You can attach .txt, .csv, .pdf, .png or .jpg files (Markdown files are refused).",
    "bad_attachment_encoding": "I couldn't read that text file because it isn't plain UTF-8 text. Save it as UTF-8 and try again.",
    "unknown_attachment": "The plan referred to a file that wasn't attached. Attach the file and try again.",
    "pdf_too_many_pages": "That PDF has more than 30 pages. Attach a shorter document or type the details yourself.",
    "pdf_rejected": "I couldn't accept that PDF because it's password-protected, damaged, or too large. Try another file or type the details yourself.",
    "pdf_unreadable": "I couldn't read that PDF. Try exporting it again or typing the details yourself.",
    "pdf_no_visible_text": "I couldn't find any readable text in that PDF, even with OCR. Try a clearer scan or a photo (PNG or JPEG), or type the details yourself.",

    # Web search & document extraction
    "not_in_page": "I searched the web, but the results didn't answer your question. Nothing was sent—try rewording it or picking another search engine in Settings.",
    "not_in_source": "I read the document, but it didn't contain what you asked for. Nothing was sent.",
    "rendered_mismatch": "The document's text didn't match what its page actually shows, so I stopped and nothing was sent. Check the document or type the value yourself.",
    "rendered_unavailable": "I couldn't check what that PDF page actually shows with OCR, so I stopped and nothing was sent. Try another file or type the value yourself.",
    "image_address_unverified": "That address was read from an image, where OCR can misread characters, and it didn't have a valid checksum or match a contact. Nothing was sent—type or paste the address yourself.",
    "image_needs_ocr": "I couldn't read that image because OCR isn't available right now, so nothing was sent. Install the OCR package or type the details yourself.",
    "image_has_transparency": "That image has transparency, so what it shows depends on the background. Nothing was sent—save it with a solid background or type the details yourself.",
    "image_unreadable": "I couldn't read that image file, so nothing was sent. Try another PNG or JPEG, or type the details yourself.",
    "image_no_text": "I couldn't find any readable text in that image, so nothing was sent. Check the image or type the details yourself.",
    "no_evidence": "I couldn't find enough clear evidence in the document or web page to answer that safely.",
    "search_blocked": "The search engine asked for a bot check instead of returning results. Try again later or switch search engines in Settings.",
    "search_unavailable": "I couldn't reach the selected search engine right now. Pick another one in Settings and try again.",

    # Models, planning, OA chat, network, RPC, Helios, settings
    "plan_failed": "I couldn't work out a safe plan for that request. Try rephrasing it in simpler steps.",
    "planner_error": "I couldn't plan that request as written. Try rephrasing it clearly.",
    "too_many_turns": "I couldn't finish planning that request. Try breaking it into a simpler request.",
    "request_failed": "I couldn't reach the AI model right now. Check that it's running or switch models in Settings.",
    "redirect_refused": "The model endpoint tried to redirect the connection, which I blocked for security. Check your model URL in Settings.",
    "cloud_unconfigured": "This request needs a cloud model, but none is set up yet. Add one in Settings and try again.",
    "blocklisted": "Your request would pay, or give permission to, an address on your blocklist (typed, a contact's, or one read from a document or web page), so it was stopped. Nothing was sent. To pay it, remove the address from Settings -> Blocklist.",
    "permit2_expiry_needed": "Choose when this Permit2 permission ends before the request runs (Settings -> Signing: Permit2 expiry is set every time).",
    "cloud_reader_unavailable": "Cloud reading was selected, but no cloud model is set up yet. Add one in Settings or switch to local reading.",
    "missing_api_key": "An API key is missing for your selected model, search, or network provider. Add it in Settings and try again.",
    "oa_exhausted": "Your OA chat tickets are used up. Open Settings to paste a new ticket code, add a cloud API key, or switch to the local model.",
    "oa_key_rejected": "OpenRouter refused the OA chat key, so no more tickets were spent. Try again in a moment or switch models in Settings.",
    "oa_tickets_missing": "No OA chat tickets are set up yet. Open Settings to paste a ticket code, add a cloud API key, or switch to the local model.",
    "oa_tickets_unreadable": "I couldn't read your OA chat ticket file. Paste a fresh ticket code in Settings and try again.",
    "oa_failed": "The OA chat service couldn't answer right now. Try again in a moment or switch models in Settings.",
    "models_unavailable": "I couldn't load the list of models from that provider right now. Check your connection and try again.",
    "bad_provider": "That AI provider isn't recognised. Choose a supported provider in Settings.",
    "rpc_chain_mismatch": "Your wallet is on a different network than the selected node. Switch networks in your wallet or choose the matching node.",
    "rpc_unreachable": "The selected blockchain node didn't answer. Choose another node from the list or check that it's running.",
    "helios_not_installed": "Helios isn't installed on this computer. Install it or untick Verify with Helios to continue.",
    "helios_not_synced": "Helios didn't finish syncing in time. Try again in a moment or untick Verify with Helios.",
    "helios_failed": "Helios stopped unexpectedly before the request could start. Try again or untick Verify with Helios.",
    "helios_rpc_no_proofs": "That node doesn't support Helios verification. Pick a node that does, or untick Verify with Helios.",
    "helios_out_of_sync": "Helios fell behind the chain for a moment, so it couldn't vouch for the data. Try again shortly, or untick Verify with Helios.",
    "helios_unsupported_rpc": "Helios can't verify this node. Pick a supported node or untick Verify with Helios.",
    "helios_no_tor": "Helios can't run over Tor and wasn't allowed to use your own IP. Untick Verify with Helios or switch Network to your own IP in Settings.",
    "tor_unavailable": "Tor isn't running, so nothing left your computer. Start Tor, or switch Network to your own IP in Settings.",
    "tor_blocked": "That site doesn't work over Tor, so I didn't send the request from your own IP.",
    "tor_impossible": "That service doesn't work over Tor; you'll be asked when a prompt needs it.",
    "bad_settings": "Some settings are invalid. Check your Settings page and try again.",
    "bad_setup": "Those setting changes couldn't be saved. Check the values you entered and try again.",
    "bad_protections_off": "That protection setting isn't valid.",
    "key_in_settings_file": "An API key or secret was found directly in the settings file. Move it to your environment file instead.",
    "internal_error": "Something unexpected went wrong while running your request. Try again, and check the details below if it keeps happening.",
}

# Codes where the backend's own message already carries helpful specific details
# (e.g. which contact name, ENS name, token, or cap was hit) and should be shown directly.
_PASSTHROUGH_SPECIFIC_CODES = frozenset({
    "unknown_contact",
    "ens_not_found",
    "bad_ens",
    "over_request_cap",
    "over_request_cap_total",
    "over_recipient_cap",
    "contact_not_paid",
    "protocol_not_used",
    "no_liquidity",
    "helios_rpc_no_proofs",
    "helios_out_of_sync",
    "helios_not_installed",
    "helios_not_synced",
    "helios_failed",
    "helios_no_tor",
    "tor_blocked",
    "tor_impossible",
})


def friendly_error_message(code: str, raw_message: str = "", *, module: str = "") -> str:
    """Return a plain-English, conversational error sentence for any error code."""
    cleaned_code = (code or "").strip()
    cleaned_raw = (raw_message or "").strip()

    if cleaned_code in _PASSTHROUGH_SPECIFIC_CODES and cleaned_raw:
        # Ensure it ends cleanly with punctuation.
        if cleaned_raw[-1] not in ".!?":
            return f"{cleaned_raw}."
        return cleaned_raw

    if module == "front.llm" and cleaned_code == "timeout":
        return "The AI model took too long to answer. Try again, raise its timeout, or switch to a cloud model in Settings."
    if module == "front.llm" and cleaned_code == "request_failed":
        if "local model server isn't running at " in cleaned_raw.lower():
            return cleaned_raw
        return "The local AI model isn't running right now. Start it, or switch to a cloud model in Settings."
    if module == "front.llm" and cleaned_code == "http_error" and "rejected the api key" in cleaned_raw.lower():
        return "Your cloud AI provider rejected the API key. Check or replace your key in Settings -> AI Model Engine and try again."
    if module == "front.llm" and cleaned_code == "output_limit":
        return (
            "The model on this computer kept writing without finishing, so it was stopped at its reply limit. "
            "Try the request again in different words, or use a cloud model."
        )
    if module == "front.llm" and cleaned_code == "http_error" and "local model server returned http 400" in cleaned_raw.lower():
        return (
            "The model on this computer refused the request (HTTP 400). This usually means the request is "
            "longer than its context size: restart llama-server with -c 32768."
        )

    # FL-048 / FL-019: unsupported_action (direct or wrapped in planner_error)
    if cleaned_code == "unsupported_action" or (
        cleaned_code == "planner_error" and cleaned_raw.startswith("unsupported_action")
    ):
        # The detail is model text: never show it. Name a tool only if it is on the allow-list.
        action_detail = ""
        known = [
            t for t in re.findall(r"[a-z_0-9]+", cleaned_raw.lower()) if t in _KNOWN_TOOL_NAMES
        ]
        if known:
            action_detail = known[0]
        supported = (
            "It only supports send, swap, swap and send, approve, permit, Permit2, "
            "transferFrom, revoke allowance, and balance/allowance/rate checks."
        )
        if action_detail:
            return f"This app doesn't support that request (it asked for the tool \"{action_detail}\"). {supported}"
        return "This app doesn't support that request. " + supported
    if cleaned_code == "planner_error":
        if cleaned_raw.startswith("needs_explicit_steps"):
            return "The planner requires explicit steps rather than letting a document decide how many actions to take."
        if cleaned_raw.startswith("forbidden_flow"):
            return "This request uses an untrusted value in a way that is not allowed for your safety."

    # FL-093: non-English documents are refused by design, not accused of prompt injection
    if cleaned_code == "injection_blocked" and (
        "(non_english)" in cleaned_raw
        or "(language_detection_failed)" in cleaned_raw
        or cleaned_raw in ("non_english", "language_detection_failed")
    ):
        return "This document isn't in English. Only English documents can be read, to keep hidden instructions out."

    mapped = ERROR_MESSAGES.get(cleaned_code)
    if mapped is not None:
        return mapped

    if cleaned_raw and not re.search(r"\b[a-z]+_[a-z_]+\b", cleaned_raw):
        return cleaned_raw if cleaned_raw[-1] in ".!?" else f"{cleaned_raw}."

    return "Something went wrong while running your request. Try again, or open Details for more information."
