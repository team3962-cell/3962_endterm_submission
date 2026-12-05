"""Tests for F2 (.md refusal, endpoint key templates, allow_http consensus RPC) and F5 (classifier startup check)."""

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from websockets.asyncio.client import connect

from access_layer.app.egress import EgressRecorder
from access_layer.app.helios import HeliosSettings
from access_layer.app.session import (
    AppSession,
    RpcOption,
    _parse_helios_settings as _load_helios_settings,
    _parse_rpc_options,
    load_settings,
)
from access_layer.bridge.server import BridgeAttachment, BridgePrompt, BridgeServer
from access_layer.core.errors import ModuleError
from access_layer.core import PolicyConfig

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ORIGIN = "http://127.0.0.1:5173"


class _FakeBridge:
    def __init__(self, prompts: list[BridgePrompt]) -> None:
        self.prompts = list(prompts)
        self.chain_id = 11155111
        self.account = ACCOUNT
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def page_url(self) -> str:
        return "http://127.0.0.1:5173"

    def wait_connected(self, timeout: float = 30.0) -> str:
        return self.account

    async def next_prompt(self, timeout: float = 30.0) -> BridgePrompt:
        if self.prompts:
            return self.prompts.pop(0)
        raise asyncio.TimeoutError()

    def send_status(self, prompt_id: str, phase: str, detail: dict[str, Any]) -> None:
        self.statuses.append((prompt_id, phase, detail))

    def cancel_reason(self, run_id: str) -> None:
        return None


class _FakeRpc:
    def __init__(self, chain_id: int = 11155111) -> None:
        self.chain_id = chain_id

    def call(self, method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(self.chain_id)
        if method == "eth_syncing":
            return False
        return "0x0"


def _policy_cfg() -> PolicyConfig:
    return PolicyConfig.model_validate({"caps": {"ETH": {"per_request": "10", "per_recipient": "10"}}})


@pytest_asyncio.fixture
async def bridge_server():
    srv = BridgeServer(
        allowed_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        host="127.0.0.1",
        port=0,
    )
    await srv.start()
    try:
        yield srv
    finally:
        await srv.stop()


async def _connect_page(srv: BridgeServer):
    ws = await connect(f"ws://127.0.0.1:{srv.port}/", origin=ORIGIN)
    await ws.send(
        json.dumps(
            {"v": 1, "type": "hello", "address": ACCOUNT, "chainId": 11155111, "wallet": "Fake"}
        )
    )
    await srv.wait_connected(2)
    return ws


# ============================================================================
# F2: Attachment tests (.md / .markdown refused with unsupported_attachment_type)
# ============================================================================


@pytest.mark.asyncio
async def test_bridge_refuses_markdown_mime_attachment(bridge_server):
    """Uploading an attachment with text/markdown MIME is refused with unsupported_attachment_type."""
    ws = await _connect_page(bridge_server)
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-md-mime",
                "text": "pay this invoice",
                "attachments": [
                    {
                        "kind": "doc",
                        "mime": "text/markdown",
                        "data_b64": "IyBJbnZvaWNlClBheSAxMCBVU0RD",
                    }
                ],
            }
        )
    )
    raw = await asyncio.wait_for(ws.recv(), 2)
    err = json.loads(raw)
    assert err["type"] == "status" and err["phase"] == "error"
    assert err["detail"]["code"] == "unsupported_attachment_type"
    await ws.close()


