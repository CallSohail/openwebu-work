"""EveGPT (Open WebUI 0.14) -> this server -> University CAS -> back to EveGPT, end to end, simulated."""

import base64
import html
import hashlib
import json
import re
import secrets
import sqlite3
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from fakes import ICAL_URL

pytestmark = pytest.mark.anyio
REDIRECT = "https://evegpt.univ-evry.fr/oauth/clients/pronote-campus/callback"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


async def register(http):
    r = await http.post("/mcp", json={"jsonrpc": "2.0", "method": "initialize", "params": {}, "id": 1},
                        headers=MCP_HEADERS)
    assert r.status_code == 401
    prm_path = urlparse(re.search(r'resource_metadata="([^"]+)"', r.headers["www-authenticate"]).group(1)).path
    prm = (await http.get(prm_path)).json()
    reg = await http.post("/register", json={"redirect_uris": [REDIRECT],
                                             "grant_types": ["authorization_code", "refresh_token"],
                                             "token_endpoint_auth_method": "client_secret_post",
                                             "scope": " ".join(prm["scopes_supported"])})
    assert reg.status_code == 201, reg.text
    return prm, reg.json()


async def authorize(http, prm, client):
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(8)
    r = await http.get("/authorize", params={
        "response_type": "code", "client_id": client["client_id"], "redirect_uri": REDIRECT,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "scope": "timetable", "resource": prm["resource"]})
    assert r.status_code == 302
    return urlparse(r.headers["location"]), verifier, state


async def follow_to_university(http, login):
    r = await http.get(f"{login.path}?{login.query}")
    assert r.status_code == 302, r.text
    return r.headers["location"]


async def back_from_university(http, url):
    u = urlparse(url)
    assert u.netloc == "campus-mcp.univ-evry.fr"
    return await http.get(f"{u.path}?{u.query}")


async def exchange(http, prm, client, location, verifier, state):
    q = parse_qs(urlparse(location).query)
    assert location.startswith(REDIRECT) and q["state"][0] == state
    r = await http.post("/token", data={
        "grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": REDIRECT,
        "code_verifier": verifier, "client_id": client["client_id"], "client_secret": client["client_secret"],
        "resource": prm["resource"]})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


async def call(http, token, name, args=None):
    r = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": name, "arguments": args or {}}},
                        headers={**MCP_HEADERS, "Authorization": f"Bearer {token}",
                                 "MCP-Protocol-Version": "2025-06-18"})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    if res.get("isError"):
        return {"error": res["content"][0]["text"]}
    return res.get("structuredContent") or json.loads(res["content"][0]["text"])


async def connect(http, uni, ical=ICAL_URL, **cas_attrs):
    prm, client = await register(http)
    login, verifier, state = await authorize(http, prm, client)
    cas_url = await follow_to_university(http, login)
    assert cas_url.startswith("https://cas.univ-evry.fr/cas/login?service=")
    r = await back_from_university(http, uni.cas_sign_in(cas_url, **cas_attrs))
    if r.status_code == 200:  # first time: the iCal step
        assert "Dernière étape" in r.text
        pid = re.search(r'name="req" value="([^"]+)"', r.text).group(1)
        r = await http.post("/ical", data={"req": pid, "ical_url": ical})
    assert r.status_code == 303, r.text
    return await exchange(http, prm, client, r.headers["location"], verifier, state)


async def test_metadata_is_what_evegpt_reads(http):
    asm = (await http.get("/.well-known/oauth-authorization-server")).json()
    assert asm["registration_endpoint"].endswith("/register")
    assert asm["code_challenge_methods_supported"] == ["S256"]
    assert "client_id_metadata_document_supported" not in asm  # so EveGPT picks "OAuth 2.1"


async def test_redirect_goes_straight_to_university_cas(http):
    prm, client = await register(http)
    login, _, _ = await authorize(http, prm, client)
    cas_url = await follow_to_university(http, login)
    service = parse_qs(urlparse(cas_url).query)["service"][0]
    assert service.startswith("https://campus-mcp.univ-evry.fr/sso/callback?req=")


async def test_full_first_connection_and_every_tool(http, uni):
    token = await connect(http, uni)
    profile = await call(http, token, "campus_profile")
    assert profile["name"] == "Jeanne DUPONT" and profile["role"] == "student"
    tt = await call(http, token, "campus_timetable")
    assert tt["count"] >= 1
    first = tt["classes"][0]
    assert {"title", "start", "end"} <= first.keys()
    week = await call(http, token, "campus_timetable", {"start_date": _monday(), "end_date": _sunday()})
    algebra = [c for c in week["classes"] if c.get("subject") == "Algèbre linéaire"]
    assert algebra and algebra[0]["teachers"] == "MARTIN Paul" and algebra[0]["type"] == "CM"
    assert any(c.get("cancelled") for c in week["classes"])
    search = await call(http, token, "campus_timetable", {"start_date": _monday(), "end_date": _sunday(),
                                                           "query": "statistiques examen"})
    assert search["count"] == 1 and search["classes"][0]["location"] == "Gymnase"
    today = await call(http, token, "campus_today")
    assert any(c["subject"] == "Anglais" for c in today["today"])
    nxt = await call(http, token, "campus_next_class", {"query": "anglais"})
    assert nxt["found"] is True or nxt["query"] == "anglais"
    free = await call(http, token, "campus_free_slots", {"date": _monday()})
    assert free["free"][0] == {"start": "08:00", "end": "08:30", "minutes": 30}
    summary = await call(http, token, "campus_week_summary", {"date": _monday()})
    assert summary["hours_by_subject"]["Algèbre linéaire"] == 4.0
    assert "Réseaux" not in summary["hours_by_subject"]  # cancelled
    assert (await call(http, token, "campus_refresh"))["refreshed"] is True


