"""
title: User Cards
author: CallSohail
author_url: https://github.com/CallSohail/openwebu-work
version: 1.1.0
required_open_webui_version: 0.13.0
license: MIT
description: Shows people as contact cards (name, email, Email and Copy buttons) with the answer. Works with Open WebUI's built-in Users tool (search_users), and shows your own card when you ask about yourself. Turn it on from the chat's + menu.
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
    name = str(person.get("name") or "Unknown").strip() or "Unknown"
    email = str(person.get("email") or "").strip()
    color = COLORS[int(hashlib.md5(str(person.get("id", name)).encode()).hexdigest(), 16) % len(COLORS)]
    e = lambda s: html.escape(str(s), quote=True)
    tags = '<span class="tag you">You</span>' if me else ""
    if me and person.get("role"):
        tags += f'<span class="tag">{e(str(person["role"]).capitalize())}</span>'
    actions = ""
    if email:
        actions = (
            f'<div class="actions"><a class="btn primary" href="mailto:{e(email)}" target="_blank" rel="noopener">'
            '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/></svg>Email</a>'
            f'<button class="btn" type="button" data-copy="{e(email)}">'
            '<svg viewBox="0 0 24 24"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg><span>Copy</span></button></div>'
        )
    return (
        f'<div class="card"><div class="top"><div class="av" style="--c:{color}">{e(_initials(name))}</div>'
        f'<div class="who"><div class="name" title="{e(name)}"><span class="n">{e(name)}</span>{tags}</div>'
        f'<div class="mail" title="{e(email)}">{e(email) if email else "No email"}</div></div></div>{actions}</div>'
    )


def cards_page(cards: list, title: str) -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
:root{{color-scheme:light dark;--bg:#fff;--line:#e6e6eb;--text:#1d1d1f;--muted:#6e6e76;--soft:#f4f4f6;--accent:#3b5bdb}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1c1c21;--line:#2f2f37;--text:#ececf1;--muted:#a0a0aa;--soft:#2a2a31;--accent:#748ffc}}}}
*{{box-sizing:border-box}}html,body{{margin:0;background:transparent}}
body{{padding:2px 2px 6px;font:14px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--text)}}
.title{{margin:0 0 10px;font-size:12px;font-weight:600;color:var(--muted)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px;max-width:900px}}
.card{{min-width:0;padding:14px;border:1px solid var(--line);border-radius:16px;background:var(--bg);
  display:flex;flex-direction:column;gap:12px;box-shadow:0 1px 2px rgba(0,0,0,.04)}}
.top{{display:flex;gap:12px;align-items:center;min-width:0}}
.av{{flex:none;width:46px;height:46px;border-radius:50%;display:grid;place-items:center;color:#fff;font-weight:700;font-size:16px;
  background:linear-gradient(135deg,var(--c),color-mix(in srgb,var(--c) 70%,#000))}}
.who{{min-width:0;flex:1}}
.name{{font-weight:650;font-size:15px;display:flex;align-items:center;gap:6px;min-width:0}}
.n{{min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.mail{{font-size:13px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:1px}}
.tag{{flex:none;font-size:11px;font-weight:600;padding:1px 8px;border-radius:999px;background:var(--soft);color:var(--muted)}}
.tag.you{{background:var(--accent);color:#fff}}
.actions{{display:flex;gap:8px}}
.btn{{flex:1;display:inline-flex;align-items:center;justify-content:center;gap:6px;height:32px;padding:0 10px;border-radius:10px;
  border:1px solid var(--line);background:var(--soft);color:var(--text);font:600 13px system-ui,sans-serif;cursor:pointer;text-decoration:none}}
.btn:hover{{filter:brightness(.96)}}.btn.primary{{background:var(--accent);border-color:var(--accent);color:#fff}}
.btn svg{{width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}}
.btn.done{{color:#2f9e44}}
</style></head><body><div class="title">{html.escape(title)}</div><div class="grid">{"".join(cards)}</div>
<script>
function size(){{parent.postMessage({{type:"iframe:height",height:Math.ceil(document.body.getBoundingClientRect().height)+4}},"*")}}
addEventListener("load",size);new ResizeObserver(size).observe(document.body);
async function copy(text){{
  try{{await navigator.clipboard.writeText(text);return true}}catch(e){{}}
  const t=document.createElement("textarea");t.value=text;t.style.position="fixed";t.style.opacity="0";document.body.appendChild(t);t.select();
  let ok=false;try{{ok=document.execCommand("copy")}}catch(e){{}}t.remove();return ok}}
document.addEventListener("click",async(ev)=>{{
  const b=ev.target.closest("[data-copy]");if(!b)return;
  const label=b.querySelector("span"),ok=await copy(b.dataset.copy);
  label.textContent=ok?"Copied":"Press Ctrl+C";b.classList.toggle("done",ok);
  if(!ok){{const r=document.createRange();r.selectNodeContents(b.closest(".card").querySelector(".mail"));getSelection().removeAllRanges();getSelection().addRange(r)}}
  setTimeout(()=>{{label.textContent="Copy";b.classList.remove("done")}},1600)}});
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
                "search_users tool. Each person found is shown to the user as a contact card with their name, "
                "email and buttons, attached to your answer. So reply with one short sentence (for example how "
                "many people you found, or which one seems to match). Do not list the names or emails again, do "
                "not write mention tokens such as <@U:...>, and do not say where the cards appear."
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
