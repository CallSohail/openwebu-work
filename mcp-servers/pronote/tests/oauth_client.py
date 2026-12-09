"""Plays Open WebUI's part in the OAuth 2.1 flow (as in open_webui/utils/oauth.py, 0.14)."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from urllib.parse import parse_qs, urlparse

import httpx

REDIRECT = "https://chat.example.fr/oauth/clients/pronote/callback"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


async def discover_and_register(http: httpx.AsyncClient) -> dict:
    r = await http.post("/mcp", json={"jsonrpc": "2.0", "method": "initialize", "params": {}, "id": 1},
                        headers=MCP_HEADERS)
    assert r.status_code == 401, r.text
    prm_url = re.search(r'resource_metadata="([^"]+)"', r.headers["www-authenticate"]).group(1)
    prm = (await http.get(urlparse(prm_url).path)).json()
    asm = (await http.get("/.well-known/oauth-authorization-server")).json()
    reg = await http.post(urlparse(asm["registration_endpoint"]).path, json={
        "redirect_uris": [REDIRECT], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "client_secret_post",
        "scope": " ".join(prm.get("scopes_supported", [])), "client_name": "Open WebUI"})
    return {"prm": prm, "asm": asm, "client": reg.json(), "status": reg.status_code}


async def authorize(http: httpx.AsyncClient, ctx: dict) -> tuple[str, str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(8)
    r = await http.get("/authorize", params={
        "response_type": "code", "client_id": ctx["client"]["client_id"], "redirect_uri": REDIRECT,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "scope": "pronote", "resource": ctx["prm"]["resource"]})
    assert r.status_code == 302, r.text
    login = urlparse(r.headers["location"])
    return login.path + "?" + login.query, verifier, state


async def login(http: httpx.AsyncClient, login_url: str, form: dict, files: dict | None = None) -> httpx.Response:
    pid = parse_qs(urlparse(login_url).query)["req"][0]
    page = await http.get(login_url)
    assert page.status_code == 200 and "Connecter Pronote" in page.text
    return await http.post("/login", data={"req": pid, **form}, files=files)


async def exchange(http: httpx.AsyncClient, ctx: dict, location: str, verifier: str, state: str) -> dict:
    q = parse_qs(urlparse(location).query)
    assert q["state"][0] == state
    r = await http.post("/token", data={
        "grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": REDIRECT,
        "code_verifier": verifier, "client_id": ctx["client"]["client_id"],
        "client_secret": ctx["client"]["client_secret"], "resource": ctx["prm"]["resource"]})
    assert r.status_code == 200, r.text
    return r.json()


async def rpc(http: httpx.AsyncClient, token: str, method: str, params: dict | None = None) -> httpx.Response:
    return await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                           headers={**MCP_HEADERS, "Authorization": f"Bearer {token}",
                                    "MCP-Protocol-Version": "2025-06-18"})


async def call_tool(http: httpx.AsyncClient, token: str, name: str, args: dict | None = None) -> dict:
    r = await rpc(http, token, "tools/call", {"name": name, "arguments": args or {}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    if result.get("isError"):
        return {"error": result["content"][0]["text"]}
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])
