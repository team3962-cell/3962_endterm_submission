"""Per-run outbound egress recorder for the "What left this computer" panel."""

from __future__ import annotations

import ipaddress
import json
from typing import Any
from urllib.parse import urlsplit

MAX_SENT_CHARS = 20_000
MAX_RECORDS = 50


def extract_host(url: str) -> str:
    """Return the hostname (no scheme, port, path, or query) for *url*."""
    text = url.strip()
    if not text:
        return ""
    parsed = urlsplit(text)
    if not parsed.netloc and "://" not in text:
        parsed = urlsplit(f"//{text}")
    return (parsed.hostname or "").strip()


def is_loopback_host(host: str) -> bool:
    """Return True when *host* names a loopback interface."""
    normalized = host.strip().lower().strip("[]")
    if not normalized:
        return False
    if normalized == "localhost" or normalized.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def is_loopback_url(url: str) -> bool:
    """Return True when *url* targets a loopback address."""
    return is_loopback_host(extract_host(url))


class EgressRecorder:
    """Records outbound non-loopback requests made during a single run."""

    def __init__(
        self,
        *,
        secrets: tuple[str, ...] = (),
        max_records: int = MAX_RECORDS,
        max_sent_chars: int = MAX_SENT_CHARS,
    ) -> None:
        self._secrets = tuple(s for s in secrets if s)
        self._max_records = max_records
        self._max_sent_chars = max_sent_chars
        self.records: list[dict[str, Any]] = []
        self.local_model_calls: int = 0
        self._rpc_record: dict[str, Any] | None = None
        self._rpc_count: int = 0
        self._rpc_methods: list[str] = []
        self._rpc_host: str = ""

    def _scrub(self, text: str) -> str:
        out = text
        for secret in self._secrets:
            if secret in out:
                out = out.replace(secret, "[REDACTED]")
        return out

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

    def record_model(
        self,
        *,
        url: str | None,
        is_local: bool | None = None,
        purpose: str,
        messages: list[dict[str, Any]],
    ) -> None:
        """Record a model invocation (local loopback count or remote cloud record)."""
        host = extract_host(url) if url else ""
        if host:
            if is_loopback_host(host):
                self.record_local_model_call()
                return
        elif is_local is True:
            self.record_local_model_call()
            return
        else:
            host = "cloud"

        payload = json.dumps(messages, ensure_ascii=False, indent=2)
        record: dict[str, Any] = {
            "kind": "cloud_model",
            "host": self._scrub(host),
            "purpose": purpose,
        }
        record.update(self._sent_fields(payload))
        self._append_record(record)

    def record_search(self, *, url: str, query: str) -> None:
        """Record a non-loopback web search provider query."""
        host = extract_host(url)
        if not host or is_loopback_host(host):
            return
        record: dict[str, Any] = {
            "kind": "search",
            "host": self._scrub(host),
            "purpose": "search",
        }
        record.update(self._sent_fields(query))
        self._append_record(record)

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
        }
        record.update(self._sent_fields(cleaned_url))
        self._append_record(record)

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
            }
            record.update(self._sent_fields(summary))
            if self._append_record(record):
                self._rpc_record = record
        else:
            self._rpc_record.pop("truncated", None)
            self._rpc_record.pop("original_length", None)
            self._rpc_record.update(self._sent_fields(summary))

    def has_activity(self) -> bool:
        """Return True if any outbound record or local model call was observed."""
        return bool(self.records or self.local_model_calls)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the egress summary payload for status messages."""
        return {
            "records": [dict(r) for r in self.records],
            "local_model_calls": self.local_model_calls,
        }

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
