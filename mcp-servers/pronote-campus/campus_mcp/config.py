"""Settings, read once from environment variables. See README.md for each one."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlparse


def _list(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


@dataclass
class Settings:
    public_url: str
    secret_key: str
    campus_url: str = "https://edt-univ-evry.pronote-campus.net/hp/"
    school_name: str = "Université d'Évry Paris-Saclay"
    data_dir: str = "./data"
    allowed_redirect_uris: list[str] = field(default_factory=list)
    # Sign-in: "cas" (CAS protocol 3) or "oidc" (OpenID Connect, e.g. CAS's own OIDC module)
    auth_provider: str = "cas"
    cas_url: str = "https://cas.univ-evry.fr/cas"
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_scopes: str = "openid profile email"
    uid_attribute: str = ""  # CAS attribute or OIDC claim to use as the login; empty: CAS user / preferred_username
    role_attribute: str = "eduPersonPrimaryAffiliation,eduPersonAffiliation"
    # Timetable source: the person's own HYPERPLANNING iCal link
    ical_allowed_hosts: list[str] = field(default_factory=list)
    ical_cache_seconds: int = 600
    timezone: str = "Europe/Paris"
    access_token_ttl: int = 3600
    refresh_token_ttl: int = 90 * 24 * 3600
    host: str = "0.0.0.0"
    port: int = 8000

    @property
    def resource_url(self) -> str:
        return f"{self.public_url}/mcp"

    @property
    def callback_url(self) -> str:
        return f"{self.public_url}/sso/callback"

    @classmethod
    def from_env(cls) -> "Settings":
        secret = os.environ.get("SECRET_KEY", "")
        if len(secret) < 32:
            raise SystemExit("SECRET_KEY must be set to a random string of at least 32 characters.")
        campus_url = os.environ.get("CAMPUS_URL", cls.campus_url).strip()
        hosts = _list(os.environ.get("ICAL_ALLOWED_HOSTS")) or [urlparse(campus_url).hostname or ""]
        provider = os.environ.get("AUTH_PROVIDER", "cas").strip().lower()
        if provider not in ("cas", "oidc"):
            raise SystemExit("AUTH_PROVIDER must be 'cas' or 'oidc'.")
        s = cls(
            public_url=os.environ.get("PUBLIC_URL", "http://localhost:8000").rstrip("/"),
            secret_key=secret,
            campus_url=campus_url,
            school_name=os.environ.get("SCHOOL_NAME", cls.school_name),
            data_dir=os.environ.get("DATA_DIR", "./data"),
            allowed_redirect_uris=_list(os.environ.get("ALLOWED_REDIRECT_URIS")),
            auth_provider=provider,
            cas_url=os.environ.get("CAS_URL", cls.cas_url).rstrip("/"),
            oidc_issuer=os.environ.get("OIDC_ISSUER", "").rstrip("/"),
            oidc_client_id=os.environ.get("OIDC_CLIENT_ID", ""),
            oidc_client_secret=os.environ.get("OIDC_CLIENT_SECRET", ""),
            oidc_scopes=os.environ.get("OIDC_SCOPES", cls.oidc_scopes),
            uid_attribute=os.environ.get("UID_ATTRIBUTE", ""),
            role_attribute=os.environ.get("ROLE_ATTRIBUTE", cls.role_attribute),
            ical_allowed_hosts=[h.lower() for h in hosts if h],
            ical_cache_seconds=int(os.environ.get("ICAL_CACHE_SECONDS", 600)),
            timezone=os.environ.get("TIMEZONE", "Europe/Paris"),
            access_token_ttl=int(os.environ.get("ACCESS_TOKEN_TTL", 3600)),
            refresh_token_ttl=int(os.environ.get("REFRESH_TOKEN_TTL", 90 * 24 * 3600)),
            host=os.environ.get("HOST", "0.0.0.0"),
            port=int(os.environ.get("PORT", 8000)),
        )
        if provider == "oidc" and not (s.oidc_issuer and s.oidc_client_id and s.oidc_client_secret):
            raise SystemExit("AUTH_PROVIDER=oidc needs OIDC_ISSUER, OIDC_CLIENT_ID and OIDC_CLIENT_SECRET.")
        return s

    def ical_host_allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme != "https":
            return False
        host = (parsed.hostname or "").lower()
        return any(host == h or (h.startswith("*.") and host.endswith(h[1:])) for h in self.ical_allowed_hosts)
