# PRONOTE Campus MCP (HYPERPLANNING)

An MCP server that puts a university's PRONOTE Campus (formerly HYPERPLANNING) timetable into Open WebUI 0.14 chats, through the Connectors tab. It is configured for **Université d'Évry Paris-Saclay** and EveGPT, and any university running HYPERPLANNING behind CAS or OpenID Connect can use it by changing a few settings.

People sign in on the **university's own login page** (CAS), exactly as they do for PRONOTE Campus. Their password never reaches this server or EveGPT.

![The one-time step where a person pastes their PRONOTE Campus iCal link.](screenshots/ical-step-light.png)

## How sign-in works

```
EveGPT → Connectors → turn on "PRONOTE Campus"
   │  OAuth 2.1 (PKCE, dynamic registration, RFC 9728 metadata), detected by Open WebUI
   ▼
campus-mcp /authorize ──302──▶ https://cas.univ-evry.fr/cas/login?service=…/sso/callback?req=…
                                    (the university login page, same as PRONOTE Campus)
   ◀── ticket ST-… ─────────────────┘
campus-mcp validates the ticket (CAS p3/serviceValidate) → name, email, role
   │  first time only: "paste your PRONOTE Campus iCal link" (checked before it is saved)
   ▼
303 back to EveGPT: https://evegpt.univ-evry.fr/oauth/clients/<id>/callback?code=…&state=…
```

After the first time, signing in again goes straight from the CAS page back to EveGPT.

HYPERPLANNING has no OAuth of its own, and its `/hp/` pages themselves send people to CAS (`?p=daCAS`). So this server is the OAuth server EveGPT talks to, and CAS proves who the person is. The timetable comes from the personal iCal link every student and teacher can copy in PRONOTE Campus (Emploi du temps → icône calendrier → *Exporter en iCal*): it is an official export, per person, and needs no extra setup from IT.

## Tools

The same tools for students and teachers; all read-only except disconnect.

| Tool | What it does |
| --- | --- |
| `campus_profile` | Name, role (étudiant, enseignant, personnel), school |
| `campus_timetable` | Classes between two dates (up to 62 days), optional filter by subject, room, teacher or group |
| `campus_today` | Today's classes and the next one |
| `campus_next_class` | Next class matching a word ("Anglais", "TD", "B204") |
| `campus_free_slots` | Free time in a day, with a minimum length |
| `campus_week_summary` | Hours in a week by day, subject and type (CM/TD/TP), cancelled classes left out |
| `campus_refresh` | Fetch the timetable again now (it is cached 10 minutes) |
| `campus_disconnect` | Forget the stored iCal link; the next use asks to reconnect |

Each class has its start, end, subject, type, teachers, rooms, groups, memo and whether it is cancelled, read from HYPERPLANNING's iCal descriptions.

## Install

### 1. Ask the DSI for a CAS service

This is the only thing IT needs to do. Ask them to register this CAS service (protocol 3) on `cas.univ-evry.fr`:

- **Service URL pattern:** `^https://campus-mcp\.univ-evry\.fr/sso/callback\?req=.*`
- **Released attributes:** `displayName`, `mail`, `eduPersonAffiliation` (or `eduPersonPrimaryAffiliation`), and `uid` if the CAS user is not the login.

The server prints its exact service URL when it starts. If they prefer OpenID Connect, ask for an OIDC client with the redirect URI `https://campus-mcp.univ-evry.fr/sso/callback` and the scopes `openid profile email`, then set `AUTH_PROVIDER=oidc`.

### 2. Run the server

```bash
cp .env.example .env
```

Fill in `SECRET_KEY` and check `PUBLIC_URL`, then:

```bash
docker compose up -d --build
```

Put it behind HTTPS (the reverse proxy EveGPT already uses is fine). Without Docker: `pip install .` then `campus-mcp`.

### 3. Add it to EveGPT

Admin Panel → Settings → Integrations → Connectors → **Add Connection** → MCP:

- **URL:** `https://campus-mcp.univ-evry.fr/mcp`
- **Auth:** detected as OAuth 2.1. Click **Register Client**, save.

