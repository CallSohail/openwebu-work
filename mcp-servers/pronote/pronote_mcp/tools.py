"""The MCP tools. Each one is tagged with the Pronote roles it serves; a person only
sees the tools for their own role (see server.RoleFilteredServer)."""

from __future__ import annotations

import datetime as dt
import hashlib
from typing import Any, Callable

import logging

import anyio
import pronotepy
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from .config import Settings
from .pronote import ROLE_LABELS, NotConnected, Sessions, StaffClient

log = logging.getLogger("pronote_mcp.tools")
ALL = {"student", "parent", "teacher", "staff"}
PUPIL = {"student", "parent"}
TOOL_ROLES: dict[str, set[str]] = {}
MAX_ITEMS = 200
RECONNECT = ("Pronote n'est plus connecté pour ce compte. Ouvrez les outils de la conversation dans Open WebUI "
             "et reconnectez Pronote.")


# --- small helpers -------------------------------------------------------------------

def _date(value: str | None, default: dt.date) -> dt.date:
    if not value:
        return default
    try:
        return dt.date.fromisoformat(value[:10])
    except ValueError as exc:
        raise ToolError(f"Date invalide : {value!r}. Utilisez le format AAAA-MM-JJ.") from exc


def _range(start: str | None, end: str | None, default_days: int, max_days: int) -> tuple[dt.date, dt.date]:
    a = _date(start, dt.date.today())
    b = _date(end, a + dt.timedelta(days=default_days))
    if b < a:
        a, b = b, a
    if (b - a).days > max_days:
        raise ToolError(f"Période trop longue : {max_days} jours au plus.")
    return a, b


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, (dt.date, dt.datetime)) else None


def _name(obj: Any) -> str | None:
    return getattr(obj, "name", None) if obj is not None else None


def _num(value: Any) -> str | None:
    """Pronote grades are strings such as '14,5', 'Abs', 'Disp'; keep them readable."""
    return None if value in (None, "") else str(value)


def _period(client: pronotepy.ClientBase, name: str | None) -> pronotepy.Period:
    if not name:
        return client.current_period
    wanted = name.strip().lower()
    for p in client.periods:
        if p.name.lower() == wanted:
            return p
    for p in client.periods:
        if wanted in p.name.lower():
            return p
    raise ToolError("Période inconnue. Périodes : " + ", ".join(p.name for p in client.periods))


def _child(client: pronotepy.ClientBase, child: str | None) -> dict | None:
    """For parents: choose the child the question is about. Returns who it is."""
    if not isinstance(client, pronotepy.ParentClient):
        return None
    children = client.children
    if child:
        wanted = child.strip().lower()
        match = [c for c in children if wanted in c.name.lower()]
        if not match:
            raise ToolError("Enfant inconnu. Enfants : " + ", ".join(c.name for c in children))
        client.set_child(match[0])
    elif len(children) > 1 and client._selected_child not in children:  # noqa: SLF001
        client.set_child(children[0])
    current = client._selected_child  # noqa: SLF001
    return {"child": current.name, "class": current.class_name,
            "other_children": [c.name for c in children if c is not current]}


def _discussion_id(d: pronotepy.Discussion) -> str:
    raw = f"{getattr(d, '_participants_message_id', '')}|{d.subject}|{d.creator}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _lesson(lesson: pronotepy.Lesson, with_content: bool) -> dict:
    out = {
        "start": _iso(lesson.start), "end": _iso(lesson.end),
        "subject": _name(lesson.subject),
        "teachers": lesson.teacher_names or ([lesson.teacher_name] if lesson.teacher_name else []),
        "rooms": lesson.classrooms or ([lesson.classroom] if lesson.classroom else []),
        "groups": lesson.group_names or ([lesson.group_name] if lesson.group_name else []),
        "status": lesson.status, "canceled": lesson.canceled, "test": lesson.test,
        "exempted": lesson.exempted, "outing": lesson.outing, "detention": lesson.detention,
        "memo": lesson.memo,
    }
    if with_content:
        try:
            content = lesson.content
        except Exception:  # noqa: BLE001 - not every lesson has a "cahier de textes" entry
            content = None
        if content:
            out["content"] = {"title": content.title, "description": content.description,
                              "category": content.category,
                              "files": [{"name": f.name, "url": f.url} for f in content.files]}
    return {k: v for k, v in out.items() if v not in (None, [], False)}


# --- registration --------------------------------------------------------------------

def register_tools(mcp, sessions: Sessions, settings: Settings) -> None:
    def tool(roles: set[str], *, write: bool = False, title: str):
        def deco(fn: Callable):
            if write and not settings.enable_writes:
                return fn
            TOOL_ROLES[fn.__name__] = roles
            annotations = ToolAnnotations(title=title, readOnlyHint=not write, destructiveHint=False,
                                          openWorldHint=True)
            return mcp.tool(annotations=annotations, title=title)(fn)
        return deco

    async def call(fn: Callable[[Any], Any]) -> Any:
        token = get_access_token()
        if token is None or not token.subject:
            raise ToolError(RECONNECT)
        try:
            return await anyio.to_thread.run_sync(sessions.run, token.subject, fn)
        except NotConnected as exc:
            raise ToolError(RECONNECT) from exc
        except ToolError:
            raise
        except pronotepy.PronoteAPIError as exc:
            raise ToolError(f"Pronote a refusé la demande ({type(exc).__name__}).") from exc
        except Exception as exc:  # noqa: BLE001 - pronotepy can trip on data it does not expect
            log.exception("Tool failed")
            raise ToolError("Pronote n'a pas pu répondre à cette demande pour ce compte. "
                            "Cette fonction n'est peut-être pas ouverte à votre profil dans l'établissement.") from exc

    def role_of(client: pronotepy.ClientBase) -> str:
        if isinstance(client, pronotepy.ParentClient):
            return "parent"
        if isinstance(client, StaffClient):
            return "staff"
        return "teacher" if "professeur" in client.pronote_url else "student"

    # --- everyone ---------------------------------------------------------------------
    @tool(ALL, title="Mon profil Pronote")
    async def pronote_profile() -> dict:
        """Who is connected to Pronote: name, role (student, parent, teacher, school life staff),
        school, class, children (for parents) and the school year's periods. Call this first when the
        question depends on who the person is."""
        def run(c):
            role = role_of(c)
            info = c.info
            out = {"name": info.name, "role": role, "role_label": ROLE_LABELS[role],
                   "school": info.establishment, "pronote": c.pronote_url.split("?")[0],
                   "today": dt.date.today().isoformat(),
                   "periods": [{"name": p.name, "start": _iso(p.start), "end": _iso(p.end)} for p in c.periods]}
            if role == "student":
                out["class"] = info.class_name
            if role == "parent":
                out["children"] = [{"name": ch.name, "class": ch.class_name} for ch in c.children]
            if role in ("teacher", "staff"):
                data = c.parametres_utilisateur["dataSec"]["data"]
                out["classes"] = [x.get("L") for x in data.get("listeClasses", {}).get("V", [])][:MAX_ITEMS]
                if role == "teacher":
                    out["subjects"] = [x.get("L") for x in data.get("listeMatieres", {}).get("V", [])][:MAX_ITEMS]
            return out
        return await call(run)

    @tool(ALL, title="Emploi du temps")
    async def pronote_timetable(start_date: str | None = None, end_date: str | None = None,
                                include_lesson_content: bool = False, child: str | None = None) -> dict:
        """Timetable (emploi du temps) between two dates, AAAA-MM-JJ, at most 31 days; defaults to today
        and the next 6 days. Shows subject, teachers, rooms, groups and changes (cancelled lesson, room change,
        test). include_lesson_content adds the 'cahier de textes' (what was done in class). Parents: child is
        the child's name when they have several. Teachers see their own timetable."""
        a, b = _range(start_date, end_date, 6, 31)

        def run(c):
            who = _child(c, child)
            lessons = sorted(c.lessons(a, b), key=lambda l: l.start)
            return {**(who or {}), "from": a.isoformat(), "to": b.isoformat(),
                    "lessons": [_lesson(l, include_lesson_content) for l in lessons][:MAX_ITEMS]}
        return await call(run)

    @tool(ALL, title="Messagerie : discussions")
    async def pronote_discussions(only_unread: bool = False) -> dict:
        """List Pronote messaging discussions (messagerie), newest first, with subject, author, date,
        unread count and an id to read one with pronote_read_discussion."""
        def run(c):
            ds = c.discussions(only_unread=only_unread)
            ds.sort(key=lambda d: d.date or dt.datetime.min, reverse=True)
            return {"discussions": [{
                "id": _discussion_id(d), "subject": d.subject, "creator": d.creator, "date": _iso(d.date),
                "unread": d.unread, "closed": d.closed, "can_reply": d.replyable, "labels": d.labels,
            } for d in ds][:MAX_ITEMS]}
        return await call(run)

    @tool(ALL, title="Messagerie : lire une discussion")
    async def pronote_read_discussion(discussion_id: str) -> dict:
        """Read every message of one Pronote discussion (id from pronote_discussions)."""
        def run(c):
            for d in c.discussions():
                if _discussion_id(d) == discussion_id:
                    return {"subject": d.subject, "participants": d.participants(), "messages": [
                        {"author": m.author, "date": _iso(m.created), "content": m.content}
                        for m in d.messages][-MAX_ITEMS:]}
            raise ToolError("Discussion introuvable. Relisez la liste avec pronote_discussions.")
        return await call(run)

    @tool(PUPIL, title="Actualités et sondages")
    async def pronote_news(only_unread: bool = False, start_date: str | None = None) -> dict:
        """School news, information and surveys (Actualités / Informations et sondages) sent through Pronote,
        newest first. start_date (AAAA-MM-JJ) keeps only those published since then."""
        since = _date(start_date, dt.date(1970, 1, 1))

        def run(c):
            items = c.information_and_surveys(only_unread=only_unread)
            items = [i for i in items if not i.creation_date or i.creation_date.date() >= since]
            items.sort(key=lambda i: i.creation_date or dt.datetime.min, reverse=True)
            return {"news": [{
                "id": i.id, "title": i.title, "author": i.author, "category": i.category,
                "date": _iso(i.creation_date), "read": i.read, "survey": i.survey,
                "content": (i.content() or "")[:4000],
                "attachments": [{"name": f.name, "url": f.url} for f in i.attachments()],
            } for i in items][:100]}
        return await call(run)

    # --- students and parents -----------------------------------------------------------
    @tool(PUPIL, title="Devoirs")
    async def pronote_homework(start_date: str | None = None, end_date: str | None = None,
                               only_not_done: bool = False, child: str | None = None) -> dict:
        """Homework (travail à faire) due between two dates, AAAA-MM-JJ, at most 60 days; defaults to today
        and the next 14 days. Each item has its subject, due date, description, attached files and whether it
        is marked done."""
        a, b = _range(start_date, end_date, 14, 60)

        def run(c):
            who = _child(c, child)
            hw = [h for h in c.homework(a, b) if not (only_not_done and h.done)]
            hw.sort(key=lambda h: h.date)
            return {**(who or {}), "from": a.isoformat(), "to": b.isoformat(), "homework": [{
                "id": h.id, "subject": _name(h.subject), "due": _iso(h.date), "done": h.done,
                "description": h.description, "files": [{"name": f.name, "url": f.url} for f in h.files],
            } for h in hw][:MAX_ITEMS]}
        return await call(run)

    @tool(PUPIL, title="Notes et moyennes")
    async def pronote_grades(period: str | None = None, child: str | None = None) -> dict:
        """Grades (notes) and averages for a period (e.g. 'Trimestre 1'; defaults to the current one): each
        grade with subject, date, out of, coefficient, class average/min/max and comment; then the average per
        subject and the overall average when the school shows them."""
        def run(c):
            who = _child(c, child)
            p = _period(c, period)
            grades = sorted(p.grades, key=lambda g: g.date, reverse=True)
            return {**(who or {}), "period": p.name, "overall_average": _num(p.overall_average),
                    "class_overall_average": _num(p.class_overall_average),
                    "averages": [{"subject": _name(a.subject), "student": _num(a.student),
                                  "class": _num(a.class_average), "min": _num(a.min), "max": _num(a.max),
                                  "out_of": _num(a.out_of)} for a in p.averages],
                    "grades": [{"subject": _name(g.subject), "date": _iso(g.date), "grade": _num(g.grade),
                                "out_of": _num(g.out_of), "coefficient": _num(g.coefficient),
                                "class_average": _num(g.average), "min": _num(g.min), "max": _num(g.max),
                                "comment": g.comment or None, "bonus": g.is_bonus, "optional": g.is_optionnal}
                               for g in grades][:MAX_ITEMS]}
        return await call(run)

    @tool(PUPIL, title="Compétences")
    async def pronote_evaluations(period: str | None = None, child: str | None = None) -> dict:
        """Skills-based assessments (évaluations par compétences) for a period, with each skill's level
        (e.g. 'Très bonne maîtrise')."""
        def run(c):
            who = _child(c, child)
            p = _period(c, period)
            return {**(who or {}), "period": p.name, "evaluations": [{
                "name": e.name, "subject": _name(e.subject), "date": _iso(e.date), "teacher": e.teacher,
                "description": e.description or None,
                "skills": [{"name": a.name, "level": a.level, "abbreviation": a.abbreviation,
                            "domain": a.domain} for a in e.acquisitions],
            } for e in sorted(p.evaluations, key=lambda e: e.date, reverse=True)][:MAX_ITEMS]}
        return await call(run)

    @tool(PUPIL, title="Vie scolaire : absences, retards, sanctions")
    async def pronote_attendance(period: str | None = None, child: str | None = None) -> dict:
        """Absences, late arrivals (retards) and punishments (punitions/sanctions) for a period, with dates,
        reasons and whether each is justified."""
        def run(c):
            who = _child(c, child)
            p = _period(c, period)
            return {**(who or {}), "period": p.name,
                    "absences": [{"from": _iso(a.from_date), "to": _iso(a.to_date), "hours": a.hours,
                                  "days": a.days, "justified": a.justified, "reasons": a.reasons}
                                 for a in p.absences],
                    "delays": [{"date": _iso(d.date), "minutes": d.minutes, "justified": d.justified,
                                "reasons": d.reasons, "justification": d.justification} for d in p.delays],
                    "punishments": [{"date": _iso(x.given), "nature": x.nature, "reasons": x.reasons,
                                     "circumstances": x.circumstances, "giver": x.giver,
                                     "duration": str(x.duration) if x.duration else None,
                                     "homework": x.homework or None} for x in p.punishments]}
        return await call(run)

    @tool(PUPIL, title="Bulletin")
    async def pronote_report_card(period: str | None = None, child: str | None = None) -> dict:
        """Report card (bulletin) of a period when published: teachers' comments per subject and the
        general comments."""
        def run(c):
            who = _child(c, child)
            p = _period(c, period)
            r = p.report
            if r is None:
                return {**(who or {}), "period": p.name, "published": False}
            return {**(who or {}), "period": p.name, "published": True,
                    "general_comments": r.comments,
                    "subjects": [{"subject": s.name, "teachers": s.teachers, "comments": s.comments,
                                  "student_average": _num(s.student_average), "class_average": _num(s.class_average)}
                                 for s in r.subjects]}
        return await call(run)

    @tool(PUPIL, title="Professeurs et équipe")
    async def pronote_teachers(child: str | None = None) -> dict:
        """The teaching staff (équipe pédagogique) with the subjects each one teaches."""
        def run(c):
            who = _child(c, child)
            return {**(who or {}), "staff": [{"name": t.name, "type": t.type,
                                              "subjects": [s.name for s in t.subjects]}
                                             for t in c.get_teaching_staff()]}
        return await call(run)

    @tool(PUPIL, title="Menu de la cantine")
    async def pronote_canteen_menu(start_date: str | None = None, end_date: str | None = None) -> dict:
        """Canteen menus (menus de la cantine) between two dates, AAAA-MM-JJ, at most 14 days."""
        a, b = _range(start_date, end_date, 4, 14)

        def run(c):
            def names(items):
                return [x.name for x in items] if items else []
            return {"menus": [{"date": _iso(m.date), "name": m.name, "lunch": m.is_lunch, "dinner": m.is_dinner,
                               "starter": names(m.first_meal), "main": names(m.main_meal),
                               "side": names(m.side_meal), "other": names(m.other_meal),
                               "cheese": names(m.cheese), "dessert": names(m.dessert)}
                              for m in c.menus(a, b)]}
        return await call(run)

    # --- school life staff ------------------------------------------------------------------
    @tool({"staff"}, title="Élèves d'une classe")
    async def pronote_class_students(class_name: str) -> dict:
        """Students of one class (name, enrolment date, options) for school life staff."""
        def run(c):
            wanted = class_name.strip().lower()
            for cls in c.classes:
                if cls.name.lower() == wanted:
                    return {"class": cls.name, "students": [{
                        "name": s.full_name, "enrollment_date": _iso(s.enrollment_date), "options": s.options,
                    } for s in cls.students()]}
            raise ToolError("Classe inconnue. Classes : " + ", ".join(x.name for x in c.classes[:80]))
        return await call(run)

    # --- actions that change something (ENABLE_WRITE_TOOLS=true) ----------------------------
    @tool({"student"}, write=True, title="Marquer un devoir comme fait")
    async def pronote_set_homework_done(homework_id: str, done: bool = True) -> dict:
        """Mark one homework item as done (or not done) in Pronote. Ask the person before calling."""
        def run(c):
            today = dt.date.today()
            for h in c.homework(today - dt.timedelta(days=60), today + dt.timedelta(days=60)):
                if h.id == homework_id:
                    h.set_done(done)
                    return {"id": h.id, "subject": _name(h.subject), "done": done}
            raise ToolError("Devoir introuvable.")
        return await call(run)

    @tool(ALL, write=True, title="Messagerie : destinataires")
    async def pronote_recipients() -> dict:
        """People this account may write to through Pronote messaging, with the ids that
        pronote_send_message needs."""
        def run(c):
            return {"recipients": [{"id": r.id, "name": r.name, "type": r.type, "functions": r.functions}
                                   for r in c.get_recipients()][:400]}
        return await call(run)

    @tool(ALL, write=True, title="Messagerie : envoyer un message")
    async def pronote_send_message(subject: str, message: str, recipient_ids: list[str]) -> dict:
        """Start a new Pronote discussion. Show the person the exact subject, text and recipients and get
        their explicit agreement before calling: the message is sent in their name."""
        if not subject.strip() or not message.strip() or not recipient_ids:
            raise ToolError("Il faut un objet, un message et au moins un destinataire.")

        def run(c):
            people = {r.id: r for r in c.get_recipients()}
            chosen = [people[i] for i in recipient_ids if i in people]
            if len(chosen) != len(recipient_ids):
                raise ToolError("Destinataire inconnu : utilisez les ids de pronote_recipients.")
            c.new_discussion(subject.strip(), message.strip(), chosen)
            return {"sent": True, "to": [r.name for r in chosen]}
        return await call(run)

    @tool(ALL, write=True, title="Messagerie : répondre")
    async def pronote_reply_discussion(discussion_id: str, message: str) -> dict:
        """Reply in an existing Pronote discussion. Show the person the exact text and get their explicit
        agreement before calling: the reply is sent in their name."""
        def run(c):
            for d in c.discussions():
                if _discussion_id(d) == discussion_id:
                    if not d.replyable:
                        raise ToolError("Cette discussion n'accepte pas de réponse.")
                    d.reply(message.strip())
                    return {"sent": True, "subject": d.subject}
            raise ToolError("Discussion introuvable.")
        return await call(run)

    # --- account ------------------------------------------------------------------------------
    @tool(ALL, title="Déconnecter Pronote")
    async def pronote_disconnect() -> dict:
        """Disconnect this Pronote account from the assistant: the stored Pronote token is deleted. Only when
        the person asks for it."""
        token = get_access_token()
        if token and token.subject:
            await anyio.to_thread.run_sync(sessions.forget, token.subject)
        return {"disconnected": True,
                "note": "Pour révoquer aussi l'appareil côté Pronote : Mon compte > Sécurité > Appareils."}
