# Excalidraw Whiteboard for Open WebUI

A shared whiteboard in every chat. Ask for a diagram and an Excalidraw editor opens in the Artifacts panel with the model's drawing in it. You move things, add notes and paste images; the model reads your changes and keeps drawing on the same board. Both sides stay in sync, and the board is saved with the chat.

Version 1.0.0. Filter Function with a companion Tool. Requires Open WebUI 0.13.0 or later; tested on 0.13.5 with SQLite and PostgreSQL.

| The model draws, you edit | Mermaid, read back by the model | Read only, dark theme |
| --- | --- | --- |
| ![A service map drawn by the model in the Artifacts panel: API and Database boxes joined by an arrow labelled "reads".](screenshots/drawn.png) | ![A Mermaid flowchart turned into editable shapes, beside the model's read_whiteboard result.](screenshots/mermaid.png) | ![The same board opened by someone who may only read it, in Open WebUI's dark theme, with a "Read only" label.](screenshots/read-only-dark.png) |

Based on [Excalidraw 3.2.0 by Zaven](https://github.com/zmnatz/open-webui-plugin-protocol/tree/main/examples/plugins/excalidraw) (MIT). Rewritten and extended; both copyright notices are kept in the file. It installs under its own names (`excalidraw_whiteboard`, `/excalidraw-whiteboard`), so it can run next to the original, and it opens drawings made with the original.

## What the model can do

| Tool | What it does |
| --- | --- |
| `show_whiteboard` | Opens the board for the user, with the first elements. Creates it on first use. |
| `read_whiteboard` | The board as the user sees it now, compact: labels, arrow ends, bounds, and any Mermaid error first. |
| `update_whiteboard` | Adds elements or changes existing ones by id. A change can name only what changes: `{"id": "api", "backgroundColor": "#ffc9c9"}`. |
| `replace_whiteboard` | Starts over. |
| `delete_from_whiteboard` | Removes elements by id, with their text, and unhooks arrows that pointed at them. |
| `add_mermaid_diagram` | Draws a Mermaid diagram as editable shapes. Flowcharts and sequence diagrams become boxes and arrows; other types become a picture. |
| `undo_whiteboard` | Takes back the model's last change (up to 10 steps), for example after a `replace_whiteboard` the user didn't want. |

## What you can do

- Draw, move, resize and restyle anything, with the full Excalidraw editor.
- Paste or drop images. They are kept in Open WebUI's file storage and come back when the chat is reopened.
- Export as PNG or SVG from the menu.
- See what's happening in the corner: *Saved*, *Saving…*, *Updated by the assistant*, *Offline: your changes will be saved when the connection is back*, *Read only*.
- Keep working when the connection drops. Edits are kept and saved as soon as it is back.

People who can only read a chat (an admin looking at someone's chat, or a shared chat) get the board in view mode and can't change it.

## Install

1. **Admin Panel → Functions → +**, paste `excalidraw_whiteboard.py`, save.
2. Turn it on and make it **Global** (in its menu in the Functions list), so every model can open the board. (Or leave it off globally and enable it on the models that should draw.)
3. The tool **Excalidraw Whiteboard** appears in Workspace → Tools by itself. Enable it on the models that should draw (Workspace → Models → a model → Tools), or let people pick it from the chat's **+** menu.
4. Use **native function calling** for those models (Advanced Params → Function Calling → Native, the default in 0.13).
5. Turn on **iframe Sandbox Allow Same Origin**: Settings → Interface for one person, or the default interface settings for everyone. Without it, the panel can't tell who you are and shows a page explaining this setting.

> That setting lets every artifact run with Open WebUI's address, not only this one. Use it where you trust what your models put into artifacts. The whiteboard's own page carries a strict Content Security Policy.

When the function is turned off or deleted, its tool is removed and its pages stop answering. Turning it on again reinstalls the tool.

### Where the editor's code comes from

The editor (Excalidraw, React and the Mermaid converter, about 22 MB with fonts) loads in this order:

1. **`ASSETS_URL`**: a web address where you host the files.
2. **A folder on the server**: `<DATA_DIR>/excalidraw-whiteboard`, or the `ASSETS_DIR` valve. The function serves it itself, so a server without internet access needs nothing else, and nothing is loaded from a third party.
3. **esm.sh**, a public CDN, when neither is set up.

To fill the folder, build it once (Node 18+, npm registry access):

```bash
cd self-host && ./build.sh
```

Then copy `self-host/dist/` to `<DATA_DIR>/excalidraw-whiteboard/` on the Open WebUI server. In Docker, `DATA_DIR` is `/app/backend/data`, so:

```bash
docker cp self-host/dist/. open-webui:/app/backend/data/excalidraw-whiteboard/
```

The build also points Excalidraw's built-in font fallback at the same folder, so a self-hosted editor never contacts esm.sh. We recommend self-hosting for production: with the iframe setting on, the editor runs with Open WebUI's address, and code from a CDN would run there too.

## Admin Valves

| Valve | Default | Purpose |
| --- | --- | --- |
| `INSTALL_TOOL` | on | Keep the companion tool installed while the function is on |
| `SESSION_TOKEN_HOURS` | 12 | How long an open editor's access lasts before it renews it from the person's session |
| `POLL_SECONDS` | 1.5 | How often an open editor checks for the model's changes (10 s or more in a hidden tab) |
| `MAX_ELEMENTS` | 5000 | Most elements in one drawing |
| `MAX_DRAWING_KB` | 2048 | Largest drawing kept in the chat (images are stored separately) |
| `UNDO_STEPS` | 10 | How many of the model's changes `undo_whiteboard` can take back; 0 turns undo off |
| `ALLOW_IMAGES` | on | Pasted and dropped images |
| `MAX_IMAGE_MB` | 4 | Largest image |
| `MAX_IMAGES` | 50 | Most images in one drawing |
| `ALLOW_EMBEDS` | off | Web embeds (YouTube and the like). Off: they are removed |
| `ASSETS_URL` | empty | Where you host the editor's files |
| `ASSETS_DIR` | empty | Folder with the editor's files; empty means `<DATA_DIR>/excalidraw-whiteboard` |

Access to the tool is Open WebUI's own: it is created readable by every signed-in user, and any restriction you set on it in Workspace → Tools is kept.

## How it works

![Excalidraw Whiteboard architecture](diagrams/architecture.svg)

- **One file, two roles.** Open WebUI loads it as a Filter. That copy serves the editor, adds it to the reply in which a whiteboard tool ran (once per chat), and installs the same file as the tool `excalidraw_whiteboard`. An event sink keeps the tool in step when the function is updated, turned off or deleted.
- **Storage.** The drawing lives in the chat's `meta` under its own key, so it is deleted with the chat. Only that key is written, in place, with a compare-and-swap on the drawing's version. Several tabs, the model and several workers or replicas can write at the same moment without losing anyone's change. Undo steps sit under a second key; images go to Open WebUI's file storage.
- **Merging.** The editor sends the version its edit was made from. Anything that changed on the server since then keeps the server's copy, and everything else takes the editor's. Fields Excalidraw rewrites by itself (z-order index, version stamps) don't count as changes.
- **Access.** The page needs the person's Open WebUI session and access to the chat: writers can edit, readers can look. Its API calls carry a token bound to the chat, the person and the mode. Access is checked again every 30 seconds, so unsharing a chat also ends an open editor. An expired token is renewed from the session without a reload.
- **Polling.** The editor asks for the drawing's version every 1.5 s. That query reads one number from the database, not the drawing.

## Security

- Every element is checked on the server: unknown types, deleted elements, odd ids and embeds (unless allowed) are dropped, and links other than `http(s)` and `mailto` are removed.
- Images must really be PNG, JPEG, GIF, WebP, BMP, AVIF or SVG, checked from their bytes and not their name. They are served with a sandboxing CSP, so an SVG opened on its own can't run scripts.
- Saves and images are size-limited before they are read into memory (413), and the drawing has element and size limits.
- The editor page sends `Content-Security-Policy` with a per-page nonce, `default-src 'none'`, no `eval`, no frames (unless embeds are allowed), `frame-ancestors 'self'` and `no-referrer`.
- The asset route refuses every path outside its folder.

## What changed from the original

| Area | Original 3.2.0 | This version |
| --- | --- | --- |
| Concurrent writers | Lock inside one process | Compare-and-swap in the database: safe across workers and replicas |
| Images | Not saved: gone after a reload | Stored in Open WebUI's file storage, deleted with the chat |
| Drawing size | No limit; deleted elements can pile up | Element and size limits; deleted elements dropped |
| Model changes to a drawn element | Same element version, so the editor can keep showing the old look | Version bumped so it is redrawn; a change may name only the fields it changes |
| Deleting a shape | Arrows kept pointing at it | Arrows, frames and bound text unhooked |
| Read-only viewers | Couldn't open the board | View mode |
| Without the iframe setting | A raw 401 error in the panel | A page that says which setting to turn on |
| Editor code | esm.sh, or a second web server you run | Served by the function from a folder, or your URL, or esm.sh; strict CSP |
| Access after unsharing | Token valid for up to 12 h | Re-checked every 30 s; token renewed from the session |
| Text written by the model | Measured before the hand-drawn font loads, can come out cut off | Measured once the fonts have loaded; wrongly measured text is fixed |
| Polling | Reads the whole drawing | Reads one number |
| Mermaid, undo, status, offline, theme | — | Added |

## Tests

```bash
python -m pip install "pydantic>=2,<3" "sqlalchemy[asyncio]>=2" aiosqlite pytest
python -m pytest -q tests/test_excalidraw_whiteboard.py
```

The 56 unit tests cover the element checks, merging and rebasing, unhooking on delete, limits, the model's view, Mermaid bookkeeping, image sniffing, tokens, undo, the filter's outlet, the page's escaping and CSP, and the real SQL against a real SQLite database (with `WB_PG_URL=postgresql+asyncpg://…`, against PostgreSQL too). That includes two writers that both read the same version.

`tests/e2e.mjs` runs 61 checks in Chromium against a real Open WebUI 0.13.5, seeded by `tests/seed.py` with `tests/fake_model.py` as the model (each `CALL tool {json}` line in a message becomes a real tool call). The checks cover:

- the model drawing, the editor opening and converting, and live updates;
- the user drawing and the model reading it;
- stale and simultaneous saves (12 at once);
- replace, undo and delete;
- Mermaid, including a broken diagram;
- images, including a renamed script;
- outsiders, no session, tampered tokens, read-only admins and the dark theme;
- unsafe links, embeds, oversized saves and path traversal;
- going offline;
- turning the function off and on;
- deleting the chat with its images.

[Changelog](CHANGELOG.md)
