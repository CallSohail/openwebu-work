"""OAuth 2.1 authorization server for Open WebUI, with Pronote as the sign-in step.

Pronote has no OAuth of its own, so this server is the authorization server
(RFC 8414 metadata, RFC 7591 registration, PKCE, RFC 8707 resource). Its
/authorize step sends the person to /login, where they connect their Pronote
account; only then is an authorization code handed back to Open WebUI.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from urllib.parse import urlparse

import anyio
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from . import pronote
from .config import Settings
from .login_page import render_login, render_message
from .qrcode import QRDecodeError, decode_qr
from .store import Store

log = logging.getLogger("pronote_mcp.auth")
SCOPE = "pronote"
CODE_TTL = 5 * 60
MAX_ATTEMPTS = 6


class PronoteOAuthProvider:
    def __init__(self, settings: Settings, store: Store, sessions: pronote.Sessions):
        self.settings = settings
        self.store = store
        self.sessions = sessions

    # --- Clients -----------------------------------------------------------------
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        info = self.store.get_client(client_id)
        return OAuthClientInformationFull.model_validate(info) if info else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        allowed = self.settings.allowed_redirect_uris
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        if allowed and not all(any(u.startswith(prefix) for prefix in allowed) for u in uris):
            raise RegistrationError(
                error="invalid_redirect_uri",
                error_description="This server only accepts the university's Open WebUI as a client.",
            )
        self.store.save_client(client_info.client_id, client_info.model_dump(mode="json", exclude_none=True))

    # --- Authorization -----------------------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        pid = secrets.token_urlsafe(24)
        self.store.save_pending(pid, client.client_id, params.model_dump(mode="json"))
        return f"{self.settings.public_url}/login?req={pid}"

    def issue_code(self, pid: str, subject: str) -> str:
        pending = self.store.get_pending(pid)
        if not pending:
            raise ValueError("expired")
        params = pending["params"]
        code = secrets.token_urlsafe(32)
        self.store.save_code(code, {
            "client_id": pending["client_id"],
            "code_challenge": params["code_challenge"],
            "redirect_uri": params["redirect_uri"],
            "redirect_uri_provided_explicitly": params["redirect_uri_provided_explicitly"],
            "resource": params.get("resource") or self.settings.resource_url,
            "subject": subject,
        }, time.time() + CODE_TTL)
        self.store.delete_pending(pid)
        return construct_redirect_uri(params["redirect_uri"], code=code, state=params.get("state"))

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str):
        data = self.store.get_code(authorization_code)
        if not data or data["client_id"] != client.client_id:
            return None
        return AuthorizationCode(code=authorization_code, scopes=[SCOPE], expires_at=time.time() + 60, **data)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        self.store.delete_code(authorization_code.code)  # single use
        return self._issue_tokens(client.client_id, authorization_code.subject or "", authorization_code.resource)

    def _issue_tokens(self, client_id: str, subject: str, resource: str | None) -> OAuthToken:
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        now = time.time()
        self.store.save_token(access, "access", client_id, subject, [SCOPE], resource,
                              now + self.settings.access_token_ttl, refresh)
        self.store.save_token(refresh, "refresh", client_id, subject, [SCOPE], resource,
                              now + self.settings.refresh_token_ttl, access)
        self.store.purge_expired()
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=self.settings.access_token_ttl,
                          refresh_token=refresh, scope=SCOPE)

    # --- Refresh -------------------------------------------------------------------
    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str):
        data = self.store.get_token(refresh_token, "refresh")
        if not data or data["client_id"] != client.client_id or not self._account_usable(data["subject"]):
            return None
        return RefreshToken(token=refresh_token, client_id=client.client_id, scopes=data["scopes"],
                            expires_at=int(data["expires"]) if data["expires"] else None,
                            resource=data["resource"], subject=data["subject"])

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        if not self._account_usable(refresh_token.subject or ""):
            raise TokenError(error="invalid_grant", error_description="Pronote account disconnected")
        self.store.delete_token_and_pair(refresh_token.token)  # rotate
        return self._issue_tokens(client.client_id, refresh_token.subject or "", refresh_token.resource)

    # --- Access ----------------------------------------------------------------------
    def _account_usable(self, subject: str) -> bool:
        account = self.store.get_account(subject)
        return bool(account and (account["creds"] or self.sessions.has_session(subject)))

    async def load_access_token(self, token: str) -> AccessToken | None:
        data = self.store.get_token(token, "access")
        if not data or not self._account_usable(data["subject"]):
            return None  # 401: Open WebUI refreshes, or asks the person to connect again
        return AccessToken(token=token, client_id=data["client_id"], scopes=data["scopes"],
                           expires_at=int(data["expires"]) if data["expires"] else None,
                           resource=data["resource"], subject=data["subject"])

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self.store.delete_token_and_pair(token.token)


# --- Login page ---------------------------------------------------------------------

def _no_store(resp: Response) -> Response:
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def make_login_routes(mcp, provider: PronoteOAuthProvider):
    settings = provider.settings

    def page(pid: str, error: str = "", tab: str = "", status: int = 200) -> Response:
        nonce = secrets.token_urlsafe(16)
        pending = provider.store.get_pending(pid) or {"params": {}}
        back = urlparse(str(pending["params"].get("redirect_uri", "")))
        back_origin = f" {back.scheme}://{back.netloc}" if back.scheme in ("http", "https") else ""
        resp = HTMLResponse(render_login(settings, pid, error, tab, nonce), status_code=status)
        resp.headers["Content-Security-Policy"] = (
            f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; img-src data: blob:; "
            f"form-action 'self'{back_origin}; base-uri 'none'; frame-ancestors 'none'"
        )
        return _no_store(resp)

    @mcp.custom_route("/login", methods=["GET"])
    async def login_get(request: Request) -> Response:
        pid = request.query_params.get("req", "")
        if not provider.store.get_pending(pid):
            return _no_store(HTMLResponse(render_message(
                "Lien expiré", "Revenez dans Open WebUI et relancez la connexion à Pronote."), status_code=400))
        return page(pid)

    @mcp.custom_route("/login", methods=["POST"])
    async def login_post(request: Request) -> Response:
        form = await request.form(max_files=1, max_fields=12)
        pid = str(form.get("req", ""))
        method = str(form.get("method", ""))
        pending = provider.store.get_pending(pid)
        if not pending:
            return _no_store(HTMLResponse(render_message(
                "Lien expiré", "Revenez dans Open WebUI et relancez la connexion à Pronote."), status_code=400))
        if provider.store.count_attempt(pid) > MAX_ATTEMPTS:
            provider.store.delete_pending(pid)
            return _no_store(HTMLResponse(render_message(
                "Trop d'essais", "Revenez dans Open WebUI et relancez la connexion à Pronote."), status_code=429))
        if method not in settings.login_methods:
            return page(pid, "Méthode de connexion indisponible.", status=400)

        account_pin = str(form.get("account_pin", "")).strip() or None
        try:
            if method == "qrcode":
                qr = _read_qr(form)
                result = await anyio.to_thread.run_sync(
                    pronote.login_qrcode, settings, qr, str(form.get("pin", "")).strip(), account_pin)
            else:
                result = await anyio.to_thread.run_sync(
                    pronote.login_password, settings, str(form.get("space", "")),
                    str(form.get("username", "")).strip(), str(form.get("password", "")), account_pin,
                    method == "ent")
        except (pronote.LoginFailed, QRDecodeError) as exc:
            return page(pid, str(exc), tab=method, status=400)

        provider.sessions.remember(result)
        log.info("Connected a Pronote %s account", result.role)
        return _no_store(RedirectResponse(provider.issue_code(pid, result.subject), status_code=303))

    @mcp.custom_route("/healthz", methods=["GET"])
    async def health(_: Request) -> Response:
        return Response("ok", media_type="text/plain")


def _read_qr(form) -> dict:
    text = str(form.get("qr_text", "")).strip()
    if text:
        try:
            return json.loads(text)
        except ValueError as exc:
            raise QRDecodeError("Le contenu du QR code n'est pas reconnu.") from exc
    upload = form.get("qr_image")
    if upload is None or isinstance(upload, str) or not upload.filename:
        raise QRDecodeError("Ajoutez une capture du QR code Pronote.")
    data = upload.file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise QRDecodeError("L'image est trop lourde (5 Mo au plus).")
    return decode_qr(data)
