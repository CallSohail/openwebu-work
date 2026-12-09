"""Settings, read once from environment variables. See README.md for each one."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlparse


def _list(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    public_url: str
    pronote_url: str
    secret_key: str
    data_dir: str = "./data"
    allowed_pronote_hosts: list[str] = field(default_factory=list)
    allowed_redirect_uris: list[str] = field(default_factory=list)
    login_methods: list[str] = field(default_factory=lambda: ["qrcode", "password"])
    ent: str | None = None
    enable_writes: bool = False
    access_token_ttl: int = 3600
    refresh_token_ttl: int = 90 * 24 * 3600
    school_name: str = ""
    device_name: str = "Assistant IA (Open WebUI)"
    host: str = "0.0.0.0"
    port: int = 8000

    @property
    def resource_url(self) -> str:
        """The MCP endpoint, which is also the OAuth resource identifier (RFC 8707)."""
        return f"{self.public_url}/mcp"

    @classmethod
    def from_env(cls) -> "Settings":
        public_url = os.environ.get("PUBLIC_URL", "http://localhost:8000").rstrip("/")
        pronote_url = os.environ.get("PRONOTE_URL", "").strip()
        secret = os.environ.get("SECRET_KEY", "")
        if len(secret) < 32:
            raise SystemExit("SECRET_KEY must be set to a random string of at least 32 characters.")
        hosts = _list(os.environ.get("PRONOTE_ALLOWED_HOSTS"))
        if not hosts and pronote_url:
            hosts = [urlparse(pronote_url).hostname or ""]
        ent = os.environ.get("PRONOTE_ENT") or None
        methods = _list(os.environ.get("LOGIN_METHODS")) or (["qrcode", "password"] + (["ent"] if ent else []))
        return cls(
            public_url=public_url,
            pronote_url=pronote_url,
            secret_key=secret,
            data_dir=os.environ.get("DATA_DIR", "./data"),
            allowed_pronote_hosts=[h.lower() for h in hosts if h],
            allowed_redirect_uris=_list(os.environ.get("ALLOWED_REDIRECT_URIS")),
            login_methods=methods,
            ent=ent,
            enable_writes=_bool(os.environ.get("ENABLE_WRITE_TOOLS"), False),
            access_token_ttl=int(os.environ.get("ACCESS_TOKEN_TTL", 3600)),
            refresh_token_ttl=int(os.environ.get("REFRESH_TOKEN_TTL", 90 * 24 * 3600)),
            school_name=os.environ.get("SCHOOL_NAME", ""),
            device_name=os.environ.get("PRONOTE_DEVICE_NAME", "Assistant IA (Open WebUI)"),
            host=os.environ.get("HOST", "0.0.0.0"),
            port=int(os.environ.get("PORT", 8000)),
        )

    def pronote_host_allowed(self, url: str) -> bool:
        """Only talk to the school's own Pronote: stops the server being used to reach other hosts."""
        parsed = urlparse(url)
        if parsed.scheme != "https" and not os.environ.get("PRONOTE_ALLOW_HTTP"):
            return False
        host = (parsed.hostname or "").lower()
        for allowed in self.allowed_pronote_hosts:
            if allowed.startswith("*.") and host.endswith(allowed[1:]):
                return True
            if host == allowed:
                return True
        return False
