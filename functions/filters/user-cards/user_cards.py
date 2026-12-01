"""
title: User Cards
author: CallSohail
author_url: https://github.com/CallSohail/openwebu-work
version: 1.0.0
required_open_webui_version: 0.13.0
license: MIT
description: Shows people as cards (name, email, role, @mention) under the answer. Works with Open WebUI's built-in Users tool (search_users), and shows your own card when you ask about yourself. Turn it on from the chat's + menu.
"""

import hashlib
import html
import json
import re
from typing import Any, Optional

from pydantic import BaseModel, Field

ICON = (
    "data:image/svg+xml;base64,"
    "PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0ibm9uZSIgc3Ryb2tlPSJjdXJyZW50Q29sb3IiIHN0cm9rZS13aWR0aD0iMiIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIj48cmVjdCB4PSIzIiB5PSI0IiB3aWR0aD0iMTgiIGhlaWdodD0iMTYiIHJ4PSIyIi8+PGNpcmNsZSBjeD0iOSIgY3k9IjEwIiByPSIyIi8+PHBhdGggZD0iTTE1IDhoMk0xNSAxMmgyTTcgMTZoMTAiLz48L3N2Zz4="
)
SELF_QUESTION = re.compile(
    r"\b(who am i|my (profile|account|email|e-mail|name|details|info)|about me|qui suis[- ]je|mon (profil|compte|e-?mail|nom))\b",
    re.I,
)
COLORS = ["#4a6cf7", "#2f9e44", "#e8590c", "#ae3ec9", "#1098ad", "#d6336c", "#5c940d", "#f59f00"]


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
    """People returned by the built-in search_users tool in this reply, in order, without repeats."""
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
            if isinstance(person, dict) and person.get("id") and person["id"] not in seen:
                seen.add(person["id"])
                people.append(person)
    return people


def _initials(name: str) -> str:
    parts = [p for p in re.split(r"\s+", name.strip()) if p]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()


def card(person: dict, *, me: bool = False) -> str:
    name = str(person.get("name") or "Unknown")
    email = str(person.get("email") or "")
    color = COLORS[int(hashlib.md5(str(person.get("id", name)).encode()).hexdigest(), 16) % len(COLORS)]
    e = lambda s: html.escape(str(s), quote=True)
    rows = []
    if email:
        rows.append(f'<a class="row" href="mailto:{e(email)}" target="_blank" rel="noopener">✉ {e(email)}</a>')
    if person.get("role"):
        rows.append(f'<span class="row">● {e(str(person["role"]).capitalize())}</span>')
    if person.get("mention"):
        rows.append(f'<code class="row">{e(person["mention"])}</code>')
    badge = '<span class="me">You</span>' if me else ""
    return (
        f'<div class="card"><div class="av" style="background:{color}">{e(_initials(name))}</div>'
        f'<div class="body"><div class="name">{e(name)} {badge}</div>{"".join(rows)}</div></div>'
    )


def cards_page(cards: list, title: str) -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
:root{{color-scheme:light dark}}
body{{margin:0;padding:4px;font:14px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:transparent;color:#1d1d1f}}
@media (prefers-color-scheme:dark){{body{{color:#e8e8ed}}.card{{background:#1f1f24!important;border-color:#34343c!important}}code{{background:#2b2b33!important}}}}
h4{{margin:0 0 8px;font-size:12px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;opacity:.6}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:10px}}
.card{{display:flex;gap:12px;align-items:center;padding:12px 14px;border:1px solid #e4e4e8;border-radius:14px;background:#fff}}
.av{{flex:none;width:44px;height:44px;border-radius:50%;display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:16px}}
.body{{min-width:0;display:flex;flex-direction:column;gap:2px}}
.name{{font-weight:650;font-size:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.row{{font-size:12.5px;opacity:.8;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:inherit;text-decoration:none}}
a.row:hover{{text-decoration:underline;opacity:1}}
code{{font:12px ui-monospace,monospace;background:#f1f1f4;border-radius:6px;padding:1px 6px;align-self:flex-start}}
.me{{font-size:11px;font-weight:600;color:#fff;background:#4a6cf7;border-radius:999px;padding:1px 7px;margin-left:4px;vertical-align:2px}}
</style></head><body><h4>{html.escape(title)}</h4><div class="grid">{"".join(cards)}</div>
<script>
function size(){{parent.postMessage({{type:"iframe:height",height:document.documentElement.scrollHeight}},"*")}}
addEventListener("load",size);new ResizeObserver(size).observe(document.body);
</script></body></html>"""


class Filter:
    class Valves(BaseModel):
        SHOW_MY_CARD: str = Field(
            default="auto",
            description="Your own card: 'auto' (when you ask about yourself), 'always' (every answer) or 'never'.",
        )
        MAX_CARDS: int = Field(default=12, ge=1, le=50, description="Most cards shown under one answer.")
        SHOW_ROLE: bool = Field(default=True, description="Show the person's role (user/admin) on your own card.")
        GUIDE_MODEL: bool = Field(
            default=True,
            description="Tell the model to use the built-in Users tool (search_users) for questions about people.",
        )

    def __init__(self):
        self.valves = self.Valves()
        self.toggle = True  # a switch in the chat's + menu, like a tool
        self.icon = ICON

    async def inlet(self, body: dict, __user__: Optional[dict] = None) -> dict:
        if self.valves.GUIDE_MODEL:
            hint = (
                "When the user asks about a person (a colleague, a name, an email, who someone is), use the "
                "search_users tool. Their details are shown as cards under your answer, so answer briefly and "
                "don't repeat the emails in a table."
            )
            messages = body.setdefault("messages", [])
            if messages and messages[0].get("role") == "system" and isinstance(messages[0].get("content"), str):
                messages[0]["content"] += "\n\n" + hint
            else:
                messages.insert(0, {"role": "system", "content": hint})
        return body

    async def outlet(self, body: dict, __user__: Optional[dict] = None, __event_emitter__=None) -> dict:
        try:
            messages = body.get("messages") or []
            reply = next((m for m in reversed(messages) if m.get("role") == "assistant"), None)
            question = next((_text(m.get("content")) for m in reversed(messages) if m.get("role") == "user"), "")
            if reply is None or __event_emitter__ is None:
                return body
            people = found_users(reply)[: self.valves.MAX_CARDS]
            cards = [card(p) for p in people]
            mode = (self.valves.SHOW_MY_CARD or "auto").lower()
            if __user__ and (mode == "always" or (mode == "auto" and SELF_QUESTION.search(question))):
                me = {
                    "id": __user__.get("id"),
                    "name": __user__.get("name"),
                    "email": __user__.get("email"),
                    **({"role": __user__.get("role")} if self.valves.SHOW_ROLE else {}),
                }
                cards.insert(0, card(me, me=True))
            if not cards:
                return body
            title = f"{len(people)} {'person' if len(people) == 1 else 'people'} found" if people else "Your profile"
            await __event_emitter__({"type": "embeds", "data": {"embeds": [cards_page(cards, title)]}})
        except Exception as error:  # a card must never break the answer
            print(f"user_cards: {error}")
        return body
