# Knowledge Visuals for Open WebUI

Visual answers for models that use **Legacy** function calling with knowledge bases (RAG), with no switch to Native mode.

Open WebUI 0.13.4 can draw visuals inside an answer with its built-in Visualization tool, but only for models in Native mode. A documentation assistant such as EveBot often has to stay on Legacy: its provider or model handles native tool calls badly, or the RAG setup is tuned for it. Knowledge Visuals brings the same visuals to those models. A student asks "How do I register?" and gets the written answer with its citations, followed by an interactive step-by-step guide drawn from the same documents. A "hello" gets an ordinary reply.

Version v1.0.0. Filter Function. Requires Open WebUI v0.13.4 or later; tested in a browser on v0.13.4.

| Step-by-step guide | Checklist |
| --- | --- |
| ![An answer about registering at the university, with citations, followed by an interactive step-by-step guide: a progress rail, the current step, Back and Next buttons, follow-up questions and the sources it came from.](screenshots/steps-light.png) | ![A checklist of the documents to bring, with a progress bar and items that can be ticked.](screenshots/checklist-light.png) |
| **Flowchart (dark mode)** | **Chart (narrow screen)** |
| ![A decision flowchart in dark mode, drawn as SVG with Yes and No branches, and a text version below.](screenshots/flowchart-dark.png) | ![A bar chart of tuition fees per degree on a 420-pixel-wide screen, with a data table fallback.](screenshots/chart-mobile.png) |

## What it does

- **Visuals without Native mode.** The model keeps Legacy function calling, its provider, its prompt and its settings. It writes a small JSON description at the end of its answer; the filter turns it into a visual and shows it in Open WebUI's own Visualization frame, exactly as if the built-in tool had been called.
- **Decides when a visual helps.** Procedures, requirements, dates, decisions, numbers and options get a visual; ordinary explanations stay text. Greetings, thanks and small talk (in nine languages), "text only" requests and Open WebUI's background tasks (titles, tags, follow-ups) are left alone. Asking for a diagram, chart or table makes one more likely.
- **Nine kinds of visual**, chosen by the model from the content, never from the question's wording: interactive step-by-step guides, checklists that can be ticked, timelines, flowcharts, charts (bar, line, pie and more, with a data table fallback), comparison cards with a criteria table, key figures, cards and tables. An administrator can limit the list.
- **Keeps RAG and citations.** The visual is built from the same retrieved documents. Citation markers such as `[1]` stay in the visual, and its footer names the sources with the numbers Open WebUI gave them. The answer's citation chips and source list are untouched.
- **Streams cleanly.** The JSON is hidden while the answer streams, even when it arrives one character at a time, so the reader never sees it. A short status line ("Preparing a visual summary…") appears while it is written and disappears when the visual is ready.
- **Falls back to text.** If the model writes no visual, broken JSON or an unknown type, the answer is shown as plain text, with nothing left over. The written answer is always complete on its own.
- **Safe.** Every value is escaped; the model never writes HTML or scripts. Links, images and styles from the model are not used. The visual runs in Open WebUI's sandboxed frame (no network, strict content security policy, cleaned with DOMPurify). Follow-up buttons ask the person before sending anything.
- **Light, dark, narrow screens, nine languages.** Visuals use Open WebUI's theme colours, fit a phone screen, respect reduced motion and are labelled for screen readers. Buttons and labels come in English, French, Spanish, German, Italian, Portuguese, Dutch, Arabic (right to left) and Chinese, following the question's language.
- **Model-independent.** Any chat model that can follow a short instruction and write JSON works; it doesn't need tool calling at all.

## How it works

![How Knowledge Visuals works: an architecture diagram.](diagrams/architecture.svg)

Open WebUI's built-in Visualization is a tool call: the model calls `render_visualization(title, html)`, the result is saved in the message's output items, and the browser draws the HTML in a sandboxed frame. A Legacy model can't make that call, so the filter makes it on the model's behalf:

