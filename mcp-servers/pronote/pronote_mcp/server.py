"""Entry point: python -m pronote_mcp (or the pronote-mcp command)."""

from __future__ import annotations

import logging
import warnings

import uvicorn
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from urllib.parse import urlparse

from .auth import SCOPE, PronoteOAuthProvider, make_login_routes
from .config import Settings
from .pronote import Sessions
from .store import Store
from .tools import TOOL_ROLES, register_tools

log = logging.getLogger("pronote_mcp")

INSTRUCTIONS = """Pronote is the school's management software (timetable, homework, grades, attendance,
messages, news). These tools act with the connected person's own Pronote account and role.
Call pronote_profile first when the answer depends on who the person is or on the current date.
Dates are AAAA-MM-JJ. Answer in the person's language. Grades use French notation ("14,5").
Never send or reply to a message without showing the exact text and getting a clear yes."""


class RoleFilteredServer(MCPServer):
    """Each person only sees and can call the tools for their Pronote role."""

    store: Store

    def _role(self) -> str | None:
        token = get_access_token()
        account = self.store.get_account(token.subject) if token and token.subject else None
        return account["role"] if account else None

    async def list_tools(self):
        role = self._role()
        tools = await super().list_tools()
        return [t for t in tools if role is None or role in TOOL_ROLES.get(t.name, set())]

    async def call_tool(self, name, arguments, context=None):
        role = self._role()
        if role is not None and role not in TOOL_ROLES.get(name, set()):
            raise ToolError("Cet outil n'est pas disponible pour votre profil Pronote.")
        return await super().call_tool(name, arguments, context)


def build_app(settings: Settings):
    store = Store(settings.data_dir, settings.secret_key)
    sessions = Sessions(store, settings)
    provider = PronoteOAuthProvider(settings, store, sessions)
    auth = AuthSettings(
        issuer_url=settings.public_url,
        resource_server_url=settings.resource_url,
        validate_token_resource=True,
        required_scopes=[SCOPE],
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]),
        revocation_options=RevocationOptions(enabled=True),
    )
    mcp = RoleFilteredServer(
        name="Pronote", title="Pronote", version="1.0.0", instructions=INSTRUCTIONS,
        website_url=settings.pronote_url or None, auth_server_provider=provider, auth=auth,
    )
    mcp.store = store
    register_tools(mcp, sessions, settings)
    make_login_routes(mcp, provider)

    public_host = urlparse(settings.public_url).netloc
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[public_host, "localhost", f"localhost:{settings.port}", "127.0.0.1",
                       f"127.0.0.1:{settings.port}"],
        allowed_origins=[settings.public_url],
    )
    # Stateless: every request carries its bearer token, so any request can be served
    # without a sticky MCP session, and the per-person role is read on each call.
    return mcp.streamable_http_app(stateless_http=True, json_response=True, transport_security=security,
                                   host=settings.host)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    warnings.filterwarnings("ignore", module="pronotepy")
    logging.getLogger("pronotepy").setLevel(logging.WARNING)  # it logs usernames at INFO
    settings = Settings.from_env()
    if not settings.allowed_redirect_uris:
        log.warning("ALLOWED_REDIRECT_URIS is empty: any OAuth client may register. Set it to your Open WebUI "
                    "callback prefix, e.g. https://chat.example.fr/oauth/clients/")
    if not settings.pronote_url:
        log.warning("PRONOTE_URL is empty: only QR-code logins from PRONOTE_ALLOWED_HOSTS will work.")
    app = build_app(settings)
    # One worker on purpose: Pronote sessions and token rotation live in this process.
    uvicorn.run(app, host=settings.host, port=settings.port, proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
