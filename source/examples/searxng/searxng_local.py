"""Install and run a local SearXNG for the app's free "SearXNG (local)" web search option.

No Docker, git or WSL needed: Python 3.13 tested (3.11+ minimum for SearXNG's own venv; uses the same Python as the app).

    python source/examples/searxng/searxng_local.py install    # once: download SearXNG and its packages
    python source/examples/searxng/searxng_local.py run        # each time: serve http://127.0.0.1:8888

`install` downloads one pinned SearXNG commit from GitHub as a zip, unpacks it into a folder of
its own (default below, or --dir), and installs its packages into a separate virtual environment
there, so they never mix with the app's own packages. `run` starts it with
examples/searxng/settings.yml: listening on 127.0.0.1 only, JSON output on, no Valkey server.

Privacy: SearXNG forwards the (already masked) search words to the public search engines it
queries (DuckDuckGo, Brave, Google's custom search, Wikipedia, ...), without cookies or an account.
By default it sends them through Tor (127.0.0.1:9050; --tor-socks for another port) and refuses to
start when Tor is not running. With --no-tor they go from this computer's own IP address.
`install` downloads from GitHub and PyPI through Tor too (pip still sends its usual
User-Agent, which names the OS, CPU, Python and OpenSSL versions, as every pip install does).
"""
from __future__ import annotations

import argparse
import http.client
import io
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import types
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

# SearXNG has no releases; this is master as of 15 Nov 2026 ("ddg engines: use firefox impersonation").
SEARXNG_COMMIT = "2d500cb6b8e98b5f57fb446786e91f8de03be89f"
ZIP_URL = f"https://codeload.github.com/searxng/searxng/zip/{SEARXNG_COMMIT}"
SETTINGS = Path(__file__).resolve().with_name("settings.yml")
URL = "http://127.0.0.1:8888"
DEFAULT_TOR_SOCKS = "127.0.0.1:9050"
# The same generic User-Agent the app sends (access_layer/net/transport.py GENERIC_USER_AGENT).
GENERIC_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"
SOCKS5_GREETING = bytes([5, 1, 0])  # version 5, one auth method, "no auth" (as the app's own Tor check)
# Characters a Windows file name cannot hold. SearXNG's Linux server templates (utils/templates)
# use them; SearXNG itself never reads those files.
_BAD_WIN_CHARS = set(':*?"<>|')


def default_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "access-layer" / "searxng"


def venv_python(target: Path) -> Path:
    return target / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _safe_member(src: Path, rel: str) -> Path:
    """Where a zip member goes inside src; refuses any path that could land outside it."""
    if "\\" in rel or rel.startswith("/") or ".." in rel.split("/"):
        raise SystemExit(f"refusing unsafe path in the zip: {rel}")
    dest = src / rel
    if not dest.resolve().is_relative_to(src.resolve()):
        raise SystemExit(f"refusing unsafe path in the zip: {rel}")
    return dest


def _download(url: str, tor_socks: str | None) -> bytes:
    """GET url with only a generic User-Agent; through Tor (socks5h: Tor resolves the name) unless tor_socks is None."""
    headers = {"User-Agent": GENERIC_USER_AGENT, "Accept": "*/*"}
    if tor_socks is None:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=180) as resp:
            return resp.read()
    import socks  # PySocks, one of the app's own requirements

    proxy_host, _, proxy_port = tor_socks.rpartition(":")
    for _ in range(5):  # follow a few redirects, each through Tor
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise SystemExit(f"refusing to download from {url}")
        raw = socks.create_connection(
            (parts.hostname, parts.port or 443), timeout=180, proxy_type=socks.SOCKS5,
            proxy_addr=proxy_host, proxy_port=int(proxy_port), proxy_rdns=True,
        )
        ctx = ssl.create_default_context()
        conn = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=180, context=ctx)
        conn.sock = ctx.wrap_socket(raw, server_hostname=parts.hostname)
        conn.request("GET", parts.path + (f"?{parts.query}" if parts.query else ""), headers=headers)
        resp = conn.getresponse()
        if resp.status in (301, 302, 303, 307, 308) and resp.getheader("Location"):
            url = urllib.parse.urljoin(url, resp.getheader("Location"))
            conn.close()
            continue
        if resp.status != 200:
            raise SystemExit(f"download failed: HTTP {resp.status} from {parts.hostname}")
        data = resp.read()
        conn.close()
        return data
    raise SystemExit("download failed: too many redirects")


