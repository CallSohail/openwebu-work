# Pronote MCP server for Open WebUI

An MCP server that lets the assistant in Open WebUI read a person's Pronote: timetable, homework, grades, skills, attendance, report cards, messages, news and canteen menus. It works for students, parents, teachers and school-life staff, and each person only sees the tools their Pronote role allows.

It plugs into Open WebUI 0.14's **Connectors** as an MCP server with **OAuth 2.1**. When someone turns the connector on, Open WebUI sends them to this server's sign-in page, they connect their Pronote account, and they come back to the chat already signed in. Open WebUI never sees a Pronote password, and neither does this server when the QR-code method is used.

| Sign in with Pronote's QR code | Or with a Pronote password |
| --- | --- |
| ![The sign-in page: open Pronote, paste the QR code screenshot, type the 4-digit code.](screenshots/login-light.png) | ![The password tab: space, username, password.](screenshots/login-password.png) |

Tested with Open WebUI 0.14.0's own OAuth client code and against Index Éducation's public Pronote demo (2026 version) for all four roles. See [Tests](#tests).

> **Before you deploy.** Pronote has no public API. This server uses [pronotepy](https://github.com/bain3/pronotepy), the open-source library that speaks the same protocol as the official Pronote app, the same way apps such as Papillon do. It is not made or endorsed by Index Éducation. Pronote holds personal data about minors, so get your DSI's and DPO's agreement first (GDPR register entry, hosting in the EU, retention). The server stores no grades or messages, only an encrypted Pronote app token per account.

## How sign-in works

![Pronote MCP architecture](diagrams/architecture.svg)

Pronote has no OAuth, so this server is the OAuth authorization server Open WebUI talks to (RFC 8414 metadata, RFC 7591 dynamic client registration, PKCE S256, RFC 8707 resource, refresh tokens, revocation). The Pronote step happens on its `/login` page:

1. In a chat, the person turns on the Pronote connector. Open WebUI opens this server's sign-in page.
2. **Via Pronote (recommended).** They click *Ouvrir Pronote*, sign in on the school's own Pronote page the usual way (ENT, ÉduConnect or Pronote password), click the QR-code icon for the mobile app and choose a 4-digit code. They paste a screenshot of the QR code (Ctrl+V), drop it, or pick the file, then type the 4-digit code. This is the same pairing the official Pronote app uses.
3. **Or with a password** (Pronote account or, if configured, the ENT). The password is used once to create an app token, then forgotten.
4. The server keeps that Pronote app token, encrypted, and sends the person back to Open WebUI with an authorization code. Open WebUI gets an access token and a refresh token, and stores them for that person.

Pronote replaces the app token at every login. The server saves each new one, so a session lasts until the person disconnects, the token is revoked in Pronote (*Mon compte → Sécurité → Appareils*) or the refresh token expires (90 days by default). If a token stops working, the next tool call returns 401 and Open WebUI asks the person to connect again.

## What each role can do

| Tool | Student | Parent | Teacher | Vie scolaire |
| --- | :-: | :-: | :-: | :-: |
| `pronote_profile`: who is connected, class, children, periods | ✓ | ✓ | ✓ (+ classes, subjects) | ✓ (+ classes) |
| `pronote_timetable`: timetable, changes, cancelled lessons, *cahier de textes* | ✓ | ✓ | ✓ own timetable | ✓ |
| `pronote_discussions`, `pronote_read_discussion`: messaging | ✓ | ✓ | ✓ | ✓ |
| `pronote_homework`: homework with files and done status | ✓ | ✓ | | |
| `pronote_grades`: grades, class averages, subject and overall averages | ✓ | ✓ | | |
| `pronote_evaluations`: skills (compétences) | ✓ | ✓ | | |
| `pronote_attendance`: absences, late arrivals, punishments | ✓ | ✓ | | |
| `pronote_report_card`: report card comments | ✓ | ✓ | | |
| `pronote_teachers`: teaching staff and subjects | ✓ | ✓ | | |
| `pronote_news`: news and surveys | ✓ | ✓ | | |
| `pronote_canteen_menu`: canteen menus | ✓ | ✓ | | |
| `pronote_class_students`: a class list | | | | ✓ |
| `pronote_disconnect`: forget this account | ✓ | ✓ | ✓ | ✓ |

Parents with several children name the child (`child="Manon"`); without a name the first child is used, and every answer says which child it is about and lists the others.

With `ENABLE_WRITE_TOOLS=true` the server also offers `pronote_recipients`, `pronote_send_message` and `pronote_reply_discussion` (everyone) and `pronote_set_homework_done` (students). Their descriptions tell the model to show the exact text and get a clear yes first, and Open WebUI shows them as tools that change something. They are off by default.

### Not available

- **Teachers:** entering grades, filling in the *cahier de textes*, taking attendance, class gradebooks. No open-source Pronote library supports the teacher space beyond timetable and messaging, and these would need reverse-engineering Pronote's teacher protocol. News also fails in the teacher and vie scolaire spaces (Pronote expires the session), so it is limited to students and parents.
- **Other spaces** (accompagnant, entreprise, académie) are refused at sign-in.
- The ENT itself (mail, documents) is not reached; only Pronote.

## Install

Requirements: Python 3.11+ or Docker, an HTTPS address for the server (Open WebUI and the OAuth flow need it), and network access from the server to the school's Pronote.

```bash
cp .env.example .env
```

Fill in `.env` (below), then:

```bash
docker compose up -d --build
```

Put an HTTPS reverse proxy (nginx, Traefik, Caddy) in front of port 8000, for example `https://pronote-mcp.univ-exemple.fr`. Without Docker: `pip install .` then `pronote-mcp`.

Run **one** process. Live Pronote sessions and token rotation are kept in that process; two workers would race and invalidate each other's tokens.

| Variable | Required | What it does |
| --- | --- | --- |
| `PUBLIC_URL` | yes | Public HTTPS address of this server. Open WebUI connects to `PUBLIC_URL/mcp`. |
| `PRONOTE_URL` | yes | The school's Pronote, e.g. `https://0910000x.index-education.net/pronote/`. Used for the *Ouvrir Pronote* button and password logins. |
| `SECRET_KEY` | yes | 32+ random characters. Encrypts stored Pronote tokens. Changing it disconnects everyone. |
| `ALLOWED_REDIRECT_URIS` | strongly advised | Only clients whose callback starts with this may register, e.g. `https://chat.univ-exemple.fr/oauth/clients/`. Empty means any client may (logged as a warning). |
| `PRONOTE_ALLOWED_HOSTS` | no | Pronote hosts the server will talk to. Defaults to `PRONOTE_URL`'s host. `*.index-education.net` is accepted for several schools. QR codes from any other host are refused. |
| `SCHOOL_NAME` | no | Shown on the sign-in page. |
| `LOGIN_METHODS` | no | `qrcode,password` by default. Add `ent` with `PRONOTE_ENT`; remove `password` to allow QR codes only. |
| `PRONOTE_ENT` | no | A pronotepy ENT function for ENT-password logins, e.g. `ile_de_france`, `ent_essonne`, `monbureaunumerique`, `ac_rennes` (43 available; see `pronotepy.ent`). The QR-code method works with any ENT without this. |
| `ENABLE_WRITE_TOOLS` | no | `true` adds sending/replying to messages and marking homework done. Default `false`. |
| `ACCESS_TOKEN_TTL`, `REFRESH_TOKEN_TTL` | no | Seconds; 1 hour and 90 days by default. |
| `DATA_DIR` | no | Where the SQLite database lives (`/data` in Docker). Back it up with the `.env`. |

## Connect it in Open WebUI (0.14)

1. **Admin Panel → Settings → Integrations → Connectors → Add Connection**, type **MCP**.
2. URL: `https://pronote-mcp.univ-exemple.fr/mcp`. Open WebUI reads the server and selects **OAuth 2.1** (dynamic registration). Click **Register Client**, then save.
3. Set who can use it (groups or everyone). Do not make it a default tool for a model: an OAuth connector that is on by default fails for people who have not connected yet.
4. Each person turns Pronote on from the tools menu under the message box the first time, signs in on the page above, and is sent back to the chat.

Ask, for example: *« Qu'est-ce que j'ai demain ? »*, *« Mes notes en maths ce trimestre »*, *« Quels devoirs ne sont pas faits pour lundi ? »*, *« Résume les messages non lus »*.

Set a persistent `WEBUI_SECRET_KEY` in Open WebUI so the OAuth tokens it stores survive restarts.

## Security

- **No passwords kept.** The QR-code method never sees one; the password method uses it once to obtain an app token. Only the app token is stored, encrypted with a key derived from `SECRET_KEY` (Fernet). Access and refresh tokens are stored as SHA-256 hashes.
- **Only your Open WebUI** can register (`ALLOWED_REDIRECT_URIS`), and **only your Pronote** can be reached (`PRONOTE_ALLOWED_HOSTS`), which also stops the server being used to call other hosts.
- **Least privilege by role.** Tools are filtered per person on `tools/list` and checked again on `tools/call`. Pronote itself enforces what each account can read.
- **Sign-in page.** Strict Content-Security-Policy with nonces, no external resources, `no-store`, framing refused, 15-minute single-use requests, 6 attempts each, 5 MB image limit, decompression-bomb guard.
- **Tokens are bound** to this server's `/mcp` resource (RFC 8707), single-use codes, rotating refresh tokens, revocation endpoint.
- Logs contain no usernames, tokens or Pronote data.

## Tests

```bash
pip install ".[test]" anyio
pytest -q -p anyio tests
PRONOTE_LIVE=1 pytest -q -p anyio tests/test_live_demo.py
```

- `tests/test_oauth_flow.py` plays Open WebUI's side exactly as `open_webui/utils/oauth.py` (0.14.0) does: `initialize` → 401 with `resource_metadata`, protected-resource and server metadata, dynamic registration, PKCE authorize, the sign-in page, token exchange, `tools/list` and `tools/call`, refresh rotation, revocation. Also: registration refused for other callbacks, role filtering, the QR-screenshot path, encryption at rest, the rotated token being saved, attempt limits.
- `tests/test_units.py`: QR decoding, host allowlist, role detection, wrong 4-digit code, a revoked token leading to a reconnect.
- `tests/test_live_demo.py` (opt-in) signs in to `demo.index-education.net` as student, parent, teacher and vie scolaire through the full OAuth flow and calls every read tool; all pass. The demo server does not issue app tokens, so there the password login stays session-only, and the QR-code exchange is covered offline. The browser flow (Chromium, CSP on, redirect back to Open WebUI with `code` and `state`) was also checked by hand.

Not tested: a real school's Pronote with QR-code pairing and token renewal over several days, ENT logins, and the write tools against a live server. Try these with a test account before opening it to everyone.

## Files

| File | What it is |
| --- | --- |
| `pronote_mcp/server.py` | Entry point, MCP server, per-role tool filtering |
| `pronote_mcp/auth.py` | OAuth provider and the `/login` routes |
| `pronote_mcp/pronote.py` | Pronote logins, token rotation, live sessions |
| `pronote_mcp/tools.py` | The tools |
| `pronote_mcp/login_page.py` | The sign-in page (French) |
| `pronote_mcp/qrcode.py` | Reads the QR code from a screenshot |
| `pronote_mcp/store.py` | SQLite storage and encryption |