@pytest.mark.asyncio
async def test_bridge_refuses_markdown_extension_with_text_plain_mime(bridge_server):
    """Uploading notes.md or doc.markdown with text/plain MIME is refused with unsupported_attachment_type."""
    ws = await _connect_page(bridge_server)

    # 1. notes.md with text/plain
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-md-ext",
                "text": "pay this invoice",
                "attachments": [
                    {
                        "kind": "doc",
                        "name": "notes.md",
                        "mime": "text/plain",
                        "data_b64": "IyBJbnZvaWNlClBheSAxMCBVU0RD",
                    }
                ],
            }
        )
    )
    raw1 = await asyncio.wait_for(ws.recv(), 2)
    err1 = json.loads(raw1)
    assert err1["type"] == "status" and err1["phase"] == "error"
    assert err1["detail"]["code"] == "unsupported_attachment_type"

    # 2. invoice.markdown with text/plain
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-markdown-ext",
                "text": "pay this invoice",
                "attachments": [
                    {
                        "kind": "doc",
                        "name": "invoice.markdown",
                        "mime": "text/plain",
                        "data_b64": "IyBJbnZvaWNlClBheSAxMCBVU0RD",
                    }
                ],
            }
        )
    )
    raw2 = await asyncio.wait_for(ws.recv(), 2)
    err2 = json.loads(raw2)
    assert err2["type"] == "status" and err2["phase"] == "error"
    assert err2["detail"]["code"] == "unsupported_attachment_type"
    await ws.close()


@pytest.mark.asyncio
async def test_bridge_accepts_txt_csv_pdf_attachments(bridge_server):
    """Uploading .txt, .csv, and .pdf attachments continues to succeed."""
    ws = await _connect_page(bridge_server)

    # .txt attachment
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-txt-ok",
                "text": "pay invoice",
                "attachments": [
                    {
                        "kind": "doc",
                        "mime": "text/plain",
                        "data_b64": "UGF5IDEwIFVTREM=",
                    }
                ],
            }
        )
    )
    p_txt = await asyncio.wait_for(bridge_server.next_prompt(), 2)
    assert p_txt.id == "p-txt-ok"
    assert len(p_txt.attachments) == 1
    assert p_txt.attachments[0].mime == "text/plain"
    bridge_server.end_run("p-txt-ok")

    # .csv attachment
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-csv-ok",
                "text": "pay invoice",
                "attachments": [
                    {
                        "kind": "doc",
                        "mime": "text/csv",
                        "data_b64": "dG9rZW4sc3VwcGx5ClVTREMsMTAwMA==",
                    }
                ],
            }
        )
    )
    p_csv = await asyncio.wait_for(bridge_server.next_prompt(), 2)
    assert p_csv.id == "p-csv-ok"
    assert len(p_csv.attachments) == 1
    assert p_csv.attachments[0].mime == "text/csv"
    bridge_server.end_run("p-csv-ok")

    # .pdf attachment
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-pdf-ok",
                "text": "pay invoice",
                "attachments": [
                    {
                        "kind": "doc",
                        "mime": "application/pdf",
                        "data_b64": "JVBERi0xLjQKJcTl8uXrCjE=",
                    }
                ],
            }
        )
    )
    p_pdf = await asyncio.wait_for(bridge_server.next_prompt(), 2)
    assert p_pdf.id == "p-pdf-ok"
    assert len(p_pdf.attachments) == 1
    assert p_pdf.attachments[0].mime == "application/pdf"
    bridge_server.end_run("p-pdf-ok")

    await ws.close()


# ============================================================================
# F2: Endpoints (Ankr, dRPC, Helios consensus URL allow_http)
# ============================================================================


def test_ankr_and_drpc_urls_built_with_env_keys(monkeypatch: pytest.MonkeyPatch):
    """Ankr Sepolia appends key from ANKR_API_KEY, dRPC replaces {key} from DRPC_API_KEY."""
    monkeypatch.setenv("ANKR_API_KEY", "test-ankr-key-12345")
    monkeypatch.setenv("DRPC_API_KEY", "test-drpc-key-67890")

    raw_options = [
        {
            "id": "ankr-sepolia",
            "label": "Ankr (Sepolia)",
            "kind": "remote",
            "chain_id": 11155111,
            "url": "https://rpc.ankr.com/eth_sepolia",
            "api_key_env": "ANKR_API_KEY",
        },
        {
            "id": "drpc-sepolia",
            "label": "dRPC (Sepolia)",
            "kind": "remote",
            "chain_id": 11155111,
            "url": "https://lb.drpc.org/ogrpc?network=sepolia&dkey={key}",
            "api_key_env": "DRPC_API_KEY",
        },
    ]

    opts, _default = _parse_rpc_options(raw_options, None, False)
    by_id = {o.id: o for o in opts}

    assert by_id["ankr-sepolia"].effective_url() == "https://rpc.ankr.com/eth_sepolia/test-ankr-key-12345"
    assert by_id["drpc-sepolia"].effective_url() == "https://lb.drpc.org/ogrpc?network=sepolia&dkey=test-drpc-key-67890"