class _TorConnectProxy:
    """A local HTTP CONNECT proxy on 127.0.0.1 that tunnels each connection through Tor (socks5h).

    pip's own SOCKS support fails with the urllib3 it bundles, so pip gets this as a plain HTTP proxy.
    Only CONNECT to port 443 is allowed: pip's TLS runs end to end to PyPI through the tunnel, and
    Tor (not this computer's DNS) resolves the host name.
    """

    def __init__(self, tor_socks: str) -> None:
        import threading

        self._proxy_host, _, port = tor_socks.rpartition(":")
        self._proxy_port = int(port)
        self._server = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._server.getsockname()[1]}"
        self._closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._closed = True
        self._server.close()

    def _accept(self) -> None:
        import threading

        while not self._closed:
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _handle(self, client: socket.socket) -> None:
        import socks  # PySocks, one of the app's own requirements
        import threading

        upstream = None
        try:
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 8192:
                chunk = client.recv(1024)
                if not chunk:
                    return
                head += chunk
            parts = head.split(b"\r\n", 1)[0].decode("latin-1").split()
            if len(parts) < 2 or parts[0] != "CONNECT":
                client.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
                return
            host, _, port = parts[1].rpartition(":")
            if port != "443" or not host:
                client.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            upstream = socks.create_connection(
                (host.strip("[]"), 443), timeout=120, proxy_type=socks.SOCKS5,
                proxy_addr=self._proxy_host, proxy_port=self._proxy_port, proxy_rdns=True,
            )
            client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")

            def pipe(src: socket.socket, dst: socket.socket) -> None:
                try:
                    while True:
                        data = src.recv(65536)
                        if not data:
                            break
                        dst.sendall(data)
                except OSError:
                    pass
                finally:
                    for s in (src, dst):
                        try:
                            s.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass

            t = threading.Thread(target=pipe, args=(upstream, client), daemon=True)
            t.start()
            pipe(client, upstream)
            t.join(timeout=5)
        except Exception:  # noqa: BLE001 - one failed tunnel; pip retries or reports it
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            except OSError:
                pass
        finally:
            for s in (client, upstream):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass


def install(target: Path, use_tor: bool = True, tor_socks: str = DEFAULT_TOR_SOCKS) -> None:
    if use_tor and not tor_listening(tor_socks):
        raise SystemExit(
            f"Tor is not running at {tor_socks}; the install downloads through Tor. Start Tor (or Tor Browser, "
            "then add --tor-socks 127.0.0.1:9150), or add --no-tor to download from your own IP address."
        )
    via = tor_socks if use_tor else None
    src = target / "src"
    marker = target / "COMMIT"
    if marker.exists() and marker.read_text().strip() == SEARXNG_COMMIT and src.is_dir():
        print(f"SearXNG {SEARXNG_COMMIT[:9]} is already unpacked in {src}")
    else:
        print(f"Downloading SearXNG {SEARXNG_COMMIT[:9]} {'through Tor' if via else 'from your own IP'} ...")
        data = _download(ZIP_URL, via)
        if src.exists():
            shutil.rmtree(src)
        src.mkdir(parents=True)
        skipped = 0
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                parts = info.filename.split("/", 1)  # drop the "searxng-<commit>/" top folder
                if len(parts) < 2 or not parts[1]:
                    continue
                rel = parts[1]
                if os.name == "nt" and any(c in _BAD_WIN_CHARS for c in rel):
                    skipped += 1
                    continue
                dest = _safe_member(src, rel)
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(info))
        marker.write_text(SEARXNG_COMMIT + "\n")
        print(f"Unpacked into {src}" + (f" (skipped {skipped} Linux-only server templates)" if skipped else ""))

    py = venv_python(target)
    if not py.exists():
        print("Creating SearXNG's own virtual environment ...")
        subprocess.run([sys.executable, "-m", "venv", str(target / ".venv")], check=True)
    pip = [str(py), "-m", "pip", "--disable-pip-version-check", "--no-input"]
    tunnel = _TorConnectProxy(via) if via else None
    if tunnel is not None:
        pip += ["--proxy", tunnel.url]
    print(f"Installing SearXNG's packages {'through Tor ' if via else ''}(a few minutes the first time) ...")
    try:
        subprocess.run([*pip, "install", "-q", "-r", str(src / "requirements.txt")], check=True)
    finally:
        if tunnel is not None:
            tunnel.close()
    print(f"Done. Start it with:  python {Path(__file__).as_posix()} run")


