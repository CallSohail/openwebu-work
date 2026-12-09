"""SQLite storage.

What is kept, and how:
- OAuth clients that Open WebUI registered (RFC 7591).
- Pending authorization requests and authorization codes (minutes).
- Access and refresh tokens, stored only as SHA-256 hashes.
- One row per Pronote account: role, display name and the Pronote *mobile token*
  (never a password), encrypted with a key derived from SECRET_KEY.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import threading
import time
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (client_id TEXT PRIMARY KEY, info TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, client_id TEXT NOT NULL, params TEXT NOT NULL,
    created REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS codes (code TEXT PRIMARY KEY, data TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tokens (hash TEXT PRIMARY KEY, kind TEXT NOT NULL, client_id TEXT NOT NULL,
    subject TEXT NOT NULL, scopes TEXT NOT NULL, resource TEXT, expires REAL, pair TEXT);
CREATE INDEX IF NOT EXISTS tokens_subject ON tokens(subject);
CREATE TABLE IF NOT EXISTS accounts (subject TEXT PRIMARY KEY, role TEXT NOT NULL, name TEXT NOT NULL,
    pronote_url TEXT NOT NULL, creds TEXT, updated REAL NOT NULL);
"""


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, data_dir: str, secret_key: str):
        os.makedirs(data_dir, exist_ok=True)
        self._db = sqlite3.connect(os.path.join(data_dir, "pronote_mcp.sqlite3"), check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()
        key = hashlib.sha256(b"pronote-mcp/v1/" + secret_key.encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(key))

    def _exec(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock:
            cur = self._db.execute(sql, args)
            rows = cur.fetchall()
            self._db.commit()
            return rows

    # --- OAuth clients ---------------------------------------------------------
    def save_client(self, client_id: str, info: dict) -> None:
        self._exec("INSERT OR REPLACE INTO clients VALUES (?,?,?)", (client_id, json.dumps(info), time.time()))

    def get_client(self, client_id: str) -> dict | None:
        rows = self._exec("SELECT info FROM clients WHERE client_id=?", (client_id,))
        return json.loads(rows[0][0]) if rows else None

    # --- Pending authorizations (the login page) --------------------------------
    PENDING_TTL = 15 * 60

    def save_pending(self, pid: str, client_id: str, params: dict) -> None:
        self._exec("DELETE FROM pending WHERE created < ?", (time.time() - self.PENDING_TTL,))
        self._exec("INSERT INTO pending VALUES (?,?,?,?,0)", (pid, client_id, json.dumps(params), time.time()))

    def get_pending(self, pid: str) -> dict | None:
        rows = self._exec("SELECT client_id, params, created, attempts FROM pending WHERE id=?", (pid,))
        if not rows or rows[0][2] < time.time() - self.PENDING_TTL:
            return None
        return {"client_id": rows[0][0], "params": json.loads(rows[0][1]), "attempts": rows[0][3]}

    def count_attempt(self, pid: str) -> int:
        self._exec("UPDATE pending SET attempts = attempts + 1 WHERE id=?", (pid,))
        rows = self._exec("SELECT attempts FROM pending WHERE id=?", (pid,))
        return rows[0][0] if rows else 999

    def delete_pending(self, pid: str) -> None:
        self._exec("DELETE FROM pending WHERE id=?", (pid,))

    # --- Authorization codes -----------------------------------------------------
    def save_code(self, code: str, data: dict, expires: float) -> None:
        self._exec("DELETE FROM codes WHERE expires < ?", (time.time(),))
        self._exec("INSERT INTO codes VALUES (?,?,?)", (token_hash(code), json.dumps(data), expires))

    def get_code(self, code: str) -> dict | None:
        rows = self._exec("SELECT data, expires FROM codes WHERE code=?", (token_hash(code),))
        if not rows or rows[0][1] < time.time():
            return None
        return json.loads(rows[0][0])

    def delete_code(self, code: str) -> None:
        self._exec("DELETE FROM codes WHERE code=?", (token_hash(code),))

    # --- Tokens ------------------------------------------------------------------
    def save_token(self, token: str, kind: str, client_id: str, subject: str, scopes: list[str],
                   resource: str | None, expires: float | None, pair: str | None) -> None:
        self._exec("INSERT INTO tokens VALUES (?,?,?,?,?,?,?,?)",
                   (token_hash(token), kind, client_id, subject, " ".join(scopes), resource, expires,
                    token_hash(pair) if pair else None))

    def get_token(self, token: str, kind: str) -> dict | None:
        rows = self._exec("SELECT client_id, subject, scopes, resource, expires, pair FROM tokens WHERE hash=? AND kind=?",
                          (token_hash(token), kind))
        if not rows:
            return None
        client_id, subject, scopes, resource, expires, pair = rows[0]
        if expires is not None and expires < time.time():
            return None
        return {"client_id": client_id, "subject": subject, "scopes": scopes.split(), "resource": resource,
                "expires": expires, "pair": pair}

    def delete_token_and_pair(self, token: str) -> None:
        h = token_hash(token)
        rows = self._exec("SELECT pair FROM tokens WHERE hash=?", (h,))
        self._exec("DELETE FROM tokens WHERE hash=? OR pair=?", (h, h))
        if rows and rows[0][0]:
            self._exec("DELETE FROM tokens WHERE hash=? OR pair=?", (rows[0][0], rows[0][0]))

    def delete_tokens_for_subject(self, subject: str) -> None:
        self._exec("DELETE FROM tokens WHERE subject=?", (subject,))

    def purge_expired(self) -> None:
        self._exec("DELETE FROM tokens WHERE expires IS NOT NULL AND expires < ?", (time.time(),))

    # --- Pronote accounts ----------------------------------------------------------
    def save_account(self, subject: str, role: str, name: str, pronote_url: str, creds: dict | None) -> None:
        enc = self._fernet.encrypt(json.dumps(creds).encode()).decode() if creds else None
        self._exec("INSERT OR REPLACE INTO accounts VALUES (?,?,?,?,?,?)",
                   (subject, role, name, pronote_url, enc, time.time()))

    def update_creds(self, subject: str, creds: dict) -> None:
        enc = self._fernet.encrypt(json.dumps(creds).encode()).decode()
        self._exec("UPDATE accounts SET creds=?, updated=? WHERE subject=?", (enc, time.time(), subject))

    def get_account(self, subject: str) -> dict[str, Any] | None:
        rows = self._exec("SELECT role, name, pronote_url, creds FROM accounts WHERE subject=?", (subject,))
        if not rows:
            return None
        role, name, url, enc = rows[0]
        creds = None
        if enc:
            try:
                creds = json.loads(self._fernet.decrypt(enc.encode()))
            except InvalidToken:  # SECRET_KEY changed: the person signs in again
                creds = None
        return {"subject": subject, "role": role, "name": name, "pronote_url": url, "creds": creds}

    def delete_account(self, subject: str) -> None:
        self._exec("DELETE FROM accounts WHERE subject=?", (subject,))
        self.delete_tokens_for_subject(subject)
