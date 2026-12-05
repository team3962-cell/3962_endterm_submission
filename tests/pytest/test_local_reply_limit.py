"""A model server on this computer gets a default reply limit, and a reply cut at that limit fails clearly.

Without a limit llama.cpp writes until its context is full; Gemma 4 stuck in a loop then blocked a
request ("hii gemma") for the whole 180 s timeout.
"""
from __future__ import annotations

import http.server
import json
import threading
from typing import Any

import pytest

from access_layer.core import ModuleError
from access_layer.front.llm import LOCAL_DEFAULT_MAX_TOKENS, make_llm

from test_fix67_local_fallback import VALID_DAG, _planning_done_detail, _run_session


class _Server:
    def __init__(self, finish_reason: str = "stop", content: str = "ok") -> None:
        self.bodies: list[dict[str, Any]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                outer.bodies.append(json.loads(self.rfile.read(length)))
                body = json.dumps(
                    {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish_reason}]}
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_a: Any) -> None:
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    srv = _Server()
    yield srv
    srv.close()


MSG = [{"role": "user", "content": "hi"}]


def test_local_server_gets_default_reply_limit(server):
    make_llm(server.url, "gemma", None, timeout=5)(MSG)
    assert server.bodies[-1]["max_tokens"] == LOCAL_DEFAULT_MAX_TOKENS == 4096


def test_reply_limit_from_settings_wins(server):
    make_llm(server.url, "gemma", None, timeout=5, sampling={"max_tokens": 1024})(MSG)
    assert server.bodies[-1]["max_tokens"] == 1024


def test_default_limit_is_not_reported_as_a_user_setting(server):
    call = make_llm(server.url, "gemma", None, timeout=5)
    assert "max_tokens" not in call.sampling  # type: ignore[attr-defined]


def test_reply_cut_at_limit_fails_with_output_limit():
    srv = _Server(finish_reason="length", content="Let me think. Let me think. Let me think.")
    try:
        with pytest.raises(ModuleError) as exc_info:
            make_llm(srv.url, "gemma", None, timeout=5)(MSG)
    finally:
        srv.close()
    err = exc_info.value
    assert (err.module, err.code) == ("front.llm", "output_limit")
    assert err.details == {"local": True, "max_tokens": LOCAL_DEFAULT_MAX_TOKENS}


def test_output_limit_has_a_plain_message():
    from access_layer.app.display_names import friendly_error_message

    msg = friendly_error_message("output_limit", "stopped at its reply limit", module="front.llm")
    assert "kept writing without finishing" in msg


def test_runaway_local_reply_offers_the_cloud_model():
    def _runaway(_m: list[dict[str, str]]) -> str:
        raise ModuleError(
            "front.llm", "output_limit", "stopped at its reply limit", {"local": True, "max_tokens": 4096}
        )

    _session, bridge, calls = _run_session(
        local_fn=_runaway,
        cloud_fn=lambda _m: VALID_DAG,
        on_question=lambda rid, txt, opts: "Approve",
    )

    assert calls == ["local", "cloud"]
    assert "kept writing without finishing" in bridge.questions[0][1]
    assert _planning_done_detail(bridge).get("model") == "cloud"
    assert bridge.statuses[-1][1] == "done"


def test_remote_provider_gets_no_default_limit(monkeypatch):
    # Capture the outgoing request instead of sending it: cloud providers keep their own defaults.
    import io

    import access_layer.front.llm as llm_mod

    sent: list[dict[str, Any]] = []

    class _Resp(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_a: Any) -> None:
            self.close()

    def _fake_open(req, timeout=None):  # noqa: ANN001
        sent.append(json.loads(req.data))
        return _Resp(json.dumps({"choices": [{"message": {"content": "ok"}, "finish_reason": "length"}]}).encode())

    monkeypatch.setattr(llm_mod._NO_REDIRECT_OPENER, "open", _fake_open)
    # A cut reply from a cloud provider is passed on as before (only the local server is treated as stuck).
    assert make_llm("https://cloud.example.test/v1", "m", "k", timeout=5)(MSG) == "ok"
    assert "max_tokens" not in sent[-1]
