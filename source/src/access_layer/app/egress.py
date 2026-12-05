"""Per-run outbound egress recorder for the "What left this computer" panel."""

from __future__ import annotations

import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlsplit

from ..screening import secret_scanner

MAX_SENT_CHARS = 40_000
MAX_RECORDS = 50

_HEX64_RE = re.compile(r"^(?:0[xX])?([0-9a-fA-F]{64})$")
_URL_SAFE_HEX64_PREFIX_RE = re.compile(
    r"https?://[^\s\"'<>]*/(?:tx|block|address)/$",
    re.IGNORECASE,
)
_URL_SEGMENT_BOUNDARIES = frozenset("/?#\"'<> \t\r\n,);]}")


_FIXED_INSTRUCTIONS_NOTE = (
    "[The app's fixed instructions for this model ({n:,} characters). They are the same for every "
    "request and contain nothing about you, your wallet or this request.]"
)


def extract_host(url: str) -> str:
    """Return the hostname (no scheme, port, path, or query) for *url*."""
    text = url.strip()
    if not text:
        return ""
    try:
        parsed = urlsplit(text)
        if not parsed.netloc and "://" not in text:
            parsed = urlsplit(f"//{text}")
        return (parsed.hostname or "").strip()
    except ValueError:
        return ""


def is_loopback_host(host: str) -> bool:
    """Return True when *host* names a loopback interface."""
    normalized = host.strip().lower().strip("[]").rstrip(".")
    if not normalized:
        return False
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


