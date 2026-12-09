"""Pronote logins and live sessions, on top of pronotepy.

Every login ends with a Pronote *mobile token* (the one the official Pronote app
uses), never a stored password:

- QR code: the person signs in on their school's own Pronote page (with the ENT,
  EduConnect or a Pronote password, whatever the school uses), shows the
  "application mobile" QR code and gives it to us with the 4-digit code they chose.
- Password / ENT: we sign in once, ask Pronote for a QR code ourselves, and
  exchange it for a mobile token straight away. The password is then dropped.

Pronote replaces the mobile token at every login, so the new one is saved after
each call; a lost token means the person has to connect again.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import threading
import time
import uuid as uuidlib
from dataclasses import dataclass
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse

import pronotepy
import pronotepy.ent

from .config import Settings
from .store import Store

log = logging.getLogger("pronote_mcp.pronote")
T = TypeVar("T")

ROLES = {
    "eleve": "student",
    "parent": "parent",
    "professeur": "teacher",
    "viescolaire": "staff",
}
class StaffClient(pronotepy.VieScolaireClient, pronotepy.Client):
    """School life staff (vie scolaire): class lists, plus the timetable, messaging and news
    methods of the general client, which the vie scolaire space also answers."""


ROLE_LABELS = {"student": "Élève", "parent": "Parent", "teacher": "Professeur", "staff": "Vie scolaire"}
CLIENT_CLASSES: dict[str, type[pronotepy.ClientBase]] = {
    "student": pronotepy.Client,
    "parent": pronotepy.ParentClient,
    "teacher": pronotepy.Client,  # timetable, messages and news work in the teacher space
    "staff": StaffClient,
}
IDLE_SECONDS = 20 * 60


class LoginFailed(Exception):
    """A message that can be shown to the person on the login page."""


class NotConnected(Exception):
    """The Pronote account behind a token is gone: the person must connect again."""


def role_from_url(url: str) -> str:
    page = urlparse(url).path.rstrip("/").split("/")[-1]
    page = page.removeprefix("mobile.").removesuffix(".html")
    if page not in ROLES:
        raise LoginFailed(
            "Cet espace Pronote n'est pas pris en charge. Espaces pris en charge : élève, parent, professeur, vie scolaire."
        )
    return ROLES[page]


def space_url(base: str, space: str) -> str:
    """https://x.index-education.net/pronote/ + 'eleve' -> .../pronote/eleve.html"""
    parsed = urlparse(base)
    path = parsed.path
    if path.endswith(".html"):
        path = path.rsplit("/", 1)[0]
    path = path.rstrip("/") + f"/{space}.html"
    return parsed._replace(path=path, query="", fragment="").geturl()


