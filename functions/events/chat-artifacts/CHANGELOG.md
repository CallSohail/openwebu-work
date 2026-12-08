# Artifacts Changelog

All notable changes to the Artifacts Event Function are documented here.
This project follows [Semantic Versioning](https://semver.org/).

Released as `chat-artifacts-v<version>`. See [RELEASING.md](../../../RELEASING.md) for the release process.

## [1.4.1] - 2026-12-08

### Fixed

- **Open WebUI 0.14.0.** Switching the function off reaches every container again. 0.14.0 renamed the events `function.disable_started` and `function.enable_started` to `function.disabling` and `function.enabling`. The live reload block now follows Classic298's Shared Assets Protocol at commit df63df1, which accepts both names and also passes saved code on to the other containers. Older Open WebUI versions keep working.

## [1.4.0] - 2026-11-16

Motion becomes a motion-graphics tool, in the spirit of HyperFrames, while staying data rather than code.

### Added

- **Styles**: `minimal`, `bold`, `corporate`, `neon`, `paper`, `editorial`, `playful` and `chalk`, each a complete look (colours, type, pattern, how titles arrive, rules under titles, glow).
- **Kinetic type**: `{words}`, `{letters}`, `{scramble}`, `{wave}`, plus `{blur}` and `{drop}` entrances.
- **Blocks**: icons (about 50 drawn line icons by name and any emoji), rows of icons with labels, progress bars and rings (percentages or fractions, counting up), timelines, before-and-after comparisons, quotes, badges and lower thirds.
- **Charts**: donut, horizontal bars and bar chart races, where each column is a moment and bars change places.
- **Behind and over a scene**: patterns (grid, dots, lines, waves, rings, blobs), particles (confetti, sparkles, snow, bokeh, bubbles), up to six shapes with a place, size, colour and motion (spin, float, pulse, draw), and camera moves (zoom in or out, pan, drift).
- **Transitions**: flash, iris, rise and blur, as well as fade, slide, zoom, wipe and cut.
- **Over the whole video**: a logo in the corner and a progress bar.
- **Captions**: karaoke (each word lights up as it is said, the default), plain or off.
- **Sound**: narration of every caption through Open WebUI's text-to-speech (`voice: on`), with scenes lengthened to fit; music (`music:`), quieter under the narration and fading out at the end; both played in time in the preview, with mute, and mixed into the MP4 (AAC or Opus), or recorded with the video where sound can't be encoded.
- In the player: buttons to add music from your device and to switch narration on or off, as your edit.

### Changed

- Artifacts mode describes the whole format; the *New* request asks for a style, kinetic type and the newer blocks.

## [1.3.0] - 2026-11-16

### Added

- **Motion**, a new kind: a short animated explainer written as a ```` ```motion ```` block of settings and scenes (`--- 4s fade`), never as code. Scenes hold headings, text, bullets, callouts, numbers that count up keeping their format, bar, line, area and pie charts that grow, steps that appear one by one, pictures and captions; lines may choose their entrance (`{fade}`, `{up}`, `{left}`, `{zoom}`, `{pop}`, `{type}`) and time (`{up at 1.5s}`); scenes change with fade, slide, zoom, wipe or cut. Sizes 16:9, 9:16, 1:1, 4:3 and 4:5; light, dark or any background and accent colour, gradients included.
- A player in the panel: play, pause, a timeline, a picture of each scene, keyboard control, full screen; it plays by itself unless the person prefers less motion.
- Editing a scene's text, length and transition, and adding or deleting scenes, as your edit.
- Downloads: an MP4 video at 1080p or 720p, made faster than real time with the browser's H.264 encoder and written into an MP4 by the panel itself, or recorded in real time where that encoder isn't available; this frame as PNG; every scene as pictures in a zip; the motion text.
- What couldn't be used as written is listed under the video with its line: unknown transitions, effects, sizes and colours, lengths outside 0.5 to 30 seconds, charts without numbers, pictures from other sites, lines over 300 characters, more than 40 scenes, 12 things a scene or 180 seconds.
- Artifacts mode describes the format, and tells the model never to write animation code or a script that makes a video. *New* offers a Motion request.

## [1.2.0] - 2026-11-12

### Added

- Spreadsheets you correct as in Excel: click a cell and type, double-click or F2 to edit, Enter and Tab to move, ranges by dragging or Shift-click with their sum, average and count, copy, cut and paste (tab-separated, so to and from Excel and Google Sheets), Delete, undo and redo, inserting and deleting rows and columns, and *Ask about this* for a selected range.
- Formulas: IFERROR, COUNTIF, SUMIF, AVERAGEIF, ROUNDUP, ROUNDDOWN.
- Slides: edit the current slide, add one after it, delete it.
- PowerPoint (`.pptx`) download of slides, with diagrams, charts, drawings and pictures as images.

### Changed

- The panel looks like Open WebUI: its greys for buttons and menus, its rounded dialogs, centred over a dimmed page.
- The panel follows the language chosen in Open WebUI and switches the moment it changes.
- The panel, loading, full screen, streaming and cell editing are explicit state machines, so a stray event can no longer leave the panel half closed or reopen a deleted artifact.
- Artifacts mode tells the model to write presentations, documents and spreadsheets as artifacts, never as a script or a terminal command that makes a file.
- Copy, download and *More* act on the version as it is now, your latest edit included.

### Fixed

- The *New* dialog opened in the top-left corner.
- *All artifacts* did nothing in some views.
- Deleting a blank artifact left its address in the page.

## [1.1.0] - 2026-11-12

### Added

- **Artifacts mode** (`artifacts_mode.py`), a toggle Filter: a switch by the message box that tells the model how and when to make artifacts, and never for small talk or ordinary answers. It can be on by default per model.
- `detect` valve: `rich` (default) makes artifacts only of marked blocks and kinds that need a viewer; `marked` and `all` are stricter and looser.
- Inside documents and slides: Mermaid diagrams, charts, SVG drawings, pictures from this site or `data:`, `==highlights==`, callouts (`> [!NOTE]`, `[!TIP]`, `[!IMPORTANT]`, `[!WARNING]`); on slides also columns (`|||`) and title, section and centred layouts. Downloads include them.
- Chart blocks (```` ```chart ````) with bar, line, area and pie charts and several series; the spreadsheet chart can show every column at once.
- A card that says an artifact is being written, with its code folded away, and a switch on each card to show the code in the chat again.

