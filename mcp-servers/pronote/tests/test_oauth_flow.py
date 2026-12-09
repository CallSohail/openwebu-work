"""The whole Open WebUI connection, offline, with a fake Pronote account."""

import sqlite3

import pytest

from oauth_client import REDIRECT, authorize, call_tool, discover_and_register, exchange, login, rpc

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def connect(http, space="eleve"):
    ctx = await discover_and_register(http)
    assert ctx["status"] == 201
    url, verifier, state = await authorize(http, ctx)
    r = await login(http, url, {"method": "password", "space": space, "username": "jdupont", "password": "right"})
    assert r.status_code == 303
    assert r.headers["location"].startswith(REDIRECT)
    return ctx, await exchange(http, ctx, r.headers["location"], verifier, state)


async def tool_names(http, token):
    r = await rpc(http, token, "tools/list")
    return {t["name"] for t in r.json()["result"]["tools"]}


async def test_discovery_matches_what_open_webui_reads(http):
    ctx = await discover_and_register(http)
    assert ctx["prm"]["resource"] == "https://mcp.example.fr/mcp"
    assert ctx["prm"]["scopes_supported"] == ["pronote"]
    assert ctx["asm"]["code_challenge_methods_supported"] == ["S256"]
    assert ctx["asm"]["registration_endpoint"].endswith("/register")


async def test_registration_refuses_other_redirects(http):
    r = await http.post("/register", json={"redirect_uris": ["https://evil.example/cb"],
                                           "grant_types": ["authorization_code", "refresh_token"]})
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_redirect_uri"


async def test_student_flow_and_role_filtering(http, fake_login):
    _, tokens = await connect(http, "eleve")
    names = await tool_names(http, tokens["access_token"])
    assert {"pronote_grades", "pronote_homework", "pronote_timetable"} <= names
    assert "pronote_class_students" not in names  # staff only
    assert "pronote_send_message" not in names  # write tools are off by default
    out = await call_tool(http, tokens["access_token"], "pronote_class_students", {"class_name": "3A"})
    assert "error" in out


async def test_teacher_sees_teacher_tools_only(http, fake_login):
    _, tokens = await connect(http, "professeur")
    names = await tool_names(http, tokens["access_token"])
    assert "pronote_timetable" in names and "pronote_discussions" in names
    assert "pronote_grades" not in names and "pronote_homework" not in names


async def test_rotated_pronote_token_is_saved_encrypted(http, fake_login, env):
    _, tokens = await connect(http)
    out = await call_tool(http, tokens["access_token"], "pronote_timetable", {})
    assert out["lessons"] == []
    db = sqlite3.connect(env / "pronote_mcp.sqlite3")
    dump = "\n".join(db.iterdump())
    assert "token-2" not in dump and "token-1" not in dump  # encrypted at rest
    assert tokens["access_token"] not in dump  # OAuth tokens stored hashed

    from pronote_mcp.store import Store
    account = Store(str(env), "s" * 40)._exec("SELECT subject FROM accounts")
    creds = Store(str(env), "s" * 40).get_account(account[0][0])["creds"]
    assert creds["password"] == "token-2"  # the rotated token, not the first one


async def test_refresh_rotates_and_revoke_works(http, fake_login):
    ctx, tokens = await connect(http)
    client = ctx["client"]
    form = {"client_id": client["client_id"], "client_secret": client["client_secret"]}
    r = await http.post("/token", data={**form, "grant_type": "refresh_token",
                                        "refresh_token": tokens["refresh_token"]})
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["access_token"] != tokens["access_token"]
    again = await http.post("/token", data={**form, "grant_type": "refresh_token",
                                            "refresh_token": tokens["refresh_token"]})
    assert again.status_code == 400  # old refresh token is single use
    assert (await rpc(http, tokens["access_token"], "tools/list")).status_code == 401

    await http.post("/revoke", data={**form, "token": new["access_token"]})
    assert (await rpc(http, new["access_token"], "tools/list")).status_code == 401


async def test_disconnect_forces_a_new_login(http, fake_login):
    _, tokens = await connect(http)
    out = await call_tool(http, tokens["access_token"], "pronote_disconnect")
    assert out["disconnected"] is True
    assert (await rpc(http, tokens["access_token"], "tools/list")).status_code == 401


async def test_wrong_password_shows_error_and_attempts_are_limited(http, fake_login):
    ctx = await discover_and_register(http)
    url, _, _ = await authorize(http, ctx)
    r = await login(http, url, {"method": "password", "space": "eleve", "username": "x", "password": "wrong"})
    assert r.status_code == 400 and "incorrect" in r.text
    assert "Content-Security-Policy" in r.headers and "chat.example.fr" in r.headers["Content-Security-Policy"]
    for _ in range(6):
        r = await login(http, url, {"method": "password", "space": "eleve", "username": "x", "password": "wrong"}) \
            if r.status_code != 429 else r
    assert r.status_code in (400, 429)
    r = await http.get(url)
    assert r.status_code == 400  # the request is gone after too many attempts


async def test_unknown_login_request_is_refused(http):
    r = await http.get("/login?req=nope")
    assert r.status_code == 400 and "expiré" in r.text


async def test_qr_code_screenshot_login(http, monkeypatch):
    """The recommended path: a screenshot of Pronote's QR code plus the 4-digit code."""
    import json

    from conftest import FakeClient
    from test_units import qr_png

    from pronote_mcp import pronote

    seen = {}

    def login_qrcode(settings, qr, pin, account_pin=None):
        seen.update(qr=qr, pin=pin)
        return pronote._finish(FakeClient(url=qr["url"]), "student", None, token=True)

    monkeypatch.setattr(pronote, "login_qrcode", login_qrcode)
    payload = {"url": "https://demo.index-education.net/pronote/mobile.eleve.html", "login": "AB", "jeton": "CD"}
    ctx = await discover_and_register(http)
    url, verifier, state = await authorize(http, ctx)
    r = await login(http, url, {"method": "qrcode", "pin": "4321"},
                    files={"qr_image": ("qr.png", qr_png(json.dumps(payload)), "image/png")})
    assert r.status_code == 303, r.text
    assert seen == {"qr": payload, "pin": "4321"}
    tokens = await exchange(http, ctx, r.headers["location"], verifier, state)
    assert "pronote_grades" in await tool_names(http, tokens["access_token"])
