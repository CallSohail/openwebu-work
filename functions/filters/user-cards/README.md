# User Cards for Open WebUI

Shows people as cards under the answer: initials, name, email (click to write), role and `@mention` token. It works with Open WebUI's built-in **Users** tool (`search_users`): ask "who is Marie?" or "find the people in the design team" and every person the model found appears as a card. Ask "what's my email?" and your own card appears.

Version 1.0.0. Filter Function. Requires Open WebUI 0.13.0 or later.

## Install

1. **Admin Panel → Functions → +**, paste `user_cards.py`, save, switch it on.
2. Enable it on your models (Workspace → Models → a model → Filters), or make it Global.
3. Make sure the built-in **Users** tool is on for the model (Workspace → Models → a model → Builtin Tools → Users) and that the model uses native function calling.
4. In a chat, open **+** and switch on **User Cards**. It's a toggle, so each person decides.

## Prompts to try

- `Who is Marie?`
- `Find the email of everyone called Paul.`
- `Show me the people whose email ends with @example.org.`
- `What's my name and email?`

## Valves

| Valve | Default | Purpose |
| --- | --- | --- |
| `SHOW_MY_CARD` | `auto` | Your own card: `auto` (when you ask about yourself), `always`, or `never` |
| `MAX_CARDS` | 12 | Most cards under one answer |
| `SHOW_ROLE` | on | Show the role on your own card |
| `GUIDE_MODEL` | on | Tell the model to use `search_users` for questions about people |

## Privacy

It shows only what Open WebUI's own Users tool returns to that person (name, email, mention), plus your own details on your card. Every value is escaped, and the cards are drawn in Open WebUI's sandboxed embed frame.
