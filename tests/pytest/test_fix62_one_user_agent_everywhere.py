"""FIX62: every request through net.transport carries the one generic User-Agent (never Python-urllib or the app name)."""
from __future__ import annotations

import urllib.request

import pytest

from access_layer.net import transport


class _Capture:
    def __init__(self):
        self.reqs = []

    def open(self, req, timeout=None):
        self.reqs.append(req)
        return object()


@pytest.fixture
def captured(monkeypatch):
    cap = _Capture()
    monkeypatch.setattr(transport, "_direct_opener", lambda handlers: cap)
    return cap


def _ua(req) -> str:
    return dict((k.lower(), v) for k, v in req.header_items())["user-agent"]


@pytest.mark.parametrize("url", ["https://rpc.example.org/", "http://127.0.0.1:8545/"])
def test_request_without_a_user_agent_gets_the_generic_one(captured, url):
    req = urllib.request.Request(url, data=b"{}", headers={"Content-Type": "application/json"})
    transport.urlopen(req, purpose="RPC")
    ua = _ua(captured.reqs[0])
    assert ua == transport.GENERIC_USER_AGENT
    assert "python" not in ua.lower() and "access" not in ua.lower()


def test_an_explicit_user_agent_is_kept(captured):
    req = urllib.request.Request("https://example.org/", headers={"User-Agent": transport.GENERIC_USER_AGENT})
    transport.urlopen(req, purpose="web page")
    assert _ua(captured.reqs[0]) == transport.GENERIC_USER_AGENT
    assert len([k for k, _ in captured.reqs[0].header_items() if k.lower() == "user-agent"]) == 1


def test_build_opener_requests_get_it_too(captured):
    transport.build_opener(purpose="cloud model").open(urllib.request.Request("https://api.example.org/v1/chat"))
    assert _ua(captured.reqs[0]) == transport.GENERIC_USER_AGENT


def test_all_user_agent_constants_are_the_same_string():
    from access_layer.app import model_catalog, oa_tickets
    from access_layer.webfetch import fetch

    assert fetch.DEFAULT_USER_AGENT == transport.GENERIC_USER_AGENT
    assert model_catalog._USER_AGENT == transport.GENERIC_USER_AGENT
    assert oa_tickets._USER_AGENT == transport.GENERIC_USER_AGENT


def test_searxng_helper_uses_the_same_user_agent():
    import importlib.util
    from pathlib import Path

    path = (Path(__file__).resolve().parents[2] / "source") / "examples" / "searxng" / "searxng_local.py"
    spec = importlib.util.spec_from_file_location("searxng_local", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.GENERIC_USER_AGENT == transport.GENERIC_USER_AGENT
    assert "socks5h" not in mod.settings_text(False) and "socks5h://127.0.0.1:9050" in mod.settings_text(True)


def test_helios_node_script_sets_the_same_user_agent():
    from pathlib import Path

    text = ((Path(__file__).resolve().parents[2] / "source") / "web" / "scripts" / "helios-rpc.mjs").read_text(encoding="utf-8")
    assert f'"{transport.GENERIC_USER_AGENT}"' in text
    assert 'headers.set("user-agent", GENERIC_USER_AGENT)' in text


def test_page_no_longer_polls_the_internet_check_while_online():
    from pathlib import Path

    text = ((Path(__file__).resolve().parents[2] / "source") / "web" / "src" / "components" / "NoInternetOverlay.tsx").read_text(
        encoding="utf-8"
    )
    # No outside server is ever asked: only the browser's own offline/online events (FL-087).
    assert "checkInternet" not in text and "setInterval" not in text
    assert 'addEventListener("offline"' in text and 'addEventListener("online"' in text


def test_internet_check_plumbing_is_gone():
    """FL-087: nothing in the app can ask an outside server whether the internet works."""
    from pathlib import Path

    root = (Path(__file__).resolve().parents[2] / "source")
    assert not hasattr(transport, "check_internet") and not hasattr(transport, "INTERNET_CHECK_URLS")
    for rel in ("src/access_layer/bridge/server.py", "web/src/bridge.ts", "web/src/App.tsx"):
        text = (root / rel).read_text(encoding="utf-8")
        for gone in ("internet_check", "internet_status", "checkInternet", "connectivitycheck.gstatic.com"):
            assert gone not in text, (rel, gone)


def test_searxng_never_inherits_proxy_variables(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path

    path = (Path(__file__).resolve().parents[2] / "source") / "examples" / "searxng" / "searxng_local.py"
    spec = importlib.util.spec_from_file_location("searxng_local_env", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    py = mod.venv_python(tmp_path)
    py.parent.mkdir(parents=True)
    py.write_text("")
    (tmp_path / "src" / "searx").mkdir(parents=True)
    for name in ("NO_PROXY", "no_proxy", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "*")
    monkeypatch.setattr(mod, "tor_listening", lambda _s: True)
    seen = {}
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **kw: seen.update(kw.get("env") or {}))
    mod.run(tmp_path)
    assert seen and not any(k.lower() in ("no_proxy", "https_proxy", "all_proxy", "http_proxy") for k in seen)
    assert "socks5h://127.0.0.1:9050" in Path(seen["SEARXNG_SETTINGS_PATH"]).read_text(encoding="utf-8")
