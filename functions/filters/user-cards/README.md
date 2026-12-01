# User Cards for Open WebUI

People as contact cards with the answer. Ask "who is Marie?" or "find everyone in the design team": each person Open WebUI's built-in **Users** tool finds appears as a card with their name, email, activity, local time, status, bio and groups, plus **Message**, **Email** and **Copy** buttons. Ask "what's my email?" and your own card appears.

Version 2.0.0. Filter Function. Requires Open WebUI 0.13.0 or later; tested on 0.13.5.

| Light | Dark |
| --- | --- |
| ![A contact card in light mode: avatar, name, email, "Active 6 min ago", local time, bio, a group chip, and Message, Email and Copy buttons.](screenshots/light.png) | ![The same card in Open WebUI's dark theme.](screenshots/dark.png) |

## What's on a card

- **Name, email, avatar:** the person's uploaded picture, or their initials.
- **Admin** and **You** badges.
- **Activity:** a green dot and "Active now", or "Active 2 h ago".
- **Local time,** from the person's time zone, kept current while the answer is open.
- **Custom status** (emoji and text) and the first lines of their **bio**.
- **Groups** they belong to (up to 3, then "+N").
- **Buttons:**
  - **Message** opens a direct message with them in Channels.
  - **Email** opens your mail app.
  - **Copy** copies the address.

It shows only what Open WebUI's own profile popup already shows any signed-in user. Internal `<@U:…>` ids are never shown.

## Theme

The cards follow Open WebUI's theme (light, dark, OLED) and switch live when you change it. This works when **iframe Sandbox Allow Same Origin** is on (Settings → Interface). With it off, the cards follow the system theme, which is what Open WebUI's **System** setting follows too.

## Install

1. **Admin Panel → Functions → +**: paste `user_cards.py`, save, switch it on.
2. **Workspace → Models → a model → Edit**:
   - tick **User Cards** under Filters;
   - tick **Users** under Builtin Tools;
   - set Function Calling to **Native**.
3. In a new chat, open **+** and switch on **User Cards** (it's a toggle, so each person decides).
4. For the **Message** button: turn **Channels** on in the admin settings.

Open WebUI shows these cards in a sealed frame that can't open tabs or apps by itself:
- With **iframe Sandbox Allow Same Origin** on, the buttons open things through the page.
- With it off, use the **💬 Message** links added under the answer. **Email** copies the address if the mail app can't be opened.

## Prompts to try

- `Who is [First Last]?`
- `Find the email of everyone called [First name].`
- `Show me the people whose email ends with @[your-domain]`
- `What's my name and email?`

## Valves

| Valve | Default | Purpose |
| --- | --- | --- |
| `SHOW_MY_CARD` | `auto` | Your own card: `auto` (when you ask about yourself), `always`, or `never` |
| `MAX_CARDS` | 12 | Most cards with one answer |
| `MESSAGE_BUTTON` | on | The Message button (needs Channels) |
| `MESSAGE_LINKS_IN_ANSWER` | on | Message links under the answer, for when the card can't open them |
| `SHOW_STATUS` | on | Activity and custom status |
| `SHOW_GROUPS` | on | Group chips |
| `SHOW_BIO` | on | The first lines of the bio |
| `SHOW_LOCAL_TIME` | on | The person's local time |
| `GUIDE_MODEL` | on | Tell the model to use `search_users` and answer in one short sentence |

## How Message works

The function adds one route, `/user-cards/message/<user id>`. It uses your Open WebUI session, so a signed-out visitor goes to the sign-in page. It then calls Open WebUI's own direct-message code, so the same Channels checks apply. That code finds or creates the conversation, and you land on it. Messaging yourself, a bad id, and Channels being off each get a short explanation page.