class EgressRecorder:
    """Records outbound non-loopback requests made during a single run."""

    def __init__(
        self,
        *,
        secrets: tuple[str, ...] = (),
        max_records: int = MAX_RECORDS,
        max_sent_chars: int = MAX_SENT_CHARS,
        rpc_label: str | None = None,
        model_label: str | None = None,
        cloud_model_label: str | None = None,
        exchange_label: str | None = None,
        search_label: str | None = None,
    ) -> None:
        # A list argument is kept live so secrets registered after construction
        # (the OA chat ephemeral key) are scrubbed from later records.
        if isinstance(secrets, list):
            self._secrets = secrets
        else:
            self._secrets = [s for s in secrets if s]
        self._max_records = max_records
        self._max_sent_chars = max_sent_chars
        self.rpc_label = rpc_label
        self.rpc_verified: bool | None = None
        self.model_label = model_label
        self.cloud_model_label = cloud_model_label
        self.exchange_label = exchange_label
        self.search_label = search_label
        self.exchange_used = False  # set by the session when the plan quotes or swaps
        self.exchanges_used: list[str] = []
        self.cloud_model_used: bool = False
        self.records: list[dict[str, Any]] = []
        self.local_model_calls: int = 0
        self._rpc_record: dict[str, Any] | None = None
        self._rpc_count: int = 0
        self._rpc_methods: list[str] = []
        self._rpc_host: str = ""
        self._consensus_recorded: bool = False
        self._dns_hosts: set[str] = set()
        self.signing_steps: list[dict[str, str]] = []
        # host -> "tor" | "own_ip" | "not_sent": how the network layer actually handled requests to it (FIX44/FIX74).
        self.route_by_host: dict[str, str] = {}
        # Known 64-hex tx hashes observed during this run (lowercase, no 0x prefix).
        self._known_tx_hashes: set[str] = set()

    def note_tx_hash(self, tx_hash: str) -> None:
        """Remember a known transaction hash from this run so _scrub does not mislabel it as a private key."""
        m = _HEX64_RE.fullmatch((tx_hash or "").strip())
        if m:
            self._known_tx_hashes.add(m.group(1).lower())

    def record_exchange(self, label: str | None) -> None:
        """Record an exchange actually quoted or swapped on during this run."""
        cleaned = (label or "").strip()
        if not cleaned:
            return
        self.exchange_used = True
        if cleaned not in self.exchanges_used:
            self.exchanges_used.append(cleaned)
        self.exchange_label = ", ".join(self.exchanges_used)

    def note_route(self, host: str, route: str) -> None:
        """Called by net.transport for each request: remember the route used for this host.

        Precedence: "own_ip" > "tor" > "not_sent" (if any request actually went out, keep that route).
        """
        key = (host or "").strip().lower()
        if not key or route not in ("tor", "own_ip", "not_sent"):
            return
        current = self.route_by_host.get(key)
        if route == "not_sent":
            if current is None:
                self.route_by_host[key] = "not_sent"
            return
        if current != "own_ip":
            self.route_by_host[key] = route

    def _is_exempt_hex64(self, text: str, start: int, end: int) -> bool:
        m = _HEX64_RE.fullmatch(text[start:end])
        if not m:
            return False
        if m.group(1).lower() in self._known_tx_hashes:
            return True
        if _URL_SAFE_HEX64_PREFIX_RE.search(text[:start]):
            if end == len(text) or text[end] in _URL_SEGMENT_BOUNDARIES:
                return True
        return False

    def _scrub(self, text: str) -> str:
        out = text
        for secret in self._secrets:
            if secret in out:
                out = out.replace(secret, "[REDACTED]")
        if not out:
            return out
        cleaned = secret_scanner.ZERO_WIDTH_STRIP_RE.sub("", out)
        findings = secret_scanner.find_secrets(cleaned)
        if not findings:
            return cleaned
        kept = [
            f
            for f in findings
            if not (f.kind == "hex_private_key" and self._is_exempt_hex64(cleaned, f.start, f.end))
        ]
        if not kept:
            return cleaned
        parts: list[str] = []
        cursor = 0
        for f in kept:
            parts.append(cleaned[cursor : f.start])
            parts.append(f"[REDACTED:{f.kind}]")
            parts.extend(m.group() for m in secret_scanner.TAG_RE.finditer(cleaned, f.start, f.end))
            cursor = f.end
        parts.append(cleaned[cursor:])
        return re.sub(r"[ \t]{2,}", " ", "".join(parts))

    def _sent_fields(self, raw_sent: str) -> dict[str, Any]:
        cleaned = self._scrub(raw_sent)
        if len(cleaned) > self._max_sent_chars:
            return {
                "sent": cleaned[: self._max_sent_chars],
                "truncated": True,
                "original_length": len(cleaned),
            }
        return {"sent": cleaned}

    def _append_record(self, record: dict[str, Any]) -> bool:
        if len(self.records) >= self._max_records:
            return False
        self.records.append(record)
        return True

    def record_local_model_call(self) -> None:
        """Increment the counter for model calls handled on a loopback endpoint."""
        self.local_model_calls += 1

    def record_dns(self, host: str) -> None:
        """Record one DNS lookup row per distinct non-loopback host contacted in the run."""
        hostname = extract_host(host)
        if not hostname or is_loopback_host(hostname):
            return
        try:
            ipaddress.ip_address(hostname.strip("[]"))
            return
        except ValueError:
            pass
        key = hostname.lower()
        if key in self._dns_hosts:
            return
        self._dns_hosts.add(key)
        record: dict[str, Any] = {
            "kind": "dns",
            "host": self._scrub(hostname),
            "label": "DNS lookup (your DNS server)",
            "purpose": "DNS lookup",
            "source": "access_layer",
            "disclosed": "The site name, from your IP address (your DNS server, usually your router or internet provider)",
        }
        record.update(self._sent_fields(hostname))
        self._append_record(record)

    def record_oa_station(
        self,
        *,
        url: str,
        purpose: str = "redeeming an OA chat payment ticket for a short-lived key",
    ) -> None:
        """Record a non-loopback call to the OA chat ticket station."""
        host = extract_host(url)
        if not host or is_loopback_host(host):
            return
        record: dict[str, Any] = {
            "kind": "oa_station",
            "host": self._scrub(host),
            "label": "Open Anonymity OA station",
            "purpose": purpose,
            "source": "access_layer",
            "disclosed": "User IP address and a one-time payment ticket (not linked to your payment)",
        }
        record.update(self._sent_fields("one-time blinded payment ticket redemption (ticket token redacted)"))
        self._append_record(record)
        self.record_dns(host)

    def record_model(
        self,
        *,
        url: str | None,
        is_local: bool | None = None,
        purpose: str,
        messages: list[dict[str, Any]],
        label: str | None = None,
        unlinkable: bool = False,
        provider: str | None = None,
    ) -> None:
        """Record a model invocation (local loopback count or remote cloud record)."""
        host = extract_host(url) if url else ""
        has_real_host = bool(host)
        if host:
            if is_loopback_host(host):
                self.record_local_model_call()
                return
        elif is_local is True:
            self.record_local_model_call()
            return
        else:
            host = "cloud"

        self.cloud_model_used = True
        # The system message is the app's fixed instructions (a prompt file, the same for every
        # request, nothing about the user): shown as a one-line note, not 30-40 kB of prompt text.
        shown = [
            {**m, "content": _FIXED_INSTRUCTIONS_NOTE.format(n=len(str(m.get("content", ""))))}
            if isinstance(m, dict) and m.get("role") == "system"
            else m
            for m in messages
        ]
        payload = json.dumps(shown, ensure_ascii=False, indent=2)
        resolved_label = label or self.cloud_model_label
        record: dict[str, Any] = {
            "kind": "cloud_model",
            "host": self._scrub(host),
            "purpose": purpose,
            "source": "access_layer",
            "disclosed": (
                "User IP address and masked prompt text (short-lived OA chat key: not tied to your payment or your other requests)"
                if unlinkable
                else "User IP address and masked prompt text"
            ),
        }
        if unlinkable:
            record["unlinkable"] = True
        if provider:
            record["provider"] = provider
        if resolved_label:
            record["label"] = resolved_label
        record.update(self._sent_fields(payload))
        self._append_record(record)
        if has_real_host:
            self.record_dns(host)

    def record_search(self, *, url: str, query: str, label: str | None = None) -> None:
        """Record a web search provider query (also a local metasearch server: it sends the query on)."""
        host = extract_host(url)
        if not host:
            return
        if is_loopback_host(host):
            # A local SearXNG still forwards the query to public search engines (FL-085).
            record_local: dict[str, Any] = {
                "kind": "search",
                "host": f"{self._scrub(host)} (local search server) -> public search engines",
                "purpose": "search",
                "source": "access_layer",
                "disclosed": (
                    "Search query, sent on by your local search server to the search engines it uses "
                    "(through Tor if SearXNG was started by source/examples/searxng without --no-tor; the app cannot check this)"
                ),
            }
            resolved = label or self.search_label
            if resolved:
                record_local["label"] = resolved
            record_local.update(self._sent_fields(query))
            self._append_record(record_local)
            return
        record: dict[str, Any] = {
            "kind": "search",
            "host": self._scrub(host),
            "purpose": "search",
            "source": "access_layer",
            "disclosed": "User IP address and search query",
        }
        resolved_label = label or self.search_label
        if resolved_label:
            record["label"] = resolved_label
        record.update(self._sent_fields(query))
        self._append_record(record)
        self.record_dns(host)

    def record_web_page(self, *, url: str) -> None:
        """Record a non-loopback web page HTTP fetch."""
        host = extract_host(url)
        if not host or is_loopback_host(host):
            return
        cleaned_url = self._scrub(url.strip())
        record: dict[str, Any] = {
            "kind": "web_page",
            "host": cleaned_url,
            "purpose": "reading a web page",
            "source": "access_layer",
            "disclosed": "User IP address and requested URL",
        }
        record.update(self._sent_fields(cleaned_url))
        self._append_record(record)
        self.record_dns(host)

    def record_redirect(self, *, from_host: str, to_host: str, url: str = "", purpose: str = "") -> None:
        """Record a cross-host redirect followed by net.transport (D-5)."""
        target = extract_host(to_host) or to_host.strip()
        if not target or is_loopback_host(target):
            return
        origin = extract_host(from_host) or from_host.strip()
        sent_text = url.strip() if url and url.strip() else target
        record: dict[str, Any] = {
            "kind": "redirect",
            "host": self._scrub(target),
            "purpose": f"followed redirect from {self._scrub(origin)}" if origin else "followed a redirect",
            "source": "access_layer",
            "disclosed": "User IP address and the redirected URL",
        }
        record.update(self._sent_fields(sent_text))
        self._append_record(record)
        self.record_dns(target)

    def record_rpc(self, *, url: str | None, method: str) -> None:
        """Record a non-loopback JSON-RPC call into one per-run summary entry."""
        if not url:
            return
        host = extract_host(url)
        if not host or is_loopback_host(host):
            return

        self._rpc_count += 1
        if method and method not in self._rpc_methods:
            self._rpc_methods.append(method)
        if not self._rpc_host:
            self._rpc_host = self._scrub(host)

        noun = "call" if self._rpc_count == 1 else "calls"
        methods_text = ", ".join(self._rpc_methods)
        summary = f"{self._rpc_count} {noun}: {methods_text}" if methods_text else f"{self._rpc_count} {noun}"

        if self._rpc_record is None:
            record: dict[str, Any] = {
                "kind": "rpc",
                "host": self._rpc_host,
                "purpose": "chain",
                "source": "access_layer",
                "disclosed": "User IP address, account address, and RPC read calls",
            }
            record.update(self._sent_fields(summary))
            if self._append_record(record):
                self._rpc_record = record
            self.record_dns(host)
        else:
            self._rpc_record.pop("truncated", None)
            self._rpc_record.pop("original_length", None)
            self._rpc_record.update(self._sent_fields(summary))

    def record_consensus_rpc(self, *, url: str | None) -> None:
        """Record the Helios consensus (beacon) RPC host once per run."""
        if not url or self._consensus_recorded:
            return
        host = extract_host(url)
        if not host or is_loopback_host(host):
            return
        self._consensus_recorded = True
        is_unencrypted = url.strip().lower().startswith("http://")
        record: dict[str, Any] = {
            "kind": "consensus_rpc",
            "host": self._scrub(host),
            "label": "Helios consensus RPC (unencrypted)" if is_unencrypted else "Helios consensus RPC",
            "purpose": "beacon verification (Helios)",
            "source": "access_layer",
            "disclosed": "User IP address and beacon header queries",
        }
        if is_unencrypted:
            record["unencrypted"] = True
        record.update(self._sent_fields("beacon headers and state proofs"))
        self._append_record(record)
        self.record_dns(host)

    def record_wallet_rpc(
        self,
        *,
        host: str = "your wallet's RPC provider (e.g. MetaMask / Infura)",
        purpose: str = "wallet chain lookups and transaction submission",
        sent: str = "account address and read/submission RPC queries sent directly by browser wallet",
    ) -> None:
        """Record unpreventable wallet-originated RPC activity (outside access-layer control)."""
        record: dict[str, Any] = {
            "kind": "wallet_rpc",
            "host": host,
            "purpose": purpose,
            "source": "wallet",
            "disclosed": (
                "Your IP address, account address, and the transaction you are asked to sign "
                "(your wallet's own node; for MetaMask, Infura by default). This app cannot route or hide this traffic."
            ),
        }
        record.update(self._sent_fields(sent))
        self._append_record(record)

    def record_wallet_broadcast(self, *, tx_hash: str | None = None) -> None:
        """Record public on-chain transaction broadcast by wallet (outside access-layer control)."""
        if tx_hash:
            self.note_tx_hash(tx_hash)
        record: dict[str, Any] = {
            "kind": "wallet_broadcast",
            "host": "Ethereum peer-to-peer network / public mempool",
            "purpose": "broadcast signed transaction publicly",
            "source": "wallet",
            "disclosed": "Public on-chain transaction: sender, recipient/contract, value, calldata",
        }
        # Shortened: the full hash is in the activity log, and a bare 64-hex string trips the
        # run record's secret scanner, which then shows it as a "private key".
        short = f"{tx_hash[:6]}...{tx_hash[-4:]}" if tx_hash and len(tx_hash) > 12 else tx_hash
        hash_msg = f" (tx hash: {short})" if short else ""
        record.update(self._sent_fields(f"signed transaction broadcast to Ethereum network{hash_msg}"))
        self._append_record(record)

    def record_signing_step(self, *, step_id: str, tool: str, auto_approved: bool) -> None:
        """Record how a signing step was authorised for the run record and What left panel."""
        self.signing_steps.append(
            {
                "id": step_id,
                "tool": tool,
                "approval": "sent without a click (under limit)" if auto_approved else "approved by you",
            }
        )

    def has_activity(self) -> bool:
        """Return True if any outbound record or local model call was observed."""
        return bool(self.records or self.local_model_calls)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the egress summary payload for status messages."""
        records: list[dict[str, Any]] = []
        for r in self.records:
            if r.get("kind") == "dns":
                host = extract_host(str(r.get("host", ""))) or str(r.get("host", ""))
                if self.route_by_host.get(host.lower()) in ("tor", "not_sent"):
                    continue  # SOCKS5h resolves DNS inside Tor; unsent requests never resolved DNS
            records.append(self._with_route(dict(r)))
        out: dict[str, Any] = {
            "records": records,
            "local_model_calls": self.local_model_calls,
        }
        if self.rpc_label:
            out["rpc_label"] = self.rpc_label
        if self.rpc_verified is not None:
            out["rpc_verified"] = self.rpc_verified
        # Show only what this run actually used (not every option that was selected).
        if self.model_label and self.local_model_calls > 0:
            out["model_label"] = self.model_label
        if self.cloud_model_used and self.cloud_model_label:
            out["cloud_model_label"] = self.cloud_model_label
        if self.exchange_label and self.exchange_used:
            out["exchange_label"] = self.exchange_label
        if self.search_label and any(r.get("kind") == "search" for r in self.records):
            out["search_label"] = self.search_label
        if self.signing_steps:
            out["signing_steps"] = [dict(s) for s in self.signing_steps]
        return out

    def _with_route(self, record: dict[str, Any]) -> dict[str, Any]:
        """Add "route" ("tor" / "own_ip") to a record the app sent, and say whose IP was seen."""
        if record.get("kind") in ("wallet_rpc", "wallet_broadcast"):
            # Sent by the wallet (MetaMask), not by this app: Tor mode cannot cover it, so say so.
            from access_layer.net.transport import tor_active

            if record.get("kind") == "wallet_rpc" and tor_active():
                record["disclosed"] = (
                    f"{record.get('disclosed', '')} Not routed through Tor: your wallet uses its own connection."
                ).strip()
                record["not_routed_through_tor"] = True
            return record
        host = extract_host(str(record.get("host", ""))) or str(record.get("host", ""))
        route = self.route_by_host.get(host.lower())
        if route is None:
            return record
        record["route"] = route
        disclosed = record.get("disclosed")
        if route == "tor" and isinstance(disclosed, str):
            record["disclosed"] = disclosed.replace("User IP address", "A Tor exit IP address (not yours)")
        elif route == "not_sent":
            record["disclosed"] = "Not sent (Tor unavailable or the site refused Tor)"
        return record

    def log_summary(self) -> dict[str, Any]:
        """Return a safe log representation containing only counts and hostnames."""
        hosts: list[str] = []
        for rec in self.records:
            raw_host = str(rec.get("host", ""))
            hostname = extract_host(raw_host) or raw_host
            if hostname and hostname not in hosts:
                hosts.append(hostname)
        return {
            "record_count": len(self.records),
            "local_model_calls": self.local_model_calls,
            "hosts": hosts,
        }
