"""A tiny SOCKS5 server on loopback for tests (FIX44). It never touches the real network.

It accepts SOCKS5 with username/password auth, records each CONNECT (username, host, port, and
whether the target came as a hostname, i.e. resolved remotely), then plays the destination itself:
it answers with the next canned HTTP response from `responses` (repeating the last one).
For https targets the TLS handshake fails after CONNECT; tests then only check what was asked for.
"""
from __future__ import annotations

import socket
import struct
import threading
from dataclasses import dataclass, field


@dataclass
class Connect:
    username: str
    host: str
    port: int
    hostname_sent: bool  # True: the client sent a name (remote DNS); False: it resolved the IP itself


@dataclass
class FakeSocks:
    responses: list[bytes] = field(default_factory=lambda: [http_response(200, b"ok")])
    connects: list[Connect] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(16)
        self.port = self._srv.getsockname()[1]
        self._stop = False
        self._served = 0
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"socks5h://127.0.0.1:{self.port}"

    def close(self) -> None:
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass

    def _loop(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _recv(self, conn: socket.socket, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("closed")
            buf += chunk
        return buf

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(5)
            ver, nmethods = self._recv(conn, 2)
            methods = self._recv(conn, nmethods)
            username = ""
            if 2 in methods:
                conn.sendall(b"\x05\x02")
                _v, ulen = self._recv(conn, 2)
                username = self._recv(conn, ulen).decode()
                (plen,) = self._recv(conn, 1)
                self._recv(conn, plen)
                conn.sendall(b"\x01\x00")
            else:
                conn.sendall(b"\x05\x00")
            _v, _cmd, _rsv, atyp = self._recv(conn, 4)
            if atyp == 3:
                (ln,) = self._recv(conn, 1)
                host = self._recv(conn, ln).decode()
                hostname_sent = True
            elif atyp == 1:
                host = socket.inet_ntoa(self._recv(conn, 4))
                hostname_sent = False
            else:
                host = socket.inet_ntop(socket.AF_INET6, self._recv(conn, 16))
                hostname_sent = False
            (port,) = struct.unpack("!H", self._recv(conn, 2))
            self.connects.append(Connect(username, host, port, hostname_sent))
            conn.sendall(b"\x05\x00\x00\x01" + socket.inet_aton("127.0.0.1") + struct.pack("!H", port))
            # Read the HTTP request head (TLS handshakes simply fail here).
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 65536:
                chunk = conn.recv(4096)
                if not chunk or (not data and chunk[:1] == b"\x16"):
                    break  # closed, or a TLS handshake (this fake does not speak TLS): hang up now
                data += chunk
            if data.startswith((b"GET", b"POST", b"HEAD", b"PUT")):
                idx = min(self._served, len(self.responses) - 1)
                self._served += 1
                conn.sendall(self.responses[idx])
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


def http_response(status: int, body: bytes, headers: dict[str, str] | None = None) -> bytes:
    reason = {200: "OK", 403: "Forbidden", 429: "Too Many Requests", 503: "Service Unavailable", 404: "Not Found", 401: "Unauthorized"}.get(status, "X")
    head = [f"HTTP/1.1 {status} {reason}", f"Content-Length: {len(body)}", "Connection: close"]
    head += [f"{k}: {v}" for k, v in (headers or {}).items()]
    return ("\r\n".join(head) + "\r\n\r\n").encode() + body
