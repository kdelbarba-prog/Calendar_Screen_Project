"""HTTP behavior and security controls of the loopback admin server."""

from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator

import pytest

from dashboard.admin.server import AdminServer, run_admin
from dashboard.admin.store import AdminPaths, ConfigStore

FEED = "https://calendar.example/private/abc123/basic.ics"
MINT = {"bg": "#2A9D8F", "fg": "#FFFFFF", "tentative_bg": "#CFEAE6", "tentative_fg": "#10302C"}


class Client:
    """Minimal browser stand-in that keeps the session cookie by hand."""

    def __init__(self, server: AdminServer) -> None:
        self.server = server
        self.port = server.server_address[1]
        self.cookie: str | None = None
        self.csrf: str | None = None

    def request(self, method: str, path: str, body=None, headers=None, *, host: str | None = None, cookie: bool = True):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        sent = {"Host": f"127.0.0.1:{self.port}" if host is None else host}
        if cookie and self.cookie:
            sent["Cookie"] = f"dashboard_admin={self.cookie}"
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            sent["Content-Type"] = "application/json"
        sent.update(headers or {})
        connection.request(method, path, body=payload, headers=sent)
        response = connection.getresponse()
        data = response.read()
        result = (response.status, {k.lower(): v for k, v in response.getheaders()}, data)
        connection.close()
        return result

    def login(self) -> None:
        status, headers, _ = self.request("GET", f"/?token={self.server.token}", cookie=False)
        assert status == 303
        self.cookie = headers["set-cookie"].split(";")[0].split("=", 1)[1]
        state = self.json("GET", "/api/state")
        self.csrf = state["csrf"]

    def json(self, method: str, path: str, body=None, expect: int = 200, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        if method != "GET" and self.csrf:
            headers.setdefault("X-CSRF-Token", self.csrf)
        status, _, data = self.request(method, path, body, headers, **kwargs)
        assert status == expect, (status, data[:200])
        return json.loads(data)


@pytest.fixture
def server(admin_project: AdminPaths) -> Iterator[AdminServer]:
    calls: list[tuple] = []

    def fake_tester(*args):
        calls.append(args)
        return {"ok": True, "message": "Feed works: 3 event(s) in the next 30 days.", "count": 3}

    instance = AdminServer(0, ConfigStore(admin_project), feed_tester=fake_tester)
    instance.calls = calls  # type: ignore[attr-defined]
    thread = threading.Thread(target=instance.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield instance
    instance.shutdown()
    instance.server_close()
    thread.join(timeout=5)


@pytest.fixture
def client(server: AdminServer) -> Client:
    browser = Client(server)
    browser.login()
    return browser


# ------------------------------------------------------------------ binding and login


def test_binds_to_loopback_only(server: AdminServer) -> None:
    assert server.server_address[0] == "127.0.0.1"


def test_nothing_is_served_without_logging_in(server: AdminServer) -> None:
    browser = Client(server)
    for path in ("/", "/admin.js", "/admin.css", "/api/state", "/api/ping"):
        assert browser.request("GET", path)[0] in {401}


def test_wrong_token_is_rejected_and_gives_no_session(server: AdminServer) -> None:
    browser = Client(server)
    status, headers, _ = browser.request("GET", "/?token=wrong", cookie=False)
    assert status == 403 and "set-cookie" not in headers


def test_token_works_once_only(server: AdminServer) -> None:
    first = Client(server)
    first.login()
    second = Client(server)
    assert second.request("GET", f"/?token={server.token}", cookie=False)[0] == 403
    assert first.request("GET", "/api/ping")[0] == 200  # the first session is unaffected


def test_session_cookie_flags(server: AdminServer) -> None:
    status, headers, _ = Client(server).request("GET", f"/?token={server.token}", cookie=False)
    cookie = headers["set-cookie"]
    assert status == 303 and headers["location"] == "/"
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/" in cookie


def test_forged_cookie_is_rejected(client: Client) -> None:
    client.cookie = "not-the-session"
    assert client.request("GET", "/api/state")[0] == 401


def test_pages_carry_strict_security_headers(client: Client) -> None:
    status, headers, body = client.request("GET", "/")
    assert status == 200 and b"Calendar Screen Admin" in body
    assert "script-src 'self'" in headers["content-security-policy"]
    assert "'unsafe-inline'" not in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert "server" in headers and "Python" not in headers["server"]
    for asset, kind in (("/admin.js", "javascript"), ("/admin.css", "css")):
        status, headers, _ = client.request("GET", asset)
        assert status == 200 and kind in headers["content-type"]


def test_unknown_paths_and_methods(client: Client) -> None:
    assert client.request("GET", "/etc/passwd")[0] == 404
    assert client.request("GET", "/../../etc/passwd")[0] == 404
    assert client.request("GET", "/.env")[0] == 404
    assert client.request("DELETE", "/api/state")[0] == 405
    assert client.request("HEAD", "/")[0] == 405


# ------------------------------------------------------------------ rebinding and CSRF


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8081", "127.0.0.1.evil.example", ""])
def test_foreign_host_header_is_rejected_even_when_signed_in(client: Client, host: str) -> None:
    assert client.request("GET", "/api/state", host=host)[0] == 403


def test_localhost_names_are_accepted(client: Client) -> None:
    assert client.request("GET", "/api/ping", host=f"localhost:{client.port}")[0] == 200


def test_writes_need_the_csrf_header(client: Client) -> None:
    body = {"revision": "x", "calendars": []}
    assert client.request("PUT", "/api/config", body)[0] == 403
    assert client.request("PUT", "/api/config", body, {"X-CSRF-Token": "wrong"})[0] == 403


def test_cross_origin_writes_are_rejected(client: Client) -> None:
    status, _, _ = client.request(
        "POST", "/api/shutdown", {}, {"X-CSRF-Token": client.csrf, "Origin": "http://evil.example"}
    )
    assert status == 403
    status, _, _ = client.request("POST", "/api/shutdown", {}, {"X-CSRF-Token": client.csrf, "Origin": "null"})
    assert status == 403


def test_same_origin_writes_are_accepted(client: Client) -> None:
    origin = f"http://127.0.0.1:{client.port}"
    state = client.json("GET", "/api/state")
    client.json("PUT", "/api/config", {"revision": state["revision"]}, headers={"Origin": origin})


def test_writes_must_be_json(client: Client) -> None:
    connection = http.client.HTTPConnection("127.0.0.1", client.port, timeout=5)
    connection.request(
        "PUT", "/api/config", body=b"revision=x",
        headers={"Host": f"127.0.0.1:{client.port}", "Cookie": f"dashboard_admin={client.cookie}",
                 "X-CSRF-Token": client.csrf, "Content-Type": "text/plain"},
    )
    assert connection.getresponse().status == 400


def test_oversized_and_malformed_bodies_are_rejected(client: Client) -> None:
    headers = {"Host": f"127.0.0.1:{client.port}", "Cookie": f"dashboard_admin={client.cookie}",
               "X-CSRF-Token": client.csrf, "Content-Type": "application/json"}
    connection = http.client.HTTPConnection("127.0.0.1", client.port, timeout=5)
    connection.request("PUT", "/api/config", body=b"{", headers=headers)
    assert connection.getresponse().status == 400
    connection = http.client.HTTPConnection("127.0.0.1", client.port, timeout=5)
    connection.putrequest("PUT", "/api/config", skip_host=True)
    for name, value in {**headers, "Content-Length": str(10_000_000)}.items():
        connection.putheader(name, value)
    connection.endheaders()
    assert connection.getresponse().status == 400


# ------------------------------------------------------------------ the API itself


def test_state_has_no_secrets_and_includes_csrf(client: Client) -> None:
    state = client.json("GET", "/api/state")
    assert state["csrf"] == client.csrf and state["seconds_left"] is None
    assert [c["name"] for c in state["calendars"]] == ["Home", "US Holidays"]


def test_save_palette_and_calendar_end_to_end_without_leaking_the_url(client: Client, admin_project: AdminPaths) -> None:
    state = client.json("GET", "/api/state")
    calendars = [dict(c) for c in state["calendars"]]
    calendars.append({"index": None, "name": "Soccer", "type": "ics", "color": "mint", "enabled": True, "url": FEED})
    saved = client.json(
        "PUT", "/api/config",
        {"revision": state["revision"], "palette": {**state["palette"], "mint": MINT}, "calendars": calendars},
    )
    assert saved["calendars"][-1]["color"] == "mint" and saved["calendars"][-1]["url_set"] is True
    assert FEED not in json.dumps(saved)
    assert FEED in admin_project.env.read_text(encoding="utf-8")
    assert "mint:" in admin_project.local_palette.read_text(encoding="utf-8")
    for path in ("/api/state", "/api/ping", "/"):
        assert FEED.encode() not in client.request("GET", path)[2]


def test_validation_errors_come_back_as_400_with_a_message(client: Client) -> None:
    state = client.json("GET", "/api/state")
    bad = [dict(c) for c in state["calendars"]] + [{"index": None, "name": "X", "type": "ics", "color": "blue", "url": "ftp://x"}]
    result = client.json("PUT", "/api/config", {"revision": state["revision"], "calendars": bad}, expect=400)
    assert "https://" in result["error"]


def test_stale_revision_gives_409(client: Client, admin_project: AdminPaths) -> None:
    state = client.json("GET", "/api/state")
    admin_project.env.write_text("# changed\n", encoding="utf-8")
    client.json("PUT", "/api/config", {"revision": state["revision"]}, expect=409)


def test_feed_test_passes_the_url_to_the_tester_and_never_echoes_it(client: Client, server: AdminServer) -> None:
    result = client.json("POST", "/api/feed-test", {"url": FEED})
    assert result["ok"] is True and FEED not in json.dumps(result)
    calendar = server.calls[0][0]  # type: ignore[attr-defined]
    assert calendar.url.get_secret_value() == FEED
    client.json("POST", "/api/feed-test", {"url": "ftp://nope"}, expect=400)
    client.json("POST", "/api/feed-test", {}, expect=400)


def test_seconds_left_uses_the_deadline(server: AdminServer) -> None:
    now = [100.0]
    server.clock = lambda: now[0]
    server.deadline = 160.0
    assert server.seconds_left() == 60
    now[0] = 500.0
    assert server.seconds_left() == 0


# ------------------------------------------------------------------ running and stopping


def test_run_admin_announces_url_and_stops_on_request(admin_project: AdminPaths) -> None:
    lines: list[str] = []
    done = threading.Event()
    thread = threading.Thread(
        target=lambda: (run_admin(ConfigStore(admin_project), port=0, minutes=5, idle_minutes=5, announce=lines.append), done.set()),
        daemon=True,
    )
    thread.start()
    for _ in range(100):
        if any("ADMIN_URL=" in line for line in lines):
            break
        threading.Event().wait(0.05)
    announced = next(line for line in lines if "ADMIN_URL=" in line)
    url = next(part for part in announced.splitlines() if part.startswith("ADMIN_URL="))[len("ADMIN_URL="):]
    assert url.startswith("http://127.0.0.1:") and "?token=" in url

    port = int(url.split(":")[2].split("/")[0])
    token = url.split("token=")[1]
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("GET", f"/?token={token}")
    response = connection.getresponse()
    cookie = response.getheader("Set-Cookie").split(";")[0]
    response.read()
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("GET", "/api/state", headers={"Cookie": cookie})
    csrf = json.loads(connection.getresponse().read())["csrf"]
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("POST", "/api/shutdown", body=b"{}", headers={
        "Cookie": cookie, "X-CSRF-Token": csrf, "Content-Type": "application/json"})
    assert connection.getresponse().status == 200
    assert done.wait(5), "the server did not stop after /api/shutdown"
    assert lines[-1] == "Admin page stopped.\n"