People then turn the connector on in a chat and are sent to the university login page.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `PUBLIC_URL` | required | Public HTTPS address of this server |
| `SECRET_KEY` | required | At least 32 characters; encrypts stored iCal links |
| `ALLOWED_REDIRECT_URIS` | empty (any) | Prefixes allowed to register, e.g. `https://evegpt.univ-evry.fr/oauth/clients/`. Set it. |
| `AUTH_PROVIDER` | `cas` | `cas` or `oidc` |
| `CAS_URL` | `https://cas.univ-evry.fr/cas` | CAS base URL |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_SCOPES` | | For `oidc` |
| `UID_ATTRIBUTE` | CAS user | Attribute used as the person's identifier |
| `ROLE_ATTRIBUTE` | `eduPersonPrimaryAffiliation,eduPersonAffiliation` | Attributes read for the role |
| `CAMPUS_URL` | `https://edt-univ-evry.pronote-campus.net/hp/` | Linked from the iCal step |
| `SCHOOL_NAME` | `Université d'Évry Paris-Saclay` | Shown on pages |
| `ICAL_ALLOWED_HOSTS` | host of `CAMPUS_URL` | HTTPS hosts iCal links may come from (`*.example.fr` allowed) |
| `ICAL_CACHE_SECONDS` | `600` | Timetable cache |
| `TIMEZONE` | `Europe/Paris` | |
| `ACCESS_TOKEN_TTL`, `REFRESH_TOKEN_TTL` | `3600`, `7776000` | Seconds |
| `DATA_DIR`, `HOST`, `PORT` | `./data`, `0.0.0.0`, `8000` | |

## Security

- Passwords stay on the CAS page. CAS tickets are validated server to server, once, against the exact service URL.
- Each sign-in is bound to the browser that started it (HttpOnly, SameSite cookie), so a link cannot be used to sign someone into another account.
- iCal links are encrypted at rest (Fernet); OAuth tokens are stored only as SHA-256 hashes. Logs never contain iCal links.
- iCal links are only fetched over HTTPS from the allowed hosts, without redirects, with an 8 MB limit and a 20 s timeout. CAS XML is parsed with `defusedxml`.
- Tokens are bound to `https://…/mcp` (RFC 8707) and need the `timetable` scope. Pages use a strict CSP with nonces.

## Tests

```bash
pip install ".[test]"
pytest
```

13 offline tests (12 for the sign-in and tools, 1 for the Service Web check) run EveGPT's OAuth client against a **simulated** CAS, OIDC provider and HYPERPLANNING iCal feed: the whole sign-in, every tool, returning users, teacher roles, forged and reused tickets, another browser, bad iCal links, the OIDC variant, and an XML bomb.

**Honest limit:** this was not run against the real `cas.univ-evry.fr` or PRONOTE Campus (they are reachable only from the university network, and were deliberately not contacted). The CAS protocol, attribute names and iCal format follow Apereo CAS and Index Éducation's documentation. Before opening it to everyone, sign in once with a real account and check the role and a few classes.

## Later: no iCal step at all

HYPERPLANNING's **Service Web** (SOAP, REST since 2025) can find a person by their CAS identifier (`IdentifiantsCASTableauDEtudiants`, `AccederEnseignantParIdentifiant`…) and return their timetable (`IcalEtudiant`, `CoursEtudiantEntre2Dates`…). With it, sign-in would end right after CAS. It must be enabled by the HYPERPLANNING administrator with a service account. To check what the university's instance offers, from inside the network:

```bash
campus-mcp-check-service-web https://edt-univ-evry.pronote-campus.net/hpsw/wsdl/RpcEncoded --user <service-account>
```

It lists the operations this server would need and whether each exists.

## Sources

- [Open WebUI: MCP connectors](https://docs.openwebui.com/features/mcp/)
- [Index Éducation: HYPERPLANNING Service Web](https://www.index-education.com/fr/hyperplanning-info-service-web.php)
- [Apereo CAS protocol 3](https://apereo.github.io/cas/development/protocol/CAS-Protocol-Specification.html)
- Prior art: [jujukingg/edu-mcp](https://github.com/jujukingg/edu-mcp)
