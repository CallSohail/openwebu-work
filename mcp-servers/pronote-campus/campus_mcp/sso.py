"""University single sign-on: CAS protocol 3, or OpenID Connect.

The person signs in on the university's own login page (the same one HYPERPLANNING /
Pronote Campus uses). This server never sees their password: it only receives a one-time
ticket (CAS) or code (OIDC) and checks it directly with the SSO server.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
from dataclasses import asdict, dataclass, field
from urllib.parse import urlencode

import httpx
from defusedxml import ElementTree

from .config import Settings

log = logging.getLogger("campus_mcp.sso")
CAS_NS = {"cas": "http://www.yale.edu/tp/cas"}

STUDENT = {"student", "etudiant", "alum", "learner"}
TEACHER = {"faculty", "teacher", "enseignant", "researcher"}
STAFF = {"employee", "staff", "personnel", "affiliate"}


class SSOError(Exception):
    """A message that can be shown to the person."""


@dataclass
class Identity:
    uid: str
    name: str
    email: str
    role: str  # student | teacher | staff | member
    attributes: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def role_from(values: list[str]) -> str:
    """Map eduPerson affiliations to a role. Teacher wins over staff, staff over student."""
    vals = {v.strip().lower() for v in values if v}
    if vals & TEACHER:
        return "teacher"
    if vals & STAFF:
        return "staff"
    if vals & STUDENT:
        return "student"
    return "member"


def _first(attrs: dict, *names: str) -> str:
    for n in names:
        for key, value in attrs.items():
            if key.lower() == n.lower() and value:
                return value[0] if isinstance(value, list) else str(value)
    return ""


def _identity(settings: Settings, user: str, attrs: dict) -> Identity:
    uid = _first(attrs, settings.uid_attribute) if settings.uid_attribute else ""
    uid = (uid or user).strip()
    if not uid:
        raise SSOError("Le service d'authentification n'a pas renvoyé d'identifiant.")
    role_values: list[str] = []
    for name in settings.role_attribute.split(","):
        for key, value in attrs.items():
            if key.lower() == name.strip().lower():
                role_values += value if isinstance(value, list) else [str(value)]
        if role_values:
            break
    name = _first(attrs, "displayName", "name", "cn") or " ".join(
        x for x in (_first(attrs, "givenName", "given_name"), _first(attrs, "sn", "family_name")) if x) or uid
    email = _first(attrs, "mail", "email")
    return Identity(uid=uid, name=name, email=email, role=role_from(role_values), attributes={
        k: v for k, v in attrs.items() if k.lower() in {
            "edupersonaffiliation", "edupersonprimaryaffiliation", "supannetuid", "supannempid",
            "supannetuetape", "supannentiteaffectation", "uid", "mail", "displayname"}})


class CASClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    def service_url(self, pid: str) -> str:
        return f"{self.settings.callback_url}?{urlencode({'req': pid})}"

    def login_url(self, pid: str) -> tuple[str, dict]:
        return f"{self.settings.cas_url}/login?{urlencode({'service': self.service_url(pid)})}", {}

    async def validate(self, pid: str, query: dict, _flow: dict) -> Identity:
        ticket = query.get("ticket", "")
        if not ticket.startswith("ST-"):
            raise SSOError("La connexion universitaire n'a pas abouti. Recommencez depuis EveGPT.")
        url = f"{self.settings.cas_url}/p3/serviceValidate"
        params = {"service": self.service_url(pid), "ticket": ticket}
        try:
            async with httpx.AsyncClient(timeout=15, transport=self.transport) as http:
                resp = await http.get(url, params=params)
        except httpx.HTTPError as exc:
            raise SSOError("Le service d'authentification de l'université ne répond pas.") from exc
        if resp.status_code != 200:
            raise SSOError("Le service d'authentification de l'université a refusé la vérification.")
        root = ElementTree.fromstring(resp.text)
        success = root.find("cas:authenticationSuccess", CAS_NS)
        if success is None:
            failure = root.find("cas:authenticationFailure", CAS_NS)
            code = failure.get("code") if failure is not None else "?"
            log.warning("CAS refused a ticket (%s)", code)
            raise SSOError("Votre connexion a expiré ou n'est pas valable. Recommencez depuis EveGPT.")
        user = (success.findtext("cas:user", default="", namespaces=CAS_NS) or "").strip()
        attrs: dict[str, list[str]] = {}
        node = success.find("cas:attributes", CAS_NS)
        if node is not None:
            for child in node:
                key = child.tag.split("}", 1)[-1]
                attrs.setdefault(key, []).append((child.text or "").strip())
        return _identity(self.settings, user, attrs)


class OIDCClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport
        self._meta: dict | None = None

    async def metadata(self) -> dict:
        if self._meta is None:
            async with httpx.AsyncClient(timeout=15, transport=self.transport) as http:
                resp = await http.get(f"{self.settings.oidc_issuer}/.well-known/openid-configuration")
                resp.raise_for_status()
                self._meta = resp.json()
        return self._meta

    async def login_url_async(self, pid: str) -> tuple[str, dict]:
        meta = await self.metadata()
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        nonce = secrets.token_urlsafe(16)
        params = {"response_type": "code", "client_id": self.settings.oidc_client_id,
                  "redirect_uri": self.settings.callback_url, "scope": self.settings.oidc_scopes,
                  "state": pid, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"}
        return f"{meta['authorization_endpoint']}?{urlencode(params)}", {"verifier": verifier, "nonce": nonce}

    async def validate(self, pid: str, query: dict, flow: dict) -> Identity:
        if query.get("error"):
            raise SSOError("La connexion universitaire a été annulée ou refusée.")
        code = query.get("code", "")
        if not code or not flow.get("verifier"):
            raise SSOError("La connexion universitaire n'a pas abouti. Recommencez depuis EveGPT.")
        meta = await self.metadata()
        try:
            async with httpx.AsyncClient(timeout=15, transport=self.transport) as http:
                tok = await http.post(meta["token_endpoint"], data={
                    "grant_type": "authorization_code", "code": code, "redirect_uri": self.settings.callback_url,
                    "client_id": self.settings.oidc_client_id, "client_secret": self.settings.oidc_client_secret,
                    "code_verifier": flow["verifier"]})
                if tok.status_code != 200:
                    raise SSOError("Le service d'authentification a refusé la connexion.")
                # Claims are read from userinfo, over TLS, with the token just obtained from the
                # token endpoint: no ID-token signature handling needed for identity.
                info = await http.get(meta["userinfo_endpoint"],
                                      headers={"Authorization": f"Bearer {tok.json()['access_token']}"})
                info.raise_for_status()
                claims = info.json()
        except httpx.HTTPError as exc:
            raise SSOError("Le service d'authentification de l'université ne répond pas.") from exc
        # Apereo CAS nests released attributes under "attributes" in some configurations.
        attrs = {**claims, **(claims.get("attributes") or {})}
        user = claims.get("preferred_username") or claims.get("sub") or ""
        return _identity(self.settings, user, attrs)


def make_sso(settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
    return OIDCClient(settings, transport) if settings.auth_provider == "oidc" else CASClient(settings, transport)


async def start(sso, pid: str) -> tuple[str, dict]:
    if isinstance(sso, OIDCClient):
        return await sso.login_url_async(pid)
    return sso.login_url(pid)