def test_api_keys_never_appear_in_hello_logs_or_egress(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """RPC keys are in all_secrets and never appear in hello, logs, or egress records."""
    ankr_secret = "secret-ankr-998877"
    drpc_secret = "secret-drpc-112233"
    monkeypatch.setenv("ANKR_API_KEY", ankr_secret)
    monkeypatch.setenv("DRPC_API_KEY", drpc_secret)

    ab_file = tmp_path / "address_book.json"
    ab_file.write_text(json.dumps({"Alice": ACCOUNT}), encoding="utf-8")
    pol_file = tmp_path / "policy.json"
    pol_file.write_text(
        json.dumps({"caps": {"ETH": {"per_request": "10", "per_recipient": "10"}}}),
        encoding="utf-8",
    )

    cfg = {
        "rpc_options": [
            {
                "id": "ankr-sepolia",
                "label": "Ankr (Sepolia)",
                "kind": "remote",
                "chain_id": 11155111,
                "url": "https://rpc.ankr.com/eth_sepolia",
                "api_key_env": "ANKR_API_KEY",
            },
            {
                "id": "drpc-sepolia",
                "label": "dRPC (Sepolia)",
                "kind": "remote",
                "chain_id": 11155111,
                "url": "https://lb.drpc.org/ogrpc?network=sepolia&dkey={key}",
                "api_key_env": "DRPC_API_KEY",
            },
        ],
        "rpc_default": "ankr-sepolia",
        "address_book": str(ab_file),
        "policy": str(pol_file),
        "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
    }
    cfg_file = tmp_path / "app_settings.json"
    cfg_file.write_text(json.dumps(cfg), encoding="utf-8")

    settings = load_settings(cfg_file)
    assert ankr_secret in settings.all_secrets
    assert drpc_secret in settings.all_secrets

    # Bridge hello sanitization does not leak keys or URLs
    from access_layer.bridge.server import _sanitize_rpc_options

    sanitized = _sanitize_rpc_options(
        [
            {
                "id": opt.id,
                "label": opt.label,
                "kind": opt.kind,
                "chain_id": opt.chain_id,
                "url": opt.effective_url(),
                "api_key": opt.api_key,
                "api_key_env": opt.api_key_env,
            }
            for opt in settings.rpc_options
        ]
    )
    raw_hello = json.dumps(sanitized)
    assert ankr_secret not in raw_hello
    assert drpc_secret not in raw_hello
    assert "https://" not in raw_hello

    # Egress records scrub secrets
    rec = EgressRecorder(secrets=settings.all_secrets)
    rec.record_rpc(url=settings.rpc_options[0].effective_url(), method="eth_call")
    egress_dict = rec.to_dict()
    raw_egress = json.dumps(egress_dict)
    assert ankr_secret not in raw_egress
    assert drpc_secret not in raw_egress
    assert "[REDACTED" in raw_egress or "[REDACTED]" in raw_egress or ankr_secret not in raw_egress


def test_helios_consensus_url_http_refused_without_allow_http():
    """Helios consensus URL with http:// is refused when allow_http is omitted or False."""
    raw_without = {
        "consensus_rpc": {
            "11155111": "http://unstable.sepolia.beacon-api.nimbus.team"
        }
    }
    with pytest.raises(ModuleError) as exc_without:
        _load_helios_settings(raw_without)
    assert exc_without.value.code == "bad_settings"
    assert "https://" in exc_without.value.message

    raw_false = {
        "allow_http": False,
        "consensus_rpc": {
            "11155111": "http://unstable.sepolia.beacon-api.nimbus.team"
        },
    }
    with pytest.raises(ModuleError) as exc_false:
        _load_helios_settings(raw_false)
    assert exc_false.value.code == "bad_settings"


def test_helios_consensus_url_http_accepted_with_allow_http():
    """Helios consensus URL with http:// is accepted when allow_http is True."""
    raw_with = {
        "allow_http": True,
        "consensus_rpc": {
            "11155111": "http://unstable.sepolia.beacon-api.nimbus.team"
        },
    }
    h = _load_helios_settings(raw_with)
    assert h.allow_http is True
    assert h.consensus_rpc[11155111] == "http://unstable.sepolia.beacon-api.nimbus.team"


def test_helios_consensus_url_http_marked_unencrypted_in_egress():
    """Helios consensus URL with http:// is marked as unencrypted in egress records."""
    rec = EgressRecorder()
    rec.record_consensus_rpc(url="http://unstable.sepolia.beacon-api.nimbus.team")
    records = rec.to_dict()["records"]
    consensus_records = [r for r in records if r["kind"] == "consensus_rpc"]
    assert len(consensus_records) == 1
    consensus_rec = consensus_records[0]
    assert consensus_rec["kind"] == "consensus_rpc"
    assert consensus_rec["host"] == "unstable.sepolia.beacon-api.nimbus.team"
    assert consensus_rec.get("unencrypted") is True or "unencrypted" in consensus_rec.get("label", "").lower()
    assert any(r["kind"] == "dns" and r["host"] == "unstable.sepolia.beacon-api.nimbus.team" for r in records)


def test_example_settings_endpoints_and_allow_http():
    """Verify example settings files use keyed Ankr/dRPC, Nimbus beacon with allow_http, and Pocket."""
    for rel_path in ("examples/app_settings.json", "examples/app_settings.cloud.json"):
        path = Path(__file__).resolve().parents[2] / "source" / rel_path
        data = json.loads(path.read_text(encoding="utf-8"))
        rpc_opts = {o["id"]: o for o in data["rpc_options"]}

        assert "11155111" in rpc_opts["pocket-sepolia"]["_note"]
        assert "verify before use" not in rpc_opts["pocket-sepolia"]["_note"].lower()
        assert rpc_opts["ankr-sepolia"]["api_key_env"] == "ANKR_API_KEY"
        assert rpc_opts["drpc-sepolia"]["api_key_env"] == "DRPC_API_KEY"
        assert "{key}" in rpc_opts["drpc-sepolia"]["url"]

        helios = data["helios"]
        assert helios.get("allow_http") is True
        assert helios["consensus_rpc"]["11155111"] == "http://unstable.sepolia.beacon-api.nimbus.team"


# ============================================================================
# Web contracts for F2
# ============================================================================


def test_web_composer_and_state_refuse_md_attachments():
    """Web composer and state error messages do not allow .md / .markdown."""
    web_src = (Path(__file__).resolve().parents[2] / "source") / "web" / "src"
    state_ts = (web_src / "state.ts").read_text(encoding="utf-8")
    composer_tsx = (web_src / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")

    assert ".txt, .csv, .pdf, .png, and .jpg/.jpeg" in state_ts  # FIX64 images; .md still refused
    assert ".md" not in state_ts or "unsupported attachment type" not in state_ts.lower()

    assert 'accept=".txt,.csv,.pdf,.png,.jpg,.jpeg"' in composer_tsx
    assert '[".md"' not in composer_tsx
    assert "Allowed types are .txt (text/plain), .csv (text/csv), .pdf (application/pdf), .png (image/png), and .jpg/.jpeg (image/jpeg)." in composer_tsx
