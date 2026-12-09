"""Entry point: python -m campus_mcp (or the campus-mcp command)."""

from __future__ import annotations

import logging
from urllib.parse import urlparse

import httpx
import uvicorn
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from .auth import SCOPE, CampusOAuthProvider, make_routes
from .config import Settings
from .sso import make_sso
from .store import Store
from .timetable import Timetables
from .tools import register_tools

log = logging.getLogger("campus_mcp")

INSTRUCTIONS = """These tools read the connected person's own university timetable from PRONOTE Campus
(HYPERPLANNING) at Université d'Évry Paris-Saclay. Times are Europe/Paris. Call campus_profile first when
the answer depends on today's date. Dates are AAAA-MM-JJ. Answer in the person's language. Never invent
classes: if a tool returns nothing, say so."""


def build_app(settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
    """transport: for tests only (fake CAS and HYPERPLANNING)."""
    store = Store(settings.data_dir, settings.secret_key)
    timetables = Timetables(settings, transport)
    sso = make_sso(settings, transport)
    provider = CampusOAuthProvider(settings, store)
    auth = AuthSettings(
        issuer_url=settings.public_url, resource_server_url=settings.resource_url, validate_token_resource=True,
        required_scopes=[SCOPE],
        client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=[SCOPE],
                                                              default_scopes=[SCOPE]),
        revocation_options=RevocationOptions(enabled=True),
    )
    mcp = MCPServer(name="PRONOTE Campus", title="PRONOTE Campus (emploi du temps)", version="1.0.0",
                    instructions=INSTRUCTIONS, website_url=settings.campus_url,
                    auth_server_provider=provider, auth=auth)
    register_tools(mcp, store, timetables, settings)
    make_routes(mcp, provider, sso, timetables)
    host = urlparse(settings.public_url).netloc
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[host, "localhost", f"localhost:{settings.port}", "127.0.0.1", f"127.0.0.1:{settings.port}"],
        allowed_origins=[settings.public_url])
    return mcp.streamable_http_app(stateless_http=True, json_response=True, transport_security=security,
                                   host=settings.host)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs full URLs, which contain iCal keys
    settings = Settings.from_env()
    if not settings.allowed_redirect_uris:
        log.warning("ALLOWED_REDIRECT_URIS is empty: any OAuth client may register. Set it to "
                    "https://evegpt.univ-evry.fr/oauth/clients/")
    log.info("Sign-in: %s at %s; register this CAS service URL: %s*", settings.auth_provider.upper(),
             settings.cas_url if settings.auth_provider == "cas" else settings.oidc_issuer, settings.callback_url)
    uvicorn.run(build_app(settings), host=settings.host, port=settings.port, proxy_headers=True,
                forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
