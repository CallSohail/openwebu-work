# Changelog

## 1.0.0 (2026-12-09)

First release, configured for Université d'Évry Paris-Saclay and EveGPT.

- OAuth 2.1 server for Open WebUI 0.14 Connectors (PKCE, dynamic registration, RFC 9728/8414/8707, refresh tokens).
- Sign-in on the university CAS (protocol 3) or OpenID Connect; role from eduPerson affiliations.
- One-time PRONOTE Campus iCal link step, checked before saving; returning people skip it.
- Eight tools: profile, timetable, today, next class, free slots, week summary, refresh, disconnect.
- Sign-ins bound to the browser; iCal links encrypted; tokens hashed; strict CSP.
- `campus-mcp-check-service-web` lists which HYPERPLANNING Service Web operations an instance offers.
- 13 offline tests against a simulated CAS, OIDC provider and HYPERPLANNING feed.
