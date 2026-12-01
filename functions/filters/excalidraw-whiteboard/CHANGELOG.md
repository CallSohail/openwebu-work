# Excalidraw Whiteboard Changelog

All notable changes to Excalidraw Whiteboard are documented here.
This project follows [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-01

First version. Based on Excalidraw 3.2.0 by Zaven (MIT), rewritten as one file that installs as a global Filter and keeps its companion tool installed.

### Added

- Tools: `show_whiteboard`, `read_whiteboard`, `update_whiteboard`, `replace_whiteboard`, `delete_from_whiteboard`, `add_mermaid_diagram` and `undo_whiteboard`.
- Mermaid diagrams drawn as editable shapes; errors are reported back to the model.
- Undo for the model's changes (`UNDO_STEPS`, default 10).
- Images: pasted and dropped images are stored in Open WebUI's file storage, served back with a sandboxing CSP, and deleted with the chat.
- View mode for people who can only read the chat.
- Status label (saved, saving, offline, read only, updated by the assistant), Open WebUI's theme, and a page explaining the iframe setting when it's off.
- Self-hosting without a second server: the function serves the editor from `<DATA_DIR>/excalidraw-whiteboard`; `self-host/build.sh` builds it and keeps the font fallback local.
- Drawings made with the original Excalidraw plugin are opened.
- 56 unit tests (SQLite and PostgreSQL) and 61 browser checks against Open WebUI 0.13.5.

### Changed from the original

- Writes are a compare-and-swap on the drawing's version in the database, safe across workers and replicas.
- Model changes to drawn elements bump their version so the editor redraws them, and may name only the fields they change.
- Deleting a shape unhooks arrows, frames and bound text.
- Text from the model is measured once the editor's fonts have loaded; text saved too narrow is measured again.
- The editor polls one number instead of the drawing, pauses in hidden tabs, retries saves as soon as it's back online, and renews its token from the session.
- Access is checked again every 30 seconds.

### Security

- Elements are checked on the server: unknown types, deleted elements, odd ids and embeds are dropped, and links other than http(s) and mailto are removed.
- Images are checked from their bytes; saves and images are size-limited before they are read.
- The editor page has a strict Content Security Policy with a nonce, and the asset route refuses paths outside its folder.
