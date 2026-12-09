import json

import pytest
import zxingcpp

from pronote_mcp import pronote
from pronote_mcp.config import Settings
from pronote_mcp.qrcode import QRDecodeError, decode_qr


@pytest.fixture
def settings(env):
    return Settings.from_env()


def qr_png(payload: str) -> bytes:
    import io

    from PIL import Image

    image = memoryview(zxingcpp.create_barcode(payload, zxingcpp.BarcodeFormat.QRCode).to_image(scale=6))
    height, width = image.shape
    buf = io.BytesIO()
    Image.frombytes("L", (width, height), image.tobytes()).save(buf, "PNG")
    return buf.getvalue()


def test_qr_decode_reads_a_pronote_code():
    payload = {"url": "https://demo.index-education.net/pronote/mobile.eleve.html", "login": "AB", "jeton": "CD"}
    assert decode_qr(qr_png(json.dumps(payload))) == payload


def test_qr_decode_refuses_other_codes():
    with pytest.raises(QRDecodeError):
        decode_qr(qr_png("https://example.com"))
    with pytest.raises(QRDecodeError):
        decode_qr(b"not an image")


def test_host_allowlist(settings, monkeypatch):
    assert settings.pronote_host_allowed("https://demo.index-education.net/pronote/eleve.html")
    assert not settings.pronote_host_allowed("https://evil.example/pronote/eleve.html")
    assert not settings.pronote_host_allowed("http://demo.index-education.net/pronote/eleve.html")
    settings.allowed_pronote_hosts = ["*.index-education.net"]
    assert settings.pronote_host_allowed("https://0910000x.index-education.net/pronote/")


def test_roles_and_urls():
    assert pronote.role_from_url("https://x/pronote/mobile.parent.html") == "parent"
    assert pronote.role_from_url("https://x/pronote/professeur.html?login=true") == "teacher"
    with pytest.raises(pronote.LoginFailed):
        pronote.role_from_url("https://x/pronote/entreprise.html")
    assert pronote.space_url("https://x/pronote/", "eleve") == "https://x/pronote/eleve.html"
    assert pronote.space_url("https://x/pronote/parent.html", "viescolaire") == "https://x/pronote/viescolaire.html"


def test_qr_login_refuses_foreign_pronote(settings):
    qr = {"url": "https://evil.example/pronote/mobile.eleve.html", "login": "AA", "jeton": "BB"}
    with pytest.raises(pronote.LoginFailed, match="établissement"):
        pronote.login_qrcode(settings, qr, "1234")
    with pytest.raises(pronote.LoginFailed, match="4 chiffres"):
        pronote.login_qrcode(settings, {**qr, "url": "https://demo.index-education.net/pronote/mobile.eleve.html"}, "12")


def test_wrong_pin_gives_a_clear_message(settings):
    qr = {"url": "https://demo.index-education.net/pronote/mobile.eleve.html", "login": "00" * 16, "jeton": "00" * 16}
    with pytest.raises(pronote.LoginFailed, match="4 chiffres|code"):
        pronote.login_qrcode(settings, qr, "1234")


def test_lost_token_means_reconnect(env):
    from pronote_mcp.store import Store

    settings = Settings.from_env()
    store = Store(settings.data_dir, settings.secret_key)
    sessions = pronote.Sessions(store, settings)
    store.save_account("sub", "student", "X", "https://demo.index-education.net/pronote/eleve.html",
                       {"pronote_url": "https://127.0.0.1:1/pronote/mobile.eleve.html", "username": "u",
                        "password": "t", "client_identifier": "c", "uuid": "u"})
    with pytest.raises(pronote.NotConnected):
        sessions.run("sub", lambda c: None)
    assert store.get_account("sub") is None
