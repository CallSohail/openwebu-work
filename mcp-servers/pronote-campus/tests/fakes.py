"""Simulated university CAS, OIDC server and HYPERPLANNING iCal feed. No real server is contacted."""

from __future__ import annotations

import datetime as dt
import json
import secrets
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx

CAS = "https://cas.univ-evry.fr/cas"
OIDC = "https://cas.univ-evry.fr/cas/oidc"
ICAL_URL = ("https://edt-univ-evry.pronote-campus.net/hp/Telechargements/ical/Edt_DUPONT.ics"
            "?version=2026.0.1.0&idICal=0123456789ABCDEF&param=643d5b312e2e36325d2666683d3126663d31")
PARIS = ZoneInfo("Europe/Paris")


def _ics_time(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def sample_ics(today: dt.date | None = None) -> bytes:
    """A feed in the shape HYPERPLANNING exports: one VEVENT per session, details in DESCRIPTION."""
    today = today or dt.datetime.now(PARIS).date()
    monday = today - dt.timedelta(days=today.weekday())
    rows = [  # (day offset from Monday, start, end, subject, type, teacher, room, status)
        (0, "08:30", "10:30", "Algèbre linéaire", "CM", "MARTIN Paul", "Amphi A", ""),
        (0, "10:45", "12:45", "Algèbre linéaire", "TD", "MARTIN Paul", "IBGBI 1.12", ""),
        (0, "14:00", "17:00", "Programmation Python", "TP", "NGUYEN Linh", "PEL 207", ""),
        (2, "09:00", "11:00", "Statistiques", "CM", "BERNARD Anne", "Amphi B", ""),
        (2, "13:30", "15:30", "Réseaux", "TP", "DIALLO Moussa", "PEL 105", "CANCELLED"),
        (4, "08:30", "12:30", "Statistiques", "Examen", "BERNARD Anne", "Gymnase", ""),
        (7, "08:30", "10:30", "Algèbre linéaire", "CM", "MARTIN Paul", "Amphi A", ""),
        (9, "09:00", "11:00", "Statistiques", "CM", "BERNARD Anne", "Amphi B", ""),
        # today, whatever weekday the tests run on
        (today.weekday(), "18:00", "19:00", "Anglais", "TD", "SMITH Jane", "IBGBI 0.04", ""),
    ]
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Index Education//HYPERPLANNING//FR", "METHOD:PUBLISH"]
    for i, (off, s, e, subj, typ, teacher, room, status) in enumerate(rows):
        day = monday + dt.timedelta(days=off)
        start = dt.datetime.combine(day, dt.time.fromisoformat(s), PARIS)
        end = dt.datetime.combine(day, dt.time.fromisoformat(e), PARIS)
        out += ["BEGIN:VEVENT", f"UID:Cours-{i}-{day.isoformat()}@hyperplanning", f"DTSTAMP:{_ics_time(start)}",
                f"DTSTART:{_ics_time(start)}", f"DTEND:{_ics_time(end)}", f"SUMMARY:{subj} - {typ} - {room}",
                f"LOCATION:{room}",
                f"DESCRIPTION:Matière : {subj}\\nEnseignant : {teacher}\\nPromotion : L2 MIASHS\\n"
                f"Salle : {room}\\nType : {typ}"]
        if status:
            out.append(f"STATUS:{status}")
        out.append("END:VEVENT")
    out.append("END:VCALENDAR")
    return ("\r\n".join(out) + "\r\n").encode()


class University:
    """Plays CAS (protocol 3), its OIDC module and HYPERPLANNING's iCal export."""

    def __init__(self):
        self.tickets: dict[str, tuple[str, str, dict]] = {}  # ticket -> (service, user, attributes)
        self.codes: dict[str, dict] = {}
        self.tokens: dict[str, dict] = {}
        self.ics = sample_ics()
        self.requests: list[str] = []

    # what the person does on the university login page
    def cas_sign_in(self, login_url: str, user="jdupont", **attrs) -> str:
        service = parse_qs(urlparse(login_url).query)["service"][0]
        ticket = "ST-" + secrets.token_hex(8)
        self.tickets[ticket] = (service, user, attrs or {
            "displayName": ["Jeanne DUPONT"], "mail": ["jeanne.dupont@etud.univ-evry.fr"],
            "eduPersonAffiliation": ["student", "member"], "eduPersonPrimaryAffiliation": ["student"]})
        sep = "&" if "?" in service else "?"
        return f"{service}{sep}ticket={ticket}"

    def oidc_sign_in(self, login_url: str, claims: dict | None = None) -> str:
        q = {k: v[0] for k, v in parse_qs(urlparse(login_url).query).items()}
        code = secrets.token_hex(8)
        self.codes[code] = {"q": q, "claims": claims or {
            "sub": "jdupont", "preferred_username": "jdupont", "name": "Jeanne DUPONT",
            "email": "jeanne.dupont@etud.univ-evry.fr", "eduPersonPrimaryAffiliation": "faculty"}}
        return f"{q['redirect_uri']}?code={code}&state={q['state']}"

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url.split("?")[0])
        if url.startswith(f"{CAS}/p3/serviceValidate"):
            q = dict(request.url.params)
            entry = self.tickets.pop(q.get("ticket", ""), None)  # tickets are single use
            if not entry or entry[0] != q.get("service"):
                return httpx.Response(200, text=(
                    "<cas:serviceResponse xmlns:cas='http://www.yale.edu/tp/cas'>"
                    "<cas:authenticationFailure code='INVALID_TICKET'>Ticket inconnu</cas:authenticationFailure>"
                    "</cas:serviceResponse>"))
            attrs = "".join(f"<cas:{k}>{v}</cas:{k}>" for k, vals in entry[2].items() for v in vals)
            return httpx.Response(200, text=(
                "<cas:serviceResponse xmlns:cas='http://www.yale.edu/tp/cas'><cas:authenticationSuccess>"
                f"<cas:user>{entry[1]}</cas:user><cas:attributes>{attrs}</cas:attributes>"
                "</cas:authenticationSuccess></cas:serviceResponse>"))
        if url == f"{OIDC}/.well-known/openid-configuration":
            return httpx.Response(200, json={"issuer": OIDC, "authorization_endpoint": f"{OIDC}/authorize",
                                             "token_endpoint": f"{OIDC}/accessToken",
                                             "userinfo_endpoint": f"{OIDC}/profile"})
        if url == f"{OIDC}/accessToken":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            entry = self.codes.pop(form.get("code", ""), None)
            if not entry or form.get("client_secret") != "s3cret" or form.get("redirect_uri") != entry["q"]["redirect_uri"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            import base64
            import hashlib
            challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
            if challenge.decode() != entry["q"]["code_challenge"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            token = secrets.token_hex(8)
            self.tokens[token] = entry["claims"]
            return httpx.Response(200, json={"access_token": token, "token_type": "Bearer"})
        if url == f"{OIDC}/profile":
            claims = self.tokens.get(request.headers.get("authorization", "").removeprefix("Bearer "))
            return httpx.Response(200, json=claims) if claims else httpx.Response(401)
        if url.startswith("https://edt-univ-evry.pronote-campus.net/hp/Telechargements/ical/"):
            if "idICal=0123456789ABCDEF" not in url:
                return httpx.Response(404)
            return httpx.Response(200, content=self.ics, headers={"content-type": "text/calendar"})
        if url.startswith("https://edt-univ-evry.pronote-campus.net/hp/"):
            return httpx.Response(200, text="<html>Pronote Campus</html>")
        return httpx.Response(599, text=f"unexpected host in test: {url}")

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


def to_json(r: httpx.Response) -> dict:
    return json.loads(r.text)
