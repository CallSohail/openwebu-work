"""Read a person's timetable from their HYPERPLANNING / Pronote Campus iCal link.

HYPERPLANNING publishes each student's and teacher's timetable as an iCal (.ics) feed,
the same link people add to Outlook or Google Calendar. It is the official export, it is
standard, and it already contains only what that person is allowed to see.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from dataclasses import dataclass
from zoneinfo import ZoneInfo

import httpx
import icalendar
import recurring_ical_events

from .config import Settings

log = logging.getLogger("campus_mcp.timetable")
MAX_BYTES = 8 * 1024 * 1024
FIELD = re.compile(r"^\s*([^:]{2,40}?)\s*:\s*(.+?)\s*$")
FIELD_NAMES = {  # labels HYPERPLANNING commonly writes in DESCRIPTION, normalised
    "matière": "subject", "matiere": "subject", "enseignant": "teachers", "enseignants": "teachers",
    "salle": "rooms", "salles": "rooms", "type": "type", "promotion": "groups", "promotions": "groups",
    "td": "groups", "td/option": "groups", "td / option": "groups", "groupe": "groups", "groupes": "groups",
    "mémo": "memo", "memo": "memo", "remarque": "memo", "site": "site", "effectif": "headcount",
}


class TimetableError(Exception):
    """A message that can be shown to the person or the model."""


@dataclass
class Event:
    start: dt.datetime
    end: dt.datetime
    summary: str
    location: str
    description: str
    details: dict
    status: str
    uid: str

    def to_dict(self) -> dict:
        out = {"start": self.start.isoformat(timespec="minutes"), "end": self.end.isoformat(timespec="minutes"),
               "title": self.summary}
        if self.location:
            out["location"] = self.location
        out.update(self.details)
        if self.status and self.status.upper() == "CANCELLED":
            out["cancelled"] = True
        if self.description and not self.details:
            out["description"] = self.description[:500]
        return out


def normalise_ical_url(url: str) -> str:
    url = url.strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    return url


def _parse_description(text: str) -> dict:
    details: dict = {}
    for line in text.replace("\\n", "\n").splitlines():
        m = FIELD.match(line)
        if not m:
            continue
        key = FIELD_NAMES.get(m.group(1).strip().lower())
        if key and m.group(2):
            details.setdefault(key, m.group(2))
    return details


def parse_ics(data: bytes, start: dt.datetime, end: dt.datetime, tz: ZoneInfo) -> list[Event]:
    try:
        cal = icalendar.Calendar.from_ical(data)
    except ValueError as exc:
        raise TimetableError("Le lien ne renvoie pas un calendrier iCal valide.") from exc
    events = []
    for comp in recurring_ical_events.of(cal).between(start, end):
        s, e = comp.get("DTSTART"), comp.get("DTEND")
        if s is None:
            continue
        s = s.dt
        e = e.dt if e is not None else s
        if not isinstance(s, dt.datetime):  # all-day event
            s = dt.datetime.combine(s, dt.time(0), tz)
            e = dt.datetime.combine(e, dt.time(0), tz)
        s = s.astimezone(tz) if s.tzinfo else s.replace(tzinfo=tz)
        e = e.astimezone(tz) if e.tzinfo else e.replace(tzinfo=tz)
        description = str(comp.get("DESCRIPTION", "") or "")
        events.append(Event(start=s, end=e, summary=str(comp.get("SUMMARY", "") or "").strip(),
                            location=str(comp.get("LOCATION", "") or "").strip(), description=description.strip(),
                            details=_parse_description(description), status=str(comp.get("STATUS", "") or ""),
                            uid=str(comp.get("UID", "") or "")))
    events.sort(key=lambda ev: (ev.start, ev.end))
    return events


class Timetables:
    """Fetches iCal feeds with a short per-person cache."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport
        self.tz = ZoneInfo(settings.timezone)
        self._cache: dict[str, tuple[float, bytes]] = {}

    async def fetch(self, url: str, *, fresh: bool = False) -> bytes:
        url = normalise_ical_url(url)
        if not self.settings.ical_host_allowed(url):
            raise TimetableError("Ce lien ne vient pas du HYPERPLANNING de l'université.")
        hit = self._cache.get(url)
        if hit and not fresh and time.time() - hit[0] < self.settings.ical_cache_seconds:
            return hit[1]
        try:
            async with httpx.AsyncClient(timeout=20, transport=self.transport, follow_redirects=False) as http:
                async with http.stream("GET", url, headers={"Accept": "text/calendar"}) as resp:
                    if resp.status_code != 200:
                        raise TimetableError(f"HYPERPLANNING a répondu {resp.status_code} pour ce lien. "
                                             "Le lien a peut-être changé : reconnectez le connecteur.")
                    chunks, size = [], 0
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise TimetableError("Le calendrier est trop volumineux.")
                        chunks.append(chunk)
        except httpx.HTTPError as exc:
            raise TimetableError("HYPERPLANNING ne répond pas pour le moment.") from exc
        data = b"".join(chunks)
        if b"BEGIN:VCALENDAR" not in data[:4096]:
            raise TimetableError("Le lien ne renvoie pas un calendrier iCal (copiez le lien iCal, pas la page).")
        self._cache[url] = (time.time(), data)
        return data

    async def events(self, url: str, start: dt.datetime, end: dt.datetime) -> list[Event]:
        return parse_ics(await self.fetch(url), start, end, self.tz)

    def forget(self, url: str) -> None:
        self._cache.pop(normalise_ical_url(url), None)