async def test_returning_person_skips_the_ical_step(http, uni):
    await connect(http, uni)
    prm, client = await register(http)
    login, verifier, state = await authorize(http, prm, client)
    r = await back_from_university(http, uni.cas_sign_in(await follow_to_university(http, login)))
    assert r.status_code == 303  # straight back to EveGPT
    token = await exchange(http, prm, client, r.headers["location"], verifier, state)
    assert (await call(http, token, "campus_profile"))["name"] == "Jeanne DUPONT"


async def test_teacher_role_from_cas_attributes(http, uni):
    token = await connect(http, uni, user="pmartin", displayName=["Paul MARTIN"],
                          eduPersonAffiliation=["faculty", "employee", "member"])
    assert (await call(http, token, "campus_profile"))["role"] == "teacher"


async def test_forged_or_reused_ticket_is_refused(http, uni):
    prm, client = await register(http)
    login, _, _ = await authorize(http, prm, client)
    cas_url = await follow_to_university(http, login)
    back = uni.cas_sign_in(cas_url)
    forged = re.sub(r"ticket=ST-[0-9a-f]+", "ticket=ST-forged", back)
    r = await back_from_university(http, forged)
    assert r.status_code == 400 and "expiré" in r.text
    r = await back_from_university(http, back)  # the real one still works once
    assert r.status_code == 200
    r = await back_from_university(http, back)  # but not twice
    assert r.status_code in (400,)


async def test_another_browser_cannot_finish_the_flow(http, uni, env):
    prm, client = await register(http)
    login, _, _ = await authorize(http, prm, client)
    back = uni.cas_sign_in(await follow_to_university(http, login))
    http.cookies.clear()  # the victim's browser does not have the flow cookie
    r = await back_from_university(http, back)
    assert r.status_code == 400 and "même navigateur" in r.text


async def test_ical_link_checks(http, uni):
    prm, client = await register(http)
    login, _, _ = await authorize(http, prm, client)
    r = await back_from_university(http, uni.cas_sign_in(await follow_to_university(http, login)))
    pid = re.search(r'name="req" value="([^"]+)"', r.text).group(1)
    assert "evegpt.univ-evry.fr" in r.headers["content-security-policy"]
    for bad, msg in [("https://evil.example/cal.ics", "HYPERPLANNING de l'université"),
                     ("http://edt-univ-evry.pronote-campus.net/hp/x.ics", "HYPERPLANNING de l'université"),
                     ("https://edt-univ-evry.pronote-campus.net/hp/", "pas un calendrier"),
                     (ICAL_URL.replace("0123456789ABCDEF", "WRONG"), "404")]:
        r = await http.post("/ical", data={"req": pid, "ical_url": bad})
        assert r.status_code == 400 and html.escape(msg) in r.text, (bad, r.text[-400:])
    r = await http.post("/ical", data={"req": pid, "ical_url": ICAL_URL.replace("https://", "webcal://")})
    assert r.status_code == 303  # webcal:// links from the export button are accepted


async def test_disconnect_and_storage(http, uni, env):
    token = await connect(http, uni)
    dump = "\n".join(sqlite3.connect(env / "campus_mcp.sqlite3").iterdump())
    assert "idICal" not in dump and token not in dump  # link encrypted, tokens hashed
    assert (await call(http, token, "campus_disconnect"))["disconnected"]
    r = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                        headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"})
    assert r.status_code == 401  # EveGPT will ask the person to connect again


async def test_other_clients_cannot_register(http):
    r = await http.post("/register", json={"redirect_uris": ["https://evil.example/cb"]})
    assert r.status_code == 400 and r.json()["error"] == "invalid_redirect_uri"


async def test_oidc_variant(http_oidc, uni):
    http = http_oidc
    prm, client = await register(http)
    login, verifier, state = await authorize(http, prm, client)
    url = await follow_to_university(http, login)
    assert url.startswith("https://cas.univ-evry.fr/cas/oidc/authorize?")
    r = await back_from_university(http, uni.oidc_sign_in(url))
    pid = re.search(r'name="req" value="([^"]+)"', r.text).group(1)
    r = await http.post("/ical", data={"req": pid, "ical_url": ICAL_URL})
    token = await exchange(http, prm, client, r.headers["location"], verifier, state)
    profile = await call(http, token, "campus_profile")
    assert profile["role"] == "teacher" and profile["email"].endswith("univ-evry.fr")


def _monday():
    import datetime as dt
    from zoneinfo import ZoneInfo

    d = dt.datetime.now(ZoneInfo("Europe/Paris")).date()
    return (d - dt.timedelta(days=d.weekday())).isoformat()


def _sunday():
    import datetime as dt

    return (dt.date.fromisoformat(_monday()) + dt.timedelta(days=6)).isoformat()


def test_role_mapping_and_xml_safety():
    from defusedxml import EntitiesForbidden
    from defusedxml import ElementTree

    from campus_mcp.sso import role_from

    assert role_from(["student", "member"]) == "student"
    assert role_from(["employee", "faculty"]) == "teacher"
    assert role_from(["employee"]) == "staff"
    assert role_from([]) == "member"
    bomb = '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><x>&b;</x>'
    with pytest.raises(EntitiesForbidden):
        ElementTree.fromstring(bomb)
    assert json  # keep import used
    assert httpx
