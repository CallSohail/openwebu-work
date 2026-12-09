"""MCP tools: the connected person's own PRONOTE Campus / HYPERPLANNING timetable."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from .config import Settings
from .store import Store
from .timetable import Event, Timetables, TimetableError

RECONNECT = ("Le connecteur PRONOTE Campus n'est plus connecté pour ce compte. "
             "Reconnectez-le depuis le menu des outils d'EveGPT.")
ROLE_LABELS = {"student": "Étudiant(e)", "teacher": "Enseignant(e)", "staff": "Personnel", "member": "Membre"}
MAX_EVENTS = 300


def _date(value: str | None, default: dt.date) -> dt.date:
    if not value:
        return default
    try:
        return dt.date.fromisoformat(value[:10])
    except ValueError as exc:
        raise ToolError(f"Date invalide : {value!r}. Format attendu : AAAA-MM-JJ.") from exc


def _hm(value: str, field: str) -> dt.time:
    try:
        return dt.time.fromisoformat(value)
    except ValueError as exc:
        raise ToolError(f"Heure invalide pour {field} : {value!r}. Format attendu : HH:MM.") from exc


def _matches(ev: Event, query: str) -> bool:
    hay = " ".join([ev.summary, ev.location, ev.description, *map(str, ev.details.values())]).lower()
    return all(word in hay for word in query.lower().split())


def _minutes(ev: Event) -> int:
    return int((ev.end - ev.start).total_seconds() // 60)


def register_tools(mcp, store: Store, timetables: Timetables, settings: Settings) -> None:
    tz = timetables.tz
    read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)

    def account() -> dict:
        token = get_access_token()
        acc = store.get_account(token.subject) if token and token.subject else None
        if not acc or not acc["secret"] or not acc["secret"].get("ical_url"):
            raise ToolError(RECONNECT)
        return acc

    async def events(start: dt.date, end: dt.date) -> list[Event]:
        acc = account()
        s = dt.datetime.combine(start, dt.time(0), tz)
        e = dt.datetime.combine(end + dt.timedelta(days=1), dt.time(0), tz)
        try:
            return await timetables.events(acc["secret"]["ical_url"], s, e)
        except TimetableError as exc:
            raise ToolError(str(exc)) from exc

    def now() -> dt.datetime:
        return dt.datetime.now(tz)

    @mcp.tool(title="Mon profil", annotations=read)
    async def campus_profile() -> dict:
        """Who is connected (name, role: student, teacher or staff, email), the university, and today's date
        and time in Paris. Call it first when the answer depends on the date or on who the person is."""
        acc = account()
        n = now()
        return {"name": acc["name"], "role": acc["role"], "role_label": ROLE_LABELS.get(acc["role"], acc["role"]),
                "email": acc["profile"].get("email") or None, "university": settings.school_name,
                "now": n.isoformat(timespec="minutes"), "weekday": n.strftime("%A"),
                "timezone": settings.timezone, "timetable": "PRONOTE Campus (HYPERPLANNING), via iCal"}

    @mcp.tool(title="Emploi du temps", annotations=read)
    async def campus_timetable(start_date: str | None = None, end_date: str | None = None,
                               query: str | None = None) -> dict:
        """The person's classes between two dates (AAAA-MM-JJ, at most 62 days; default: today and the next 6
        days), in order, with title, start, end, room, and when HYPERPLANNING gives them subject, type (CM, TD,
        TP, exam...), teachers and groups. query keeps only classes whose text contains every word, e.g.
        'algèbre', 'TP', a room or a teacher's name."""
        a = _date(start_date, now().date())
        b = _date(end_date, a + dt.timedelta(days=6))
        if b < a:
            a, b = b, a
        if (b - a).days > 62:
            raise ToolError("Période trop longue : 62 jours au plus.")
        evs = [ev for ev in await events(a, b) if not query or _matches(ev, query)]
        return {"from": a.isoformat(), "to": b.isoformat(), "count": len(evs),
                "classes": [ev.to_dict() for ev in evs[:MAX_EVENTS]]}

    @mcp.tool(title="Aujourd'hui et prochain cours", annotations=read)
    async def campus_today() -> dict:
        """Today's classes, the one happening now if any, and the next class (looking up to 30 days ahead)."""
        n = now()
        evs = await events(n.date(), n.date() + dt.timedelta(days=30))
        today = [ev for ev in evs if ev.start.date() == n.date()]
        current = next((ev for ev in today if ev.start <= n < ev.end), None)
        upcoming = next((ev for ev in evs if ev.start > n), None)
        return {"now": n.isoformat(timespec="minutes"), "today": [ev.to_dict() for ev in today],
                "current": current.to_dict() if current else None,
                "next": upcoming.to_dict() if upcoming else None,
                "minutes_until_next": int((upcoming.start - n).total_seconds() // 60) if upcoming else None}

    @mcp.tool(title="Prochain cours de…", annotations=read)
    async def campus_next_class(query: str) -> dict:
        """The next class matching query (subject, type, room or teacher words), within 120 days, and the
        following ones. Example: 'statistiques', 'TP réseaux', 'examen'."""
        n = now()
        evs = [ev for ev in await events(n.date(), n.date() + dt.timedelta(days=120))
               if ev.end > n and _matches(ev, query)]
        if not evs:
            return {"query": query, "found": False}
        return {"query": query, "found": True, "next": evs[0].to_dict(), "then": [ev.to_dict() for ev in evs[1:6]]}

    @mcp.tool(title="Créneaux libres", annotations=read)
    async def campus_free_slots(date: str | None = None, day_start: str = "08:00", day_end: str = "19:00",
                                min_minutes: int = 30) -> dict:
        """Free time on one day (AAAA-MM-JJ, default today) between day_start and day_end (HH:MM), as slots of
        at least min_minutes. Useful to plan revision, meetings or office hours."""
        d = _date(date, now().date())
        lo = dt.datetime.combine(d, _hm(day_start, "day_start"), tz)
        hi = dt.datetime.combine(d, _hm(day_end, "day_end"), tz)
        busy = sorted((max(ev.start, lo), min(ev.end, hi)) for ev in await events(d, d)
                      if ev.end > lo and ev.start < hi and ev.status.upper() != "CANCELLED")
        free, cursor = [], lo
        for s, e in busy:
            if s > cursor and (s - cursor).total_seconds() >= min_minutes * 60:
                free.append((cursor, s))
            cursor = max(cursor, e)
        if hi > cursor and (hi - cursor).total_seconds() >= min_minutes * 60:
            free.append((cursor, hi))
        return {"date": d.isoformat(), "classes": len(busy),
                "free": [{"start": s.strftime("%H:%M"), "end": e.strftime("%H:%M"),
                          "minutes": int((e - s).total_seconds() // 60)} for s, e in free]}

    @mcp.tool(title="Bilan de la semaine", annotations=read)
    async def campus_week_summary(date: str | None = None) -> dict:
        """Summary of the week containing date (default this week, Monday to Sunday): number of classes and
        hours in total, per day, per subject and per type, with the first start and last end of each day."""
        d = _date(date, now().date())
        monday = d - dt.timedelta(days=d.weekday())
        evs = [ev for ev in await events(monday, monday + dt.timedelta(days=6)) if ev.status.upper() != "CANCELLED"]
        per_day: dict = defaultdict(lambda: {"classes": 0, "minutes": 0, "first": None, "last": None})
        per_subject: dict = defaultdict(int)
        per_type: dict = defaultdict(int)
        for ev in evs:
            day = per_day[ev.start.date().isoformat()]
            day["classes"] += 1
            day["minutes"] += _minutes(ev)
            day["first"] = min(filter(None, [day["first"], ev.start.strftime("%H:%M")]))
            day["last"] = max(filter(None, [day["last"], ev.end.strftime("%H:%M")]))
            per_subject[ev.details.get("subject") or ev.summary] += _minutes(ev)
            if ev.details.get("type"):
                per_type[ev.details["type"]] += _minutes(ev)
        total = sum(_minutes(ev) for ev in evs)
        return {"week_of": monday.isoformat(), "classes": len(evs), "hours": round(total / 60, 2),
                "days": dict(sorted(per_day.items())),
                "hours_by_subject": {k: round(v / 60, 2) for k, v in sorted(per_subject.items(), key=lambda x: -x[1])},
                "hours_by_type": {k: round(v / 60, 2) for k, v in per_type.items()}}

    @mcp.tool(title="Actualiser l'emploi du temps", annotations=read)
    async def campus_refresh() -> dict:
        """Fetch the timetable again from PRONOTE Campus now, bypassing the short cache (10 minutes). Use it
        when the person says their timetable just changed."""
        acc = account()
        try:
            await timetables.fetch(acc["secret"]["ical_url"], fresh=True)
        except TimetableError as exc:
            raise ToolError(str(exc)) from exc
        return {"refreshed": True, "at": now().isoformat(timespec="minutes")}

    @mcp.tool(title="Déconnecter PRONOTE Campus",
              annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False))
    async def campus_disconnect() -> dict:
        """Remove this person's stored timetable link and sign them out of the connector. Only when asked."""
        token = get_access_token()
        if token and token.subject:
            acc = store.get_account(token.subject)
            if acc and acc["secret"]:
                timetables.forget(acc["secret"].get("ical_url", ""))
            store.delete_account(token.subject)
        return {"disconnected": True}