### Changed

- The panel no longer opens with half-written code: it opens once the answer is done, on the finished artifact.
- Ordinary answers, long answers, Markdown tables, JSON snippets and short code no longer become artifacts unless marked (see `detect`).
- `collapse_code` is on by default.
- The copy note is a small pill, and the offer to ask about a selection is a small chip that steps aside when you copy.
- Ready requests under *New* mark their block in its info line (```` ```slides artifact ````) and ask for diagrams, charts and highlights where they help.
- Excel-style errors inside a range now carry through SUM, AVERAGE, MIN, MAX, MEDIAN and PRODUCT.

### Removed

- Sharing from the panel (*Share*, *Make a copy to continue*) and the `allow_share` valve. Chats shared with Open WebUI's own Share still show their artifacts, read-only.

## [1.0.0] - 2026-11-12

First release. It replaces Chat Canvas 1.0.0; the function id is new (`chat_artifacts`), so Canvas should be disabled or deleted.

### Added

- A panel that docks beside the chat, as Claude's does, resizable, full screen on request and covering the screen on phones.
- Nine kinds: documents, slides, spreadsheets, Mermaid diagrams, web pages, React apps (React 18, Tailwind, npm packages, shadcn/ui pieces), SVG drawings, JSON data and code, found in ordinary code blocks, long answers and Markdown tables.
- Versions across answers, with a switcher and a Changes view, and following new versions as they arrive.
- Cards under answers, Open buttons on code blocks, a button beside ⋯ and a ⋯ menu entry.
- A live view while a model writes, opening by itself for pages, apps, drawings, diagrams, slides and sheets.
- Try fixing for errors inside pages and apps; asking about a selected part; editing as a private draft and sending it to the chat.
- Slides with thumbnails, speaker notes and presenting; a spreadsheet with formulas, sorting, filtering, column statistics, charts and editing; a JSON tree and table.
- Downloads per kind: Markdown, HTML, Word, PDF (print), self-contained slide decks, CSV, Excel with formulas, SVG, PNG, JSX and standalone app pages.
- Sharing through Open WebUI's own share links, pointed at the artifact, with *Make a copy to continue* for the people it is shared with.
- `window.claude.complete()` with the person's consent and a rate limit, and `window.storage` per person and artifact.
- *New*, with ready requests for ten kinds, and blank artifacts of one's own.
- A sandbox without the site's origin and a content policy limited to the configured libraries.
- Standing in for Open WebUI's built-in HTML/SVG Artifacts view (`replace_builtin`).
- English and French; light, dark, OLED black and *Her*.
