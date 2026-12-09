import datetime as dt
import os
import sys
import types
import warnings

import httpx
import pytest

sys.path.insert(0, os.path.dirname(__file__))
warnings.filterwarnings("ignore")

BASE = "https://mcp.example.fr"


class FakeClient:
    """Stands in for a pronotepy client; changes its token on every login, like Pronote."""

    def __init__(self, url="https://demo.index-education.net/pronote/mobile.eleve.html", username="jdupont"):
        self.pronote_url = url
        self.username = username
        self.password = "token-1"
        self.login_mode = "token"
        self.logged_in = True
        self.info = types.SimpleNamespace(name="DUPONT Jeanne", establishment="Lycée Test", class_name="2nde B")
        self.periods = []
        self.calls = 0

    def export_credentials(self):
        return {"pronote_url": self.pronote_url, "username": self.username, "password": self.password,
                "client_identifier": "abc", "uuid": "u-1"}

    def lessons(self, a, b):
        self.calls += 1
        self.password = f"token-{self.calls + 1}"  # pronotepy re-logged in: Pronote rotated the token
        return []

    def refresh(self):
        pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "s" * 40)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_URL", BASE)
    monkeypatch.setenv("PRONOTE_URL", "https://demo.index-education.net/pronote/")
    monkeypatch.setenv("ALLOWED_REDIRECT_URIS", "https://chat.example.fr/oauth/clients/")
    return tmp_path


@pytest.fixture
async def http(env):
    from pronote_mcp.config import Settings
    from pronote_mcp.server import build_app

    app = build_app(Settings.from_env())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client:
            yield client


@pytest.fixture
def fake_login(monkeypatch):
    """Replace the network login with a fake student (or any role) account."""
    from pronote_mcp import pronote

    made = {}

    def login_password(settings, space, username, password, account_pin=None, use_ent=False):
        if password != "right":
            raise pronote.LoginFailed("Identifiant ou mot de passe incorrect.")
        role = pronote.ROLES[space]
        client = FakeClient(url=f"https://demo.index-education.net/pronote/mobile.{space}.html", username=username)
        made["client"] = client
        return pronote._finish(client, role, account_pin, token=True)

    monkeypatch.setattr(pronote, "login_password", login_password)
    return made


@pytest.fixture
def today():
    return dt.date.today()
