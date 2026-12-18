"""Loopback-only HTTP server for the admin page (standard library only).

Security model, in short:

* It binds to 127.0.0.1 only and is meant to be reached through an SSH tunnel.
* It runs on demand for a limited time (and stops when idle), never as a standing service.
* A random one-time token printed in the terminal starts a single browser session;
  the session lives in an ``HttpOnly``, ``SameSite=Strict`` cookie.
* Every change needs a per-session CSRF header, a JSON content type, and a matching
  ``Origin`` when the browser sends one. The ``Host`` header must be a loopback name,
  which defeats DNS-rebinding attacks.
* Responses carry a strict Content-Security-Policy and ``no-store``.
* Request lines are never logged because they can contain the login token.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import sys
import threading
import time
from collections.abc import Callable
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from dashboard.admin.backgrounds import MAX_UPLOAD_BYTES, BackgroundError
from dashboard.admin.feedtest import run_feed_test
from dashboard.admin.store import ConfigStore, RevisionConflict, StoreError

logger = logging.getLogger(__name__)

LOOPBACK_BIND = "127.0.0.1"
ALLOWED_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1"})
COOKIE_NAME = "dashboard_admin"
MAX_BODY_BYTES = 256 * 1024
WEB_DIRECTORY = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/admin.js": ("admin.js", "text/javascript; charset=utf-8"),
    "/admin.css": ("admin.css", "text/css; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
FeedTester = Callable[..., dict[str, object]]


class AdminServer(ThreadingHTTPServer):
    """HTTP server holding the one-time token, the session, and the shutdown clock."""

    daemon_threads = True
    # On Windows SO_REUSEADDR lets another process share the port, so leave it off there.
    allow_reuse_address = os.name != "nt"

    def __init__(
        self,
        port: int,
        store: ConfigStore,
        *,
        token: str | None = None,
        feed_tester: FeedTester = run_feed_test,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__((LOOPBACK_BIND, port), AdminHandler)
        self.store = store
        self.feed_tester = feed_tester
        self.clock = clock
        self.token = token or secrets.token_urlsafe(32)
        self.csrf_token = secrets.token_urlsafe(32)
        self.session_id: str | None = None
        self.deadline: float | None = None
        self.last_activity = clock()
        self._token_used = False
        self._auth_lock = threading.Lock()
        self.feed_lock = threading.Lock()

    def claim_token(self, candidate: str) -> str | None:
        """Exchange the one-time login token for a session id (once only)."""
        with self._auth_lock:
            if self._token_used or not hmac.compare_digest(candidate, self.token):
                return None
            self._token_used = True
            self.session_id = secrets.token_urlsafe(32)
            return self.session_id

    def session_valid(self, candidate: str | None) -> bool:
        """Check a session cookie value."""
        with self._auth_lock:
            return bool(
                candidate and self.session_id and hmac.compare_digest(candidate, self.session_id)
            )

    def touch(self) -> None:
        """Record activity so the idle timer restarts."""
        self.last_activity = self.clock()

    def seconds_left(self) -> int | None:
        """Seconds until the session limit, or ``None`` when there is no limit."""
        if self.deadline is None:
            return None
        return max(0, int(self.deadline - self.clock()))


class AdminHandler(BaseHTTPRequestHandler):
    """Routes for the admin page and its JSON API."""

    server: AdminServer
    server_version = "DashboardAdmin"
    sys_version = ""
    timeout = 10

    def log_message(self, format: str, *args: object) -> None:
        """Do not log request lines: the login URL carries a token."""

    # ----- verbs

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_HEAD(self) -> None:
        self._text(405, "Method not allowed.")

    do_DELETE = do_PATCH = do_OPTIONS = do_HEAD

    # ----- dispatch

    def _handle(self, method: str) -> None:
        try:
            parts = urlsplit(self.path)
            host = self.headers.get("Host", "")
            if not self._hostname_allowed(host):
                self._text(403, "Forbidden.")
                return
            if method != "GET" and not self._origin_allowed(host):
                self._text(403, "Forbidden.")
                return
            query = parse_qs(parts.query)
            if method == "GET" and parts.path == "/" and "token" in query:
                self._login(query["token"][0])
                return
            if not self.server.session_valid(self._cookie()):
                self._unauthorized(parts.path)
                return
            self.server.touch()
            if method == "GET":
                self._get(parts.path)
                return
            if not hmac.compare_digest(self.headers.get("X-CSRF-Token", ""), self.server.csrf_token):
                self._json(403, {"error": "Missing or wrong security token. Reload the page."})
                return
            self._write(method, parts.path)
        except BackgroundError as exc:
            self._json(400, {"error": str(exc)})
        except StoreError as exc:
            self._json(409 if isinstance(exc, RevisionConflict) else 400, {"error": str(exc)})
        except (TypeError, ValueError):  # json.JSONDecodeError is a ValueError
            self._json(400, {"error": "The request could not be understood."})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception as exc:
            logger.error("Admin request failed (%s).", type(exc).__name__)
            self._json(500, {"error": "Unexpected error. See the terminal running the admin page."})

    def _get(self, path: str) -> None:
        if path in ASSETS:
            name, content_type = ASSETS[path]
            self._send(200, (WEB_DIRECTORY / name).read_bytes(), content_type)
        elif path == "/api/state":
            self._json(200, self._state())
        elif path == "/api/ping":
            self._json(200, {"ok": True, "seconds_left": self.server.seconds_left()})
        elif path == "/api/backgrounds":
            self._json(200, self.server.store.backgrounds().describe())
        elif path == "/api/background-thumb":
            query = parse_qs(urlsplit(self.path).query)
            data = self.server.store.backgrounds().thumbnail(
                query.get("folder", [""])[0], query.get("name", [""])[0]
            )
            self._send(200, data, "image/jpeg")
        else:
            self._text(404, "Not found.")

    def _upload_photo(self) -> None:
        content_type = self.headers.get("Content-Type", "")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise BackgroundError("The upload was not understood.") from None
        if length <= 0 or length > MAX_UPLOAD_BYTES:
            raise BackgroundError(f"Photos must be smaller than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
        query = parse_qs(urlsplit(self.path).query)
        month_text = query.get("month", [""])[0]
        if month_text and not month_text.isdigit():
            raise BackgroundError("Choose a month from 1 to 12.")
        data = self.rfile.read(length)
        if len(data) != length:
            raise BackgroundError("The upload was cut short. Try again.")
        library = self.server.store.backgrounds()
        library.save_upload(
            data, query.get("name", ["photo"])[0][:200], content_type, int(month_text) if month_text else None
        )
        self._json(200, library.describe())

    def _write(self, method: str, path: str) -> None:
        if method == "POST" and path == "/api/backgrounds/upload":
            self._upload_photo()
            return
        body = self._json_body()
        if method == "POST" and path == "/api/backgrounds/delete":
            library = self.server.store.backgrounds()
            library.delete(body.get("folder"), body.get("name"))
            self._json(200, library.describe())
            return
        if method == "PUT" and path == "/api/config":
            logger.info("Admin page: saving configuration changes.")
            self.server.store.apply(body)
            self._json(200, self._state())
        elif method == "POST" and path == "/api/feed-test":
            index = body.get("index")
            url = body.get("url")
            inputs = self.server.store.feed_test_inputs(
                index if isinstance(index, int) and not isinstance(index, bool) else None,
                url if isinstance(url, str) else None,
            )
            if not self.server.feed_lock.acquire(blocking=False):
                raise StoreError("A feed test is already running.")
            try:
                self._json(200, self.server.feed_tester(*inputs))
            finally:
                self.server.feed_lock.release()
        elif method == "POST" and path == "/api/shutdown":
            self._json(200, {"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        else:
            self._text(404, "Not found.")

    def _state(self) -> dict[str, Any]:
        state = self.server.store.state()
        state["csrf"] = self.server.csrf_token
        state["seconds_left"] = self.server.seconds_left()
        return state

    # ----- request checks

    @staticmethod
    def _hostname_allowed(host_header: str) -> bool:
        try:
            hostname = urlsplit(f"//{host_header}").hostname
        except ValueError:
            return False
        return hostname is not None and hostname.lower() in ALLOWED_HOSTNAMES

    def _origin_allowed(self, host_header: str) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True  # not a browser cross-site request; the CSRF header still applies
        return origin.lower() == f"http://{host_header}".lower()

    def _cookie(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return None
        morsel = jar.get(COOKIE_NAME)
        return morsel.value if morsel else None

    def _json_body(self) -> dict[str, Any]:
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ValueError("JSON required")
        length = int(self.headers.get("Content-Length", "0"))
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("body size")
        body = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(body, dict):
            raise TypeError("JSON object required")
        return body

    # ----- login

    def _login(self, candidate: str) -> None:
        session = self.server.claim_token(candidate)
        if session is None:
            time.sleep(0.5)
            self._text(
                403,
                "This login link is invalid or was already used. "
                "Run the admin command again to get a new one.",
            )
            return
        self._send(
            303,
            b"",
            "text/plain; charset=utf-8",
            {
                "Location": "/",
                "Set-Cookie": f"{COOKIE_NAME}={session}; HttpOnly; SameSite=Strict; Path=/",
            },
        )

    def _unauthorized(self, path: str) -> None:
        if path.startswith("/api/"):
            self._json(401, {"error": "Not signed in."})
        else:
            self._text(401, "Not signed in. Open the login link printed by the admin command.")

    # ----- responses

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in {**SECURITY_HEADERS, **(headers or {})}.items():
            self.send_header(name, value)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: object) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

    def _text(self, status: int, message: str) -> None:
        self._send(status, message.encode("utf-8"), "text/plain; charset=utf-8")


# --------------------------------------------------------------------------- running


def run_admin(
    store: ConfigStore,
    *,
    port: int,
    minutes: int,
    idle_minutes: int,
    announce: Callable[[str], None],
    stop_on_stdin_eof: bool = False,
) -> int:
    """Serve the admin page until the time limit, idle limit, Ctrl+C or a stop request."""
    server = AdminServer(port, store)
    now = server.clock()
    server.deadline = now + minutes * 60 if minutes > 0 else None
    actual_port = server.server_address[1]
    limit = f"stops after {minutes} minute(s)" if minutes > 0 else "no time limit"
    announce(
        f"Admin page is listening on 127.0.0.1:{actual_port} only ({limit}; "
        f"stops after {idle_minutes} idle minute(s)).\n"
        f"Reach it through your SSH tunnel, e.g. ssh -L {actual_port}:127.0.0.1:{actual_port} <pi>\n"
        f"ADMIN_URL=http://127.0.0.1:{actual_port}/?token={server.token}\n"
    )
    stop = threading.Event()

    def watchdog() -> None:
        while not stop.wait(1.0):
            current = server.clock()
            if server.deadline is not None and current >= server.deadline:
                logger.info("Admin page: session time limit reached.")
            elif current - server.last_activity >= idle_minutes * 60:
                logger.info("Admin page: idle limit reached.")
            else:
                continue
            server.shutdown()
            return

    def stdin_watch() -> None:
        try:
            while sys.stdin.read(1024):
                pass
        except (OSError, ValueError):
            pass
        if not stop.is_set():
            logger.info("Admin page: the SSH session ended.")
            server.shutdown()

    threading.Thread(target=watchdog, name="admin-watchdog", daemon=True).start()
    if stop_on_stdin_eof:
        threading.Thread(target=stdin_watch, name="admin-stdin", daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        logger.info("Admin page: stopped.")
    finally:
        stop.set()
        server.server_close()
    announce("Admin page stopped.\n")
    return 0
