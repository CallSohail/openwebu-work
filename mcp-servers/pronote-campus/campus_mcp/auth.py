"""OAuth 2.1 for Open WebUI, with the university SSO (CAS or OIDC) as the sign-in step.

Flow: Open WebUI /authorize -> /login -> university CAS login page -> /sso/callback
-> (first time only) /ical -> back to Open WebUI with an authorization code.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import secrets
import time
from urllib.parse import urlparse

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

from . import pages
from .config import Settings
from .sso import SSOError, start
from .store import Store
from .timetable import Timetables, TimetableError, normalise_ical_url

log = logging.getLogger("campus_mcp.auth")
SCOPE = "timetable"
CODE_TTL = 5 * 60
MAX_ATTEMPTS = 6
COOKIE = "campus_flow"


def subject_for(uid: str) -> str:
    return hashlib.sha256(f"campus|{uid.strip().lower()}".encode()).hexdigest()[:40]


class CampusOAuthProvider:
    def __init__(self, settings: Settings, store: Store):
        self.settings = settings
        self.store = store

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        info = self.store.get_client(client_id)
        return OAuthClientInformationFull.model_validate(info) if info else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        allowed = self.settings.allowed_redirect_uris
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        if allowed and not all(any(u.startswith(p) for p in allowed) for u in uris):
            raise RegistrationError(error="invalid_redirect_uri",
                                    error_description="Only the university's Open WebUI may register.")
        self.store.save_client(client_info.client_id, client_info.model_dump(mode="json", exclude_none=True))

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
            "client_id": pending["client_id"], "code_challenge": params["code_challenge"],
            "redirect_uri": params["redirect_uri"],
            "redirect_uri_provided_explicitly": params["redirect_uri_provided_explicitly"],
            "resource": params.get("resource") or self.settings.resource_url, "subject": subject,
        }, time.time() + CODE_TTL)
        self.store.delete_pending(pid)
        return construct_redirect_uri(params["redirect_uri"], code=code, state=params.get("state"))

    async def load_authorization_code(self, client, authorization_code: str):
        data = self.store.get_code(authorization_code)
        if not data or data["client_id"] != client.client_id:
            return None
        return AuthorizationCode(code=authorization_code, scopes=[SCOPE], expires_at=time.time() + 60, **data)

    async def exchange_authorization_code(self, client, authorization_code: AuthorizationCode) -> OAuthToken:
        self.store.delete_code(authorization_code.code)
        return self._issue(client.client_id, authorization_code.subject or "", authorization_code.resource)

    def _issue(self, client_id: str, subject: str, resource: str | None) -> OAuthToken:
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        now = time.time()
        self.store.save_token(access, "access", client_id, subject, [SCOPE], resource,
                              now + self.settings.access_token_ttl, refresh)
        self.store.save_token(refresh, "refresh", client_id, subject, [SCOPE], resource,
                              now + self.settings.refresh_token_ttl, access)
        self.store.purge_expired()
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=self.settings.access_token_ttl,
                          refresh_token=refresh, scope=SCOPE)

    def _usable(self, subject: str) -> bool:
        account = self.store.get_account(subject)
        return bool(account and account["secret"] and account["secret"].get("ical_url"))

    async def load_refresh_token(self, client, refresh_token: str):
        data = self.store.get_token(refresh_token, "refresh")
        if not data or data["client_id"] != client.client_id or not self._usable(data["subject"]):
            return None
        return RefreshToken(token=refresh_token, client_id=client.client_id, scopes=data["scopes"],
                            expires_at=int(data["expires"]) if data["expires"] else None,
                            resource=data["resource"], subject=data["subject"])

    async def exchange_refresh_token(self, client, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        if not self._usable(refresh_token.subject or ""):
            raise TokenError(error="invalid_grant", error_description="Account disconnected")
        self.store.delete_token_and_pair(refresh_token.token)
        return self._issue(client.client_id, refresh_token.subject or "", refresh_token.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        data = self.store.get_token(token, "access")
        if not data or not self._usable(data["subject"]):
            return None
        return AccessToken(token=token, client_id=data["client_id"], scopes=data["scopes"],
                           expires_at=int(data["expires"]) if data["expires"] else None,
                           resource=data["resource"], subject=data["subject"])

    async def revoke_token(self, token) -> None:
        self.store.delete_token_and_pair(token.token)


# --- Sign-in routes -------------------------------------------------------------------------

def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def make_routes(mcp, provider: CampusOAuthProvider, sso, timetables: Timetables):
    settings = provider.settings
    store = provider.store
    secure_cookie = settings.public_url.startswith("https://")

    def respond(html_fn, status: int = 200, back: str = "") -> Response:
        nonce = secrets.token_urlsafe(16)
        resp = HTMLResponse(html_fn(nonce), status_code=status)
        resp.headers["Content-Security-Policy"] = (
            f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
            f"form-action 'self'{back}; base-uri 'none'; frame-ancestors 'none'")
        return _no_store(resp)

    def expired(status: int = 400) -> Response:
        return respond(lambda n: pages.message(
            "Lien expiré", "Revenez dans EveGPT et relancez la connexion du connecteur.", n), status)

    def back_origin(pending: dict) -> str:
        u = urlparse(str(pending["params"].get("redirect_uri", "")))
        return f" {u.scheme}://{u.netloc}" if u.scheme in ("http", "https") else ""

    def same_browser(request: Request, pending: dict) -> bool:
        cookie = request.cookies.get(COOKIE, "")
        return bool(cookie and pending.get("browser") and secrets.compare_digest(_hash(cookie), pending["browser"]))

    def finish(pid: str, subject: str) -> Response:
        resp = RedirectResponse(provider.issue_code(pid, subject), status_code=303)
        resp.delete_cookie(COOKIE, path="/")
        return _no_store(resp)

    @mcp.custom_route("/login", methods=["GET"])
    async def login(request: Request) -> Response:
        pid = request.query_params.get("req", "")
        pending = store.get_pending(pid)
        if not pending:
            return expired()
        browser = secrets.token_urlsafe(24)
        store.bind_browser(pid, _hash(browser))
        try:
            url, flow = await start(sso, pid)
        except Exception:  # noqa: BLE001
            log.exception("SSO start failed")
            return respond(lambda n: pages.message(
                "Service indisponible", "Le service d'authentification de l'université ne répond pas.", n), 503)
        if flow:
            store.set_pending_identity(pid, {"_flow": flow})
        resp = RedirectResponse(url, status_code=302)  # straight to the university login page
        resp.set_cookie(COOKIE, browser, max_age=store.PENDING_TTL, httponly=True, secure=secure_cookie,
                        samesite="lax", path="/")
        return _no_store(resp)

    @mcp.custom_route("/sso/callback", methods=["GET"])
    async def callback(request: Request) -> Response:
        query = dict(request.query_params)
        pid = query.get("req") or query.get("state") or ""
        pending = store.get_pending(pid)
        if not pending:
            return expired()
        if not same_browser(request, pending):
            return respond(lambda n: pages.message(
                "Connexion interrompue", "Recommencez la connexion depuis EveGPT, dans le même navigateur.", n), 400)
        flow = (pending.get("identity") or {}).get("_flow", {})
        try:
            identity = await sso.validate(pid, query, flow)
        except SSOError as exc:
            reason = str(exc)
            return respond(lambda n: pages.message("Connexion refusée", reason, n), 400)
        subject = subject_for(identity.uid)
        account = store.get_account(subject)
        profile = {"uid": identity.uid, "email": identity.email, "role": identity.role,
                   "attributes": identity.attributes}
        if account and account["secret"] and account["secret"].get("ical_url"):
            store.save_account(subject, identity.role, identity.name, profile, account["secret"])
            log.info("Returning %s signed in", identity.role)
            return finish(pid, subject)
        store.set_pending_identity(pid, identity.to_dict())
        return respond(lambda n: pages.ical_step(pid, identity.name, settings.school_name, settings.campus_url, "", n),
                       back=back_origin(pending))

    @mcp.custom_route("/ical", methods=["POST"])
    async def ical(request: Request) -> Response:
        form = await request.form(max_files=0, max_fields=4)
        pid = str(form.get("req", ""))
        pending = store.get_pending(pid)
        if not pending or not pending.get("identity") or "uid" not in pending["identity"]:
            return expired()
        if not same_browser(request, pending):
            return respond(lambda n: pages.message(
                "Connexion interrompue", "Recommencez la connexion depuis EveGPT, dans le même navigateur.", n), 400)
        if store.count_attempt(pid) > MAX_ATTEMPTS:
            store.delete_pending(pid)
            return respond(lambda n: pages.message(
                "Trop d'essais", "Revenez dans EveGPT et relancez la connexion du connecteur.", n), 429)
        ident = pending["identity"]
        url = normalise_ical_url(str(form.get("ical_url", "")))

        def again(error: str) -> Response:
            return respond(lambda n: pages.ical_step(pid, ident["name"], settings.school_name, settings.campus_url,
                                                     error, n), 400, back_origin(pending))
        try:
            now = dt.datetime.now(timetables.tz)
            await timetables.fetch(url, fresh=True)
            timetables_count = len(await timetables.events(url, now - dt.timedelta(days=120),
                                                           now + dt.timedelta(days=240)))
        except TimetableError as exc:
            return again(str(exc))
        subject = subject_for(ident["uid"])
        profile = {"uid": ident["uid"], "email": ident["email"], "role": ident["role"],
                   "attributes": ident.get("attributes", {})}
        store.save_account(subject, ident["role"], ident["name"], profile, {"ical_url": url})
        log.info("New %s connected (%d events in feed)", ident["role"], timetables_count)
        return finish(pid, subject)

    @mcp.custom_route("/healthz", methods=["GET"])
    async def health(_: Request) -> Response:
        return Response("ok", media_type="text/plain")


def _no_store(resp: Response) -> Response:
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp
