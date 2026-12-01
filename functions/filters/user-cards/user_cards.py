"""
title: User Cards
author: CallSohail
author_url: https://github.com/CallSohail/openwebu-work
version: 2.0.0
required_open_webui_version: 0.13.0
license: MIT
description: People as contact cards with the answer: name, email, status, activity, groups, local time, and Message, Email and Copy buttons. Works with Open WebUI's built-in Users tool (search_users). Follows Open WebUI's light or dark theme. Turn it on from the chat's + menu.
"""

import hashlib
import html
import json
import logging
import re
import sys
import time
from typing import Any, Optional

from pydantic import BaseModel, Field

try:  # Open WebUI loads plugins with postponed annotations: route parameter types live here.
    from fastapi import Request
except ImportError:  # outside Open WebUI (tests)
    Request = Any

log = logging.getLogger(__name__)

PREFIX = "/user-cards"
ICON = (
    "data:image/svg+xml;base64,"
    "PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0ibm9uZSIgc3Ryb2tlPSJjdXJyZW50Q29sb3IiIHN0cm9rZS13aWR0aD0iMiIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIj48cmVjdCB4PSIzIiB5PSI0IiB3aWR0aD0iMTgiIGhlaWdodD0iMTYiIHJ4PSIyIi8+PGNpcmNsZSBjeD0iOSIgY3k9IjEwIiByPSIyIi8+PHBhdGggZD0iTTE1IDhoMk0xNSAxMmgyTTcgMTZoMTAiLz48L3N2Zz4="
)
SELF_QUESTION = re.compile(
    r"\b(who am i|my (profile|account|email|e-mail|name|details|info|card)|about me|qui suis[- ]je|mon (profil|compte|e-?mail|nom))\b",
    re.I,
)
COLORS = ["#4263eb", "#2f9e44", "#e8590c", "#ae3ec9", "#1098ad", "#d6336c", "#5c940d", "#f08c00"]
USER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
MAX_AVATAR = 150_000  # bytes of an uploaded (data:) profile picture shown on a card


# ------------------------------------------------------------------------------------------------
# Reading the reply
# ------------------------------------------------------------------------------------------------


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in value)
    return ""


def _json(text: str) -> Any:
    text = text.strip()
    start = min([i for i in (text.find("["), text.find("{")) if i != -1], default=-1)
    if start == -1:
        return None
    try:
        return json.JSONDecoder().raw_decode(text, start)[0]
    except ValueError:
        return None


def found_users(message: dict) -> list:
    """People the built-in search_users tool returned in this reply, in order, without repeats."""
    output = message.get("output") or []
    calls = {
        item.get("call_id")
        for item in output
        if isinstance(item, dict) and item.get("type") == "function_call" and item.get("name") == "search_users"
    }
    people, seen = [], set()
    for item in output:
        if not (isinstance(item, dict) and item.get("type") == "function_call_output" and item.get("call_id") in calls):
            continue
        result = _json(_text(item.get("output")))
        for person in result if isinstance(result, list) else []:
            if isinstance(person, dict) and isinstance(person.get("id"), str) and person["id"] not in seen:
                seen.add(person["id"])
                people.append(person)
    return people


# ------------------------------------------------------------------------------------------------
# Profile details: exactly what Open WebUI's own profile popup (GET /api/v1/users/{id}/info)
# shows any signed-in user: role, bio, status, groups, time zone, last activity.
# ------------------------------------------------------------------------------------------------


async def profile(user_id: str, valves) -> dict:
    out: dict = {}
    try:
        from open_webui.models.groups import Groups
        from open_webui.models.users import Users

        user = await Users.get_user_by_id(user_id)
        if user is None:
            return {}
        out["name"], out["email"], out["role"] = user.name, user.email, user.role
        if valves.SHOW_STATUS:
            last = getattr(user, "last_active_at", None)
            if isinstance(last, int) and last > 0:
                out["last_active_at"] = last
            expires = getattr(user, "status_expires_at", None)
            if not (isinstance(expires, int) and expires and expires < time.time()):
                emoji, message = getattr(user, "status_emoji", None), getattr(user, "status_message", None)
                if emoji or message:
                    out["status"] = f"{emoji or ''} {message or ''}".strip()[:80]
        if valves.SHOW_BIO and getattr(user, "bio", None):
            out["bio"] = str(user.bio).strip()[:160]
        if valves.SHOW_LOCAL_TIME and getattr(user, "timezone", None):
            out["timezone"] = str(user.timezone)[:64]
        image = getattr(user, "profile_image_url", None) or ""
        if (
            len(image) <= MAX_AVATAR
            and re.fullmatch(r"data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+", image)
        ):
            out["avatar"] = image
        if valves.SHOW_GROUPS:
            groups = await Groups.get_groups_by_member_id(user_id)
            out["groups"] = [g.name for g in groups][:8]
    except Exception:
        log.debug("user_cards: no profile details for %s", user_id, exc_info=True)
    return out


async def channels_enabled(request) -> bool:
    """Whether an administrator turned Channels on. Open WebUI 0.13 keeps the setting in its
    config store; older versions keep it on app.state.config."""
    try:
        from open_webui.config import Config

        return bool(await Config.get("channels.enable"))
    except Exception:
        pass
    try:
        return bool(request.app.state.config.ENABLE_CHANNELS)
    except Exception:
        return False


# ------------------------------------------------------------------------------------------------
# The cards
# ------------------------------------------------------------------------------------------------

ICONS = {
    "chat": '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/>',
    "mail": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
    "copy": '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
}


def _icon(name: str) -> str:
    return f'<svg viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>'


def _initials(name: str) -> str:
    parts = [p for p in re.split(r"\s+", name.strip()) if p]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()


def card(person: dict, *, me: bool = False, message: bool = False) -> str:
    e = lambda s: html.escape(str(s), quote=True)
    user_id = str(person.get("id") or "")
    name = str(person.get("name") or "Unknown").strip() or "Unknown"
    email = str(person.get("email") or "").strip()
    color = COLORS[int(hashlib.md5((user_id or name).encode()).hexdigest(), 16) % len(COLORS)]

    avatar = (
        f'<img class="av" src="{e(person["avatar"])}" alt="">'
        if person.get("avatar")
        else f'<div class="av" style="--c:{color}">{e(_initials(name))}</div>'
    )
    last = person.get("last_active_at")
    presence = f'<i class="dot" data-last="{last}"></i>' if isinstance(last, int) and last > 0 else ""

    tags = '<span class="tag you">You</span>' if me else ""
    if person.get("role") == "admin":
        tags += '<span class="tag">Admin</span>'

    lines = [f'<div class="mail" title="{e(email)}">{e(email) if email else "No email"}</div>']
    meta = []
    if isinstance(last, int) and last > 0:
        meta.append(f'<span class="seen" data-last="{last}"></span>')
    if person.get("timezone"):
        meta.append(f'<span class="local" data-tz="{e(person["timezone"])}">{_icon("clock")}<b></b></span>')
    if meta:
        lines.append(f'<div class="meta">{"".join(meta)}</div>')
    if person.get("status"):
        lines.append(f'<div class="status">{e(person["status"])}</div>')

    extra = ""
    if person.get("bio"):
        extra += f'<p class="bio">{e(person["bio"])}</p>'
    groups = person.get("groups") or []
    if groups:
        chips = "".join(f'<span class="chip">{e(g)}</span>' for g in groups[:3])
        if len(groups) > 3:
            chips += f'<span class="chip more">+{len(groups) - 3}</span>'
        extra += f'<div class="chips">{chips}</div>'

    buttons = []
    if message and not me and USER_ID.fullmatch(user_id):
        buttons.append(
            f'<button class="btn primary" type="button" data-open="{e(PREFIX)}/message/{e(user_id)}">'
            f'{_icon("chat")}<span>Message</span></button>'
        )
    if email:
        primary = "" if buttons else " primary"
        buttons.append(f'<button class="btn{primary}" type="button" data-mail="{e(email)}">{_icon("mail")}<span>Email</span></button>')
        buttons.append(
            f'<button class="btn icon" type="button" data-copy="{e(email)}" title="Copy email" aria-label="Copy email">'
            f'{_icon("copy")}<span class="sr">Copy</span></button>'
        )
    actions = f'<div class="actions">{"".join(buttons)}</div>' if buttons else ""

    return (
        f'<div class="card"><div class="top"><div class="avw">{avatar}{presence}</div>'
        f'<div class="who"><div class="name" title="{e(name)}"><span class="n">{e(name)}</span>{tags}</div>'
        f'{"".join(lines)}</div></div>{extra}{actions}</div>'
    )


PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<style>
:root{--bg:#fff;--line:#e6e6eb;--text:#1d1d1f;--muted:#6e6e76;--soft:#f3f3f6;--accent:#3b5bdb;--on:#2f9e44;--ring:#fff;--shadow:0 1px 2px rgba(0,0,0,.05)}
:root[data-theme=dark]{--bg:#1d1d22;--line:#30303a;--text:#ececf1;--muted:#a3a3ad;--soft:#2a2a32;--accent:#4c6ef5;--on:#51cf66;--ring:#1d1d22;--shadow:none}
:root[data-theme=oled]{--bg:#0b0b0d;--line:#26262c;--text:#ececf1;--muted:#a3a3ad;--soft:#18181c;--accent:#4c6ef5;--on:#51cf66;--ring:#0b0b0d;--shadow:none}
*{box-sizing:border-box}html,body{margin:0;background:transparent}
body{padding:2px 2px 6px;font:14px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--text)}
.title{margin:0 0 10px;font-size:12px;font-weight:600;color:var(--muted)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:12px;max-width:920px}
.card{min-width:0;padding:14px;border:1px solid var(--line);border-radius:16px;background:var(--bg);box-shadow:var(--shadow);display:flex;flex-direction:column;gap:10px}
.top{display:flex;gap:12px;align-items:center;min-width:0}
.avw{position:relative;flex:none}
.av{width:48px;height:48px;border-radius:50%;display:grid;place-items:center;color:#fff;font-weight:700;font-size:16px;object-fit:cover;
  background:linear-gradient(135deg,var(--c,#868e96),color-mix(in srgb,var(--c,#868e96) 68%,#000))}
.dot{position:absolute;right:0;bottom:1px;width:13px;height:13px;border-radius:50%;border:2.5px solid var(--ring);background:#adb5bd;display:none}
.dot.on{display:block;background:var(--on)}
.who{min-width:0;flex:1}
.name{font-weight:650;font-size:15px;display:flex;align-items:center;gap:6px;min-width:0}
.n{min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mail{font-size:13px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:1px}
.meta{display:flex;gap:2px 12px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin-top:3px}
.meta svg{width:12px;height:12px;vertical-align:-2px;margin-right:3px;fill:none;stroke:currentColor;stroke-width:2}
.seen.on{color:var(--on);font-weight:600}.local b{font-weight:500}
.status{font-size:12.5px;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bio{margin:0;font-size:13px;color:var(--muted);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.chips{display:flex;gap:6px;flex-wrap:wrap}
.chip{font-size:11.5px;padding:2px 9px;border-radius:999px;background:var(--soft);color:var(--muted);max-width:150px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tag{flex:none;font-size:11px;font-weight:600;padding:1px 8px;border-radius:999px;background:var(--soft);color:var(--muted)}
.tag.you{background:var(--accent);color:#fff}
.actions{display:flex;gap:8px}
.btn{flex:1;min-width:0;display:inline-flex;align-items:center;justify-content:center;gap:6px;height:32px;padding:0 8px;border-radius:10px;
  border:1px solid var(--line);background:var(--soft);color:var(--text);font:600 13px system-ui,sans-serif;cursor:pointer;white-space:nowrap}
.btn:hover{filter:brightness(.95)}.btn:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.btn svg{flex:none;width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.btn.icon{flex:none;width:36px;padding:0}.btn.icon .sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
.btn.icon.done{border-color:var(--on)}
.btn.done{color:var(--on)}.btn.primary.done{color:#fff}
.note{display:none;margin-top:10px;font-size:12px;color:var(--muted)}.note.show{display:block}
</style></head><body><div class="title">__TITLE__</div><div class="grid">__CARDS__</div>
<div class="note" role="status"></div>
<script>
// Theme: Open WebUI's own setting when this frame may read the page (iframe Sandbox Allow Same
// Origin), otherwise the system's, which is also what Open WebUI's "System" theme follows.
const root = document.documentElement, media = matchMedia("(prefers-color-scheme: dark)");
let host = null;
try { host = parent.document; void host.documentElement.className; } catch (e) { host = null; }
function theme() {
  let mode = media.matches ? "dark" : "light";
  if (host) {
    const c = host.documentElement.classList;
    mode = c.contains("dark") ? (c.contains("oled-dark") ? "oled" : "dark") : "light";
  }
  root.dataset.theme = mode;
}
theme();
media.addEventListener("change", theme);
if (host) new MutationObserver(theme).observe(host.documentElement, { attributes: true, attributeFilter: ["class"] });

// Activity and local time, kept current while the answer is open.
function ago(s) {
  const d = Math.max(0, Date.now() / 1000 - s);
  if (d < 180) return "Active now";
  if (d < 3600) return `Active ${Math.round(d / 60)} min ago`;
  if (d < 86400) return `Active ${Math.round(d / 3600)} h ago`;
  if (d < 86400 * 30) return `Active ${Math.round(d / 86400)} d ago`;
  return "Not active recently";
}
function tick() {
  for (const el of document.querySelectorAll("[data-last]")) {
    const on = Date.now() / 1000 - Number(el.dataset.last) < 180;
    if (el.classList.contains("dot")) { el.classList.toggle("on", on); el.title = ago(Number(el.dataset.last)); }
    else { el.textContent = ago(Number(el.dataset.last)); el.classList.toggle("on", on); }
  }
  for (const el of document.querySelectorAll("[data-tz]")) {
    try { el.querySelector("b").textContent = new Intl.DateTimeFormat([], { hour: "2-digit", minute: "2-digit", timeZone: el.dataset.tz }).format(new Date()) + " local time"; }
    catch (e) { el.remove(); }
  }
}
tick(); setInterval(tick, 30000);

// Size: Open WebUI sizes the frame to what this reports.
function size() { parent.postMessage({ type: "iframe:height", height: Math.ceil(document.body.getBoundingClientRect().height) + 4 }, "*"); }
addEventListener("load", size); new ResizeObserver(size).observe(document.body);

// Buttons. Open WebUI's embed frame may not open tabs or apps by itself, so links open through
// the page when it allows that; otherwise the note says what to do instead.
const note = document.querySelector(".note");
function say(text) { note.textContent = text; note.classList.add("show"); size(); setTimeout(() => { note.classList.remove("show"); size(); }, 7000); }
function flash(b, text, ok = true) {
  if (b.classList.contains("icon")) { b.classList.add("done"); b.title = text; setTimeout(() => { b.classList.remove("done"); b.title = "Copy email"; }, 1600); return; }
  const l = b.querySelector("span"), was = b.dataset.was || l.textContent;
  b.dataset.was = was; l.textContent = text; b.classList.toggle("done", ok);
  setTimeout(() => { l.textContent = was; b.classList.remove("done"); }, 1600);
}
function openVia(url, newTab) {
  if (host) {
    try {
      // No "noopener" feature: with it the browser reports even a successful tab as null.
      if (newTab) { const w = parent.open(url, "_blank"); if (w) { try { w.opener = null; } catch (e) {} return true; } }
      else { const a = host.createElement("a"); a.href = url; a.rel = "noopener"; host.body.appendChild(a); a.click(); a.remove(); return true; }
    } catch (e) {}
    try { parent.location.assign(url); return true; } catch (e) {}
  }
  try { const w = window.open(url, "_blank"); if (w) { try { w.opener = null; } catch (e) {} return true; } } catch (e) {}
  return false;
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) {}
  const t = document.createElement("textarea"); t.value = text; t.style.position = "fixed"; t.style.opacity = "0"; document.body.appendChild(t); t.select();
  let ok = false; try { ok = document.execCommand("copy"); } catch (e) {} t.remove(); return ok;
}
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("button"); if (!b) return;
  if (b.dataset.copy) {
    const ok = await copy(b.dataset.copy);
    flash(b, ok ? "Copied" : "Press Ctrl+C", ok);
    if (!ok) { const r = document.createRange(); r.selectNodeContents(b.closest(".card").querySelector(".mail")); getSelection().removeAllRanges(); getSelection().addRange(r); }
  } else if (b.dataset.mail) {
    if (!openVia("mailto:" + b.dataset.mail, false)) {
      const ok = await copy(b.dataset.mail); flash(b, ok ? "Copied" : "Blocked", ok);
      say("Your browser didn't let this card open your mail app" + (ok ? ", so the address was copied." : "."));
    }
  } else if (b.dataset.open) {
    if (openVia(b.dataset.open, true)) flash(b, "Opening…");
    else say("Use the Message link under the answer, or turn on Settings → Interface → iframe Sandbox Allow Same Origin to open it from the card.");
  }
});
</script></body></html>"""


def cards_page(cards: list, title: str) -> str:
    return PAGE.replace("__TITLE__", html.escape(title)).replace("__CARDS__", "".join(cards))


# ------------------------------------------------------------------------------------------------
# The Message link: finds or opens the direct-message channel with that person through Open
# WebUI's own channel code (so its checks apply), then shows it.
# ------------------------------------------------------------------------------------------------


def _mount(app) -> None:
    from fastapi import APIRouter
    from fastapi.responses import HTMLResponse, RedirectResponse

    router = APIRouter(prefix=PREFIX)

    def page(title: str, text: str, code: int) -> HTMLResponse:
        body = (
            "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>User Cards</title>"
            "<style>body{font:15px/1.5 system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;margin:0;padding:20px}"
            "@media(prefers-color-scheme:dark){body{background:#111;color:#eee}a{color:#91a7ff}}main{max-width:420px}</style>"
            f"<main><h3>{html.escape(title)}</h3><p>{html.escape(text)}</p><p><a href='/'>Back to Open WebUI</a></p></main>"
        )
        return HTMLResponse(
            body, status_code=code, headers={"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"}
        )

    @router.get("/message/{user_id}")
    async def message(request: Request, user_id: str):
        from fastapi import BackgroundTasks, HTTPException, Response
        from open_webui.utils.auth import get_current_user

        if not USER_ID.fullmatch(user_id):
            return page("Not found", "This link isn't valid.", 404)
        try:
            me = await get_current_user(request, Response(), BackgroundTasks(), None)
        except HTTPException:
            me = None
        if me is None or getattr(me, "role", None) not in ("user", "admin"):
            return RedirectResponse(f"/auth?redirect={PREFIX}/message/{user_id}", status_code=302)
        if user_id == me.id:
            return page("That's you", "You can't send a direct message to yourself.", 400)
        if not await channels_enabled(request):
            return page("Channels are off", "Direct messages need Channels, which an administrator can turn on in the admin settings.", 403)
        try:
            from open_webui.models.users import Users
            from open_webui.routers.channels import get_dm_channel_by_user_id

            if await Users.get_user_by_id(user_id) is None:
                return page("Not found", "This person isn't on Open WebUI any more.", 404)
            channel = await get_dm_channel_by_user_id(request=request, user_id=user_id, user=me, db=None)
        except HTTPException as error:
            return page("Not allowed", str(error.detail or "You can't message this person."), error.status_code)
        except Exception:
            log.exception("user_cards: could not open the direct message")
            return page("Something went wrong", "The conversation couldn't be opened. Try again from Channels.", 500)
        if channel is None or not getattr(channel, "id", None):
            return page("Not available", "This conversation couldn't be opened.", 404)
        return RedirectResponse(f"/channels/{channel.id}", status_code=302)

    routes = app.router.routes
    routes[:] = [r for r in routes if getattr(r, "user_cards_route", False) is not True]
    before = len(routes)
    app.include_router(router)
    added = routes[before:]
    for route in added:
        route.user_cards_route = True
    spa = next((i for i, r in enumerate(routes) if getattr(r, "name", None) == "spa-static-files"), None)
    if spa is not None and added:  # ahead of Open WebUI's catch-all "/" mount
        del routes[before:]
        routes[spa:spa] = added


def mount(app=None) -> bool:
    app = app or getattr(sys.modules.get("open_webui.main"), "app", None)
    if app is None:
        return False
    try:
        _mount(app)
        return True
    except Exception:
        log.warning("user_cards: could not add the Message route", exc_info=True)
        return False


# ------------------------------------------------------------------------------------------------
# The filter
# ------------------------------------------------------------------------------------------------


class Filter:
    class Valves(BaseModel):
        SHOW_MY_CARD: str = Field(default="auto", description="Your own card: 'auto' (when you ask about yourself), 'always' (every answer) or 'never'.")
        MAX_CARDS: int = Field(default=12, ge=1, le=50, description="Most cards shown with one answer.")
        MESSAGE_BUTTON: bool = Field(default=True, description="A Message button that opens a direct message with the person (needs Channels on).")
        MESSAGE_LINKS_IN_ANSWER: bool = Field(default=True, description="Also add Message links under the answer, for browsers where the card can't open them.")
        SHOW_STATUS: bool = Field(default=True, description="Show activity (active now / last seen) and the person's custom status.")
        SHOW_GROUPS: bool = Field(default=True, description="Show the groups the person is in.")
        SHOW_BIO: bool = Field(default=True, description="Show the first lines of the person's bio.")
        SHOW_LOCAL_TIME: bool = Field(default=True, description="Show the person's local time, from their time zone.")
        GUIDE_MODEL: bool = Field(default=True, description="Tell the model to use the built-in Users tool (search_users) for questions about people.")

    def __init__(self):
        self.valves = self.Valves()
        self.toggle = True  # a switch in the chat's + menu, like a tool
        self.icon = ICON
        self._mounted = mount()

    async def inlet(self, body: dict, __request__=None) -> dict:
        if not self._mounted and __request__ is not None:
            self._mounted = mount(__request__.app)
        if self.valves.GUIDE_MODEL:
            hint = (
                "When the user asks about a person (a colleague, a name, an email, who someone is), use the "
                "search_users tool. Each person found is shown to the user as a contact card with their name, "
                "email, status and buttons, attached to your answer. So reply with one short sentence (for "
                "example how many people you found, or which one seems to match). Do not list the names or "
                "emails again, do not write mention tokens such as <@U:...>, and do not say where the cards appear."
            )
            messages = body.setdefault("messages", [])
            if messages and messages[0].get("role") == "system" and isinstance(messages[0].get("content"), str):
                messages[0]["content"] += "\n\n" + hint
            else:
                messages.insert(0, {"role": "system", "content": hint})
        return body

    async def outlet(self, body: dict, __user__: Optional[dict] = None, __event_emitter__=None, __request__=None) -> dict:
        try:
            messages = body.get("messages") or []
            reply = next((m for m in reversed(messages) if m.get("role") == "assistant"), None)
            question = next((_text(m.get("content")) for m in reversed(messages) if m.get("role") == "user"), "")
            if reply is None or __event_emitter__ is None:
                return body
            v = self.valves
            me_id = (__user__ or {}).get("id")
            message = bool(v.MESSAGE_BUTTON and __request__ is not None and await channels_enabled(__request__))
            people = []
            for person in found_users(reply)[: v.MAX_CARDS]:
                people.append({**person, **(await profile(person["id"], v)), "id": person["id"]})
            cards = [card(p, message=message, me=p["id"] == me_id) for p in people]
            mode = (v.SHOW_MY_CARD or "auto").lower()
            if __user__ and me_id not in {p["id"] for p in people} and (
                mode == "always" or (mode == "auto" and SELF_QUESTION.search(question))
            ):
                me = {"id": me_id, "name": __user__.get("name"), "email": __user__.get("email")}
                me.update(await profile(str(me_id), v))
                cards.insert(0, card(me, me=True))
            if not cards:
                return body
            title = f"{len(people)} {'person' if len(people) == 1 else 'people'} found" if people else "Your profile"
            await __event_emitter__({"type": "embeds", "data": {"embeds": [cards_page(cards, title)]}})
            others = [p for p in people if p["id"] != me_id and USER_ID.fullmatch(p["id"])]
            if message and v.MESSAGE_LINKS_IN_ANSWER and others:
                def label(p):
                    return re.sub(r"[\[\]()\\*_`<>]", "", str(p.get("name") or "")).strip() or "this person"

                links = " · ".join(f"[{label(p)}]({PREFIX}/message/{p['id']})" for p in others)
                line = f"💬 Message: {links}"
                reply["content"] = (reply.get("content") or "").rstrip() + "\n\n" + line
                # With native tool calling the reply is drawn from its output items, not content.
                output = reply.get("output")
                if isinstance(output, list) and output:
                    output.append(
                        {
                            "type": "message",
                            "id": f"msg_user_cards_{len(output)}",
                            "status": "completed",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": line}],
                        }
                    )
        except Exception:
            log.warning("user_cards: cards not shown", exc_info=True)  # a card must never break the answer
        return body
