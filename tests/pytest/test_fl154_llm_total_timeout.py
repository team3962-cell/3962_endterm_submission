"""FL-154: a model reply that trickles in must still end at `timeout_seconds`.

`urlopen(timeout=...)` limits each socket wait only. In a browser test an OA chat planner call over Tor
sat on "Planning steps..." for 24 minutes. `make_llm` now reads the reply against one deadline.
"""
from __future__ import annotations

import http.server
import json
import threading
import time

import pytest

from access_layer.core import ModuleError
from access_layer.front.llm import make_llm

_BODY = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()


def _serve(trickle_bytes: int, gap: float):
    """Local server: 200 + headers, then `trickle_bytes` spaces `gap` seconds apart, then the JSON body."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - http.server API
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            try:
                for _ in range(trickle_bytes):
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(gap)
                self.wfile.write(_BODY)
                self.wfile.flush()
            except OSError:
                pass  # the client gave up
            self.close_connection = True

        def log_message(self, *args):  # keep test output quiet
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1"


def test_trickling_reply_times_out_at_the_total_timeout():
    srv, url = _serve(trickle_bytes=40, gap=0.25)  # 10 s of padding, each byte well inside the timeout
    try:
        call = make_llm(url, "m", None, timeout=1.5)
        t0 = time.monotonic()
        with pytest.raises(ModuleError) as err:
            call([{"role": "user", "content": "hi"}])
        took = time.monotonic() - t0
    finally:
        srv.shutdown()
    assert err.value.code == "timeout"
    assert err.value.details == {"local": True}
    assert took < 4.0, f"timeout fired after {took:.1f}s, expected about 1.5s"


def test_slow_reply_inside_the_timeout_still_answers():
    srv, url = _serve(trickle_bytes=4, gap=0.2)  # about 0.8 s in total
    try:
        call = make_llm(url, "m", None, timeout=5)
        assert call([{"role": "user", "content": "hi"}]) == "ok"
    finally:
        srv.shutdown()