def subject_for(url: str, role: str, username: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return hashlib.sha256(f"{host}|{role}|{username.lower()}".encode()).hexdigest()[:40]


@dataclass
class LoginResult:
    subject: str
    role: str
    name: str
    pronote_url: str
    client: pronotepy.ClientBase
    creds: dict | None  # None: the server did not give a mobile token (e.g. the demo server)


def _creds(client: pronotepy.ClientBase, account_pin: str | None) -> dict:
    creds = client.export_credentials()
    if account_pin:
        creds["account_pin"] = account_pin  # Pronote can ask for it again on a later login
    return creds


def _finish(client: pronotepy.ClientBase, role: str, account_pin: str | None, token: bool) -> LoginResult:
    if not client.logged_in:
        raise LoginFailed("Pronote a refusé la connexion.")
    creds = _creds(client, account_pin) if token else None
    username = creds["username"] if creds else client.username
    return LoginResult(
        subject=subject_for(client.pronote_url, role, username),
        role=role,
        name=client.info.name,
        pronote_url=client.pronote_url,
        client=client,
        creds=creds,
    )


def _pronote_error(exc: Exception) -> LoginFailed:
    if isinstance(exc, LoginFailed):
        return exc
    if isinstance(exc, pronotepy.QRCodeDecryptError):
        return LoginFailed("Le code à 4 chiffres ne correspond pas à ce QR code.")
    if isinstance(exc, pronotepy.MFAError):
        return LoginFailed("Ce compte utilise la double authentification : indiquez votre code PIN Pronote.")
    if isinstance(exc, pronotepy.ENTLoginError):
        return LoginFailed("L'ENT a refusé l'identifiant ou le mot de passe.")
    if isinstance(exc, pronotepy.CryptoError):
        return LoginFailed("Connexion refusée : identifiants incorrects, ou QR code expiré (il ne vaut que 10 minutes).")
    log.warning("Pronote login error: %r", exc)
    return LoginFailed("Pronote n'a pas pu être joint ou a refusé la connexion. Réessayez dans un instant.")


def login_qrcode(settings: Settings, qr: dict, pin: str, account_pin: str | None = None) -> LoginResult:
    if not isinstance(qr, dict) or not all(k in qr for k in ("url", "login", "jeton")):
        raise LoginFailed("Ce QR code n'est pas un QR code de connexion Pronote.")
    if not settings.pronote_host_allowed(qr["url"]):
        raise LoginFailed("Ce QR code vient d'un Pronote qui n'est pas celui de l'établissement.")
    if not (pin.isdigit() and len(pin) == 4):
        raise LoginFailed("Le code de confirmation doit faire 4 chiffres.")
    role = role_from_url(qr["url"])
    try:
        client = CLIENT_CLASSES[role].qrcode_login(
            qr, pin, uuid=str(uuidlib.uuid4()), account_pin=account_pin or None, device_name=settings.device_name
        )
    except Exception as exc:  # noqa: BLE001 - every failure becomes a readable message
        raise _pronote_error(exc) from exc
    return _finish(client, role, account_pin, token=True)


def login_password(settings: Settings, space: str, username: str, password: str,
                   account_pin: str | None = None, use_ent: bool = False) -> LoginResult:
    if space not in ROLES:
        raise LoginFailed("Choisissez votre espace Pronote.")
    if not username or not password:
        raise LoginFailed("Indiquez votre identifiant et votre mot de passe.")
    url = space_url(settings.pronote_url, space)
    if not settings.pronote_host_allowed(url):
        raise LoginFailed("L'adresse Pronote de l'établissement n'est pas configurée.")
    role = ROLES[space]
    cls = CLIENT_CLASSES[role]
    ent = None
    if use_ent:
        ent = getattr(pronotepy.ent, settings.ent or "", None)
        if not callable(ent):
            raise LoginFailed("La connexion par l'ENT n'est pas configurée.")
        url += "?login=true"
    try:
        client = cls(url, username, password, ent=ent, account_pin=account_pin or None,
                     device_name=settings.device_name)
    except Exception as exc:  # noqa: BLE001
        raise _pronote_error(exc) from exc
    if not client.logged_in:
        raise LoginFailed("Identifiant ou mot de passe incorrect.")

    # Swap the password for a mobile token, as the Pronote app does.
    pin = f"{secrets.randbelow(10000):04d}"
    try:
        qr = client.request_qr_code_data(pin)
        token_client = cls.qrcode_login(qr, pin, uuid=str(uuidlib.uuid4()), account_pin=account_pin or None,
                                        device_name=settings.device_name)
        return _finish(token_client, role, account_pin, token=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("No mobile token from %s (%r); keeping a session-only login.", urlparse(url).hostname, exc)
        return _finish(client, role, account_pin, token=False)


class Sessions:
    """Live pronotepy clients, one per account, each used by one thread at a time."""

    def __init__(self, store: Store, settings: Settings):
        self.store = store
        self.settings = settings
        self._clients: dict[str, tuple[pronotepy.ClientBase, float]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock(self, subject: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(subject, threading.Lock())

    def remember(self, result: LoginResult) -> None:
        self.store.save_account(result.subject, result.role, result.name, result.pronote_url, result.creds)
        with self._lock(result.subject):
            self._clients[result.subject] = (result.client, time.time())

    def has_session(self, subject: str) -> bool:
        return subject in self._clients

    def forget(self, subject: str) -> None:
        with self._lock(subject):
            self._clients.pop(subject, None)
        self.store.delete_account(subject)

    def _login_from_store(self, subject: str) -> pronotepy.ClientBase:
        account = self.store.get_account(subject)
        if not account or not account["creds"]:
            raise NotConnected()
        creds = dict(account["creds"])
        account_pin = creds.pop("account_pin", None)
        cls = CLIENT_CLASSES[account["role"]]
        try:
            client = cls.token_login(**creds, account_pin=account_pin, device_name=self.settings.device_name)
        except Exception as exc:  # noqa: BLE001
            # Usually the token was revoked in Pronote, or used elsewhere: start again.
            log.warning("Token login failed for an account (%r); the person must reconnect.", exc)
            self.store.delete_account(subject)
            raise NotConnected() from exc
        self._save_token(subject, client, account_pin)
        return client

    def _save_token(self, subject: str, client: pronotepy.ClientBase, account_pin: str | None) -> None:
        if client.login_mode in ("token", "qr_code"):
            creds = _creds(client, account_pin)
            self.store.update_creds(subject, creds)

    def run(self, subject: str, fn: Callable[[Any], T]) -> T:
        """Run fn(client) for this account, signing in again with the stored token if needed."""
        with self._lock(subject):
            account = self.store.get_account(subject)
            if not account:
                self._clients.pop(subject, None)
                raise NotConnected()
            creds = account["creds"] or {}
            entry = self._clients.get(subject)
            # A session-only login (no mobile token) has nothing to sign in again with: keep it.
            fresh = entry and (not creds or time.time() - entry[1] < IDLE_SECONDS)
            client = entry[0] if fresh else self._login_from_store(subject)
            pin = creds
            before = client.password
            try:
                result = fn(client)
            except pronotepy.ExpiredObject:
                client = self._login_from_store(subject)
                before = client.password
                result = fn(client)
            except pronotepy.PronoteAPIError:
                # Pronote expires the whole session after some refused requests ("La page a
                # expiré"): start a fresh one so the next call works, then report the error.
                try:
                    client.refresh()
                except Exception:  # noqa: BLE001
                    log.warning("Could not refresh a Pronote session after an error.")
                raise
            finally:
                self._clients[subject] = (client, time.time())
            if client.password != before:  # pronotepy re-logged in and Pronote rotated the token
                self._save_token(subject, client, pin.get("account_pin"))
            return result

    def prune(self) -> None:
        now = time.time()
        for subject, (client, used) in list(self._clients.items()):
            if now - used > IDLE_SECONDS and client.login_mode in ("token", "qr_code"):
                with self._lock(subject):
                    self._clients.pop(subject, None)