1. **`inlet`** checks the model is in Legacy mode, the message deserves an answer and nothing is set to skip it. It then adds short rules to the system prompt: when a visual helps, the allowed types, and the JSON format. It also removes visuals from earlier turns, so the model never sees a tool call it can't understand. Retrieval, the RAG template and the user's question are not changed.
2. **`stream`** watches the answer as it arrives. When a ```` ```visual ```` block starts, it holds those lines back instead of showing them, and shows the status line. Ordinary code blocks pass through untouched.
3. **`outlet`** reads the JSON, forgiving the usual mistakes (trailing commas, smart quotes, a cut-off end). It maps the many ways a model names fields onto one shape, then renders it as escaped HTML with theme-aware CSS and, for interactive visuals, a small script. It adds the result as a `render_visualization` call and its completed result to the message, saves it, and tells the browser. Open WebUI's own renderer then draws it, and it is still there after a reload.

## Set it up for EveBot

1. Open **Admin Panel > Functions**, create a function and paste [`knowledge_visuals.py`](knowledge_visuals.py). Save it and switch it on.
2. **Don't make it global.** Open **Workspace > Models**, edit EveBot, tick **Knowledge Visuals** under **Filters** and save. Repeat for each model that should get visuals.
3. Leave EveBot's **Function Calling** on **Legacy** (Advanced Params). Its knowledge bases, system prompt and provider stay as they are.
4. Ask EveBot a procedure question, such as "How do I register?".

To try it on a Native model without the built-in Visualizations tool, turn `legacy_only` off.

## Settings

| Valve | Default | What it does |
| --- | --- | --- |
| `enabled` | on | Turns Knowledge Visuals off without uninstalling it. |
| `visuals` | `auto` | `auto`: a visual when it makes the answer clearer. `always`: on every substantive answer. |
| `legacy_only` | on | Act only for Legacy models. Off: also for Native models that don't have the built-in Visualizations tool on. |
| `require_knowledge` | off | Act only when the model has knowledge attached or the chat has files. Useful if the filter is global. |
| `types` | all nine | The visual types the model may use, comma separated: `steps, checklist, timeline, flowchart, chart, comparison, stats, cards, table`. |
| `max_visuals` | 1 | How many visuals one answer may show (1–3). |
| `placement` | `after` | Show the visual after the written answer or before it. |
| `interactive` | on | Step navigation, ticking checklists and charts. Off gives static visuals with no scripts. |
| `follow_ups` | on | Let a visual offer up to three follow-up questions as buttons. |
| `show_status` | on | Show the status line while the visual is written. |
| `skip_phrases` | empty | Extra messages to leave alone, comma separated. |
| `extra_instructions` | empty | Your own extra rule for the model, for example "Prefer checklists for document lists." |

Each person can also turn visuals off, or set `auto` or `always` for themselves, in their own valves for the filter.

## Tests

- **74 unit tests** (`test_knowledge_visuals.py`, `pytest`) cover:
  - rendering every type as valid HTML, and checking every script with `node --check`;
  - escaping and injection attempts, inline formatting and citation numbers;
  - languages and right-to-left text, and the size limit;
  - loose JSON and field aliases, and the flowchart layout;
  - hiding the JSON at every chunk size from 1 to 10 000 characters, with other code blocks left alone;
  - when the filter acts and when it doesn't, and every valve;
  - the full inlet → stream → outlet flow, including broken JSON, several visuals and odd stream events.
- **35 browser checks** (`tests/e2e.mjs`, Playwright) on a real Open WebUI 0.13.4 with a real knowledge base and real retrieval, against an OpenAI-compatible test model (`tests/fake_model.py`) that streams in random 1–7 character pieces. They cover:
  - the JSON never appearing during streaming;
  - the visual drawn in Open WebUI's frame, with working step navigation and ticking checklist;
  - citations, sources and follow-up buttons;
  - the visual still shown after a reload;
  - the next turn sending the model no tool calls;
  - a flowchart in dark mode and a chart on a narrow screen;
  - French labels;
  - a greeting, and a Native model, left untouched;
  - no script errors.

To run the browser checks, start Open WebUI and the test model, seed them with `tests/seed.py`, then run `node tests/e2e.mjs`. Each file explains its options at the top.

## Real models

The format is short on purpose, but a model still has to follow it. Results from a real run on CPU, through this filter and Open WebUI's RAG template:

| Model | Question | Result |
| --- | --- | --- |
| Qwen2.5-3B-Instruct | How do I register at the university? | Written answer with a `[1]` citation, then a valid 4-step guide, rendered. |
| Qwen2.5-3B-Instruct | What are the tuition fees for each degree? | Written answer, then a valid table of the three fees, rendered. |
| Qwen2.5-3B-Instruct | Comment savoir si je dois passer par Parcoursup ou Campus France ? | A correct two-line answer in French, with no visual (allowed in `auto`). |
| Qwen2.5-1.5B-Instruct | Three questions in English | Good written answers, but it ignored the format: no visuals, so plain text was shown. |

In every case the JSON never appeared in the answer and nothing was left over. The 3B model sometimes repeats its follow-up questions as text after the block.

Larger instruction-tuned models (7B and up, and hosted models) follow this kind of format reliably. If yours doesn't, `visuals: always` and a line in `extra_instructions` help. When no visual comes, the answer is still shown as ordinary text.

## Limits

- One visual per answer by default (up to three with `max_visuals`).
- Charts use Chart.js, which Open WebUI's frame loads itself. Every other type is plain HTML and SVG.
- Visuals from earlier turns are kept in the chat but are not sent back to the model.
- The filter keeps a few seconds of state per answer in memory. On several Open WebUI workers it still works, but the status line may not be shown.
