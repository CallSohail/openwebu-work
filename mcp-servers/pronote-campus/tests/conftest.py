import os
import sys
import warnings

import httpx
import pytest

sys.path.insert(0, os.path.dirname(__file__))
warnings.filterwarnings("ignore")

BASE = "https://campus-mcp.univ-evry.fr"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in {"SECRET_KEY": "s" * 40, "DATA_DIR": str(tmp_path), "PUBLIC_URL": BASE,
                 "ALLOWED_REDIRECT_URIS": "https://evegpt.univ-evry.fr/oauth/clients/",
                 "CAMPUS_URL": "https://edt-univ-evry.pronote-campus.net/hp/",
                 "CAS_URL": "https://cas.univ-evry.fr/cas"}.items():
        monkeypatch.setenv(k, v)
    return tmp_path


@pytest.fixture
def uni():
    from fakes import University

    return University()


async def _client(uni):
    from campus_mcp.config import Settings
    from campus_mcp.server import build_app

    app = build_app(Settings.from_env(), transport=uni.transport())
    return app


@pytest.fixture
async def http(env, uni):
    app = await _client(uni)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client:
            yield client


@pytest.fixture
async def http_oidc(env, uni, monkeypatch):
    monkeypatch.setenv("AUTH_PROVIDER", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://cas.univ-evry.fr/cas/oidc")
    monkeypatch.setenv("OIDC_CLIENT_ID", "evegpt-campus")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "s3cret")
    app = await _client(uni)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client:
            yield client