def settings_text(use_tor: bool, tor_socks: str = DEFAULT_TOR_SOCKS) -> str:
    """settings.yml for this start: Tor at tor_socks, or without the Tor block (--no-tor)."""
    text = SETTINGS.read_text(encoding="utf-8")
    if use_tor:
        return text.replace(f"socks5h://{DEFAULT_TOR_SOCKS}", f"socks5h://{tor_socks}")
    kept: list[str] = []
    skipping = False
    for line in text.splitlines():
        if line.startswith("# --- tor begin ---"):
            skipping = True
        elif line.startswith("# --- tor end ---"):
            skipping = False
        elif not skipping:
            kept.append(line)
    return "\n".join(kept) + "\n"


def tor_listening(tor_socks: str) -> bool:
    host, _, port = tor_socks.rpartition(":")
    try:
        with socket.create_connection((host, int(port)), timeout=2) as sock:
            sock.sendall(SOCKS5_GREETING)
            reply = sock.recv(2)
        return len(reply) == 2 and reply[0] == 5 and reply[1] != 0xFF
    except (OSError, ValueError):
        return False


def run(target: Path, use_tor: bool = True, tor_socks: str = DEFAULT_TOR_SOCKS) -> None:
    py = venv_python(target)
    src = target / "src"
    if not py.exists() or not (src / "searx").is_dir():
        raise SystemExit(f"SearXNG is not installed in {target}. Run this script with 'install' first.")
    if use_tor and not tor_listening(tor_socks):
        raise SystemExit(
            f"Tor is not running at {tor_socks}, and SearXNG sends every search through Tor. Start Tor "
            "(or Tor Browser, then add --tor-socks 127.0.0.1:9150), or add --no-tor to let SearXNG "
            "search from your own IP address."
        )
    settings_file = target / "settings.in_use.yml"
    settings_file.write_text(settings_text(use_tor, tor_socks), encoding="utf-8")
    env = dict(os.environ)
    # SearXNG's HTTP library still reads proxy variables: NO_PROXY naming a search engine would make
    # those searches skip Tor. settings.yml alone decides the route.
    for name in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy",
                 "HTTPS_PROXY", "https_proxy"):
        env.pop(name, None)
    env["SEARXNG_SETTINGS_PATH"] = str(settings_file)
    # Signs SearXNG's own cookies; a fresh one each start is fine for a one-person local server.
    env.setdefault("SEARXNG_SECRET", secrets.token_hex(32))
    route = f"through Tor ({tor_socks})" if use_tor else "from your own IP address (--no-tor)"
    print(f"SearXNG on {URL}, searching {route}. Ctrl+C to stop.")
    print("In the app, pick 'SearXNG (local)' under Web search.")
    try:
        subprocess.run([str(py), str(Path(__file__).resolve()), "_serve"], cwd=src, env=env, check=False)
    except KeyboardInterrupt:
        pass


def _serve() -> None:
    """Runs inside SearXNG's virtual environment (started by `run`)."""
    # searx/valkeydb.py imports the Unix-only `pwd` module, used only to word an error about a
    # Valkey server; settings.yml turns Valkey off. An empty stand-in lets SearXNG start on Windows.
    if os.name == "nt" and "pwd" not in sys.modules:
        sys.modules["pwd"] = types.ModuleType("pwd")
    sys.path.insert(0, os.getcwd())
    import runpy

    runpy.run_module("searx.webapp", run_name="__main__", alter_sys=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["install", "run", "_serve"])
    parser.add_argument("--dir", type=Path, default=default_dir(), help=f"where SearXNG lives (default {default_dir()})")
    parser.add_argument("--no-tor", action="store_true", help="install/run: download and search from your own IP address, not through Tor")
    parser.add_argument(
        "--tor-socks", default=DEFAULT_TOR_SOCKS, help="Tor's SOCKS address (Tor Browser: 127.0.0.1:9150)"
    )
    args = parser.parse_args()
    if args.command == "install":
        install(args.dir, use_tor=not args.no_tor, tor_socks=args.tor_socks)
    elif args.command == "run":
        run(args.dir, use_tor=not args.no_tor, tor_socks=args.tor_socks)
    else:
        _serve()


if __name__ == "__main__":
    main()
