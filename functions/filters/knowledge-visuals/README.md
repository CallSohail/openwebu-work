# Knowledge Visuals for Open WebUI

Lets a model on **Legacy** function calling use Open WebUI's built-in `render_visualization`, without switching it to Native mode.

Open WebUI 0.13.4 can draw visuals inside an answer, but only Native models can call its built-in Visualization tool. A documentation assistant such as EveBot often has to stay on Legacy. This filter gives it the same tool. The model gets Open WebUI's own visualization instructions and writes its HTML exactly as a Native model would. Open WebUI's own validator checks it, and its own sandboxed frame draws it. The filter has no renderer, templates or styles of its own.

Version v2.0.0. Filter Function. Requires Open WebUI v0.13.4 or later; tested in a browser on v0.13.4.

| Legacy model, built-in frame | Chart.js on a narrow screen | Dark mode |
| --- | --- | --- |
| ![An answer about registering, with a citation, followed by the model's own HTML list of steps in Open WebUI's Visualization frame.](screenshots/steps-light.png) | ![A bar chart of fees per degree drawn with Open WebUI's bundled Chart.js on a 420-pixel-wide screen.](screenshots/chart-mobile.png) | ![A checklist of documents in the Visualization frame, in dark mode.](screenshots/checklist-dark.png) |

## How it works

![How Knowledge Visuals works: an architecture diagram.](diagrams/architecture.svg)

1. **`inlet`** acts only for Legacy models, and skips greetings and Open WebUI's background tasks. It adds Open WebUI's own `render_visualization` description to the system prompt: the admin's *Visualization prompt template* if one is set, otherwise the default. It also tells the model to call the tool by writing a tag:

   ```html
   <render_visualization title="Short title" libraries="chartjs">
   …HTML fragment…
   </render_visualization>
   ```

   Visuals from earlier turns are turned back into plain text, so the Legacy model never sees a tool call. Retrieval, the RAG template and the question are not changed.
2. **`stream`** hides the tag as it streams, however the chunks are cut, and shows a short "Rendering visualization" status.
3. **`outlet`** checks the HTML with Open WebUI's own `render_visualization` validator. It then saves it as a real built-in `render_visualization` call with its result, so the browser draws it in the built-in frame and it is still there after a reload. A missing, empty or oversized visual leaves a clean plain-text answer.

When to draw a visual is decided by the model, following Open WebUI's own prompt: use one when it helps, and prefer plain text for simple facts.

## Set it up for EveBot

1. In **Admin Panel > Functions**, create a function, paste [`knowledge_visuals.py`](knowledge_visuals.py), then save it and switch it on. Don't make it global.
2. In **Workspace > Models > EveBot**, tick **Knowledge Visuals** under **Filters** and save.
3. Leave EveBot's **Function Calling** on **Legacy**. Its knowledge, prompt and provider stay as they are.

## Settings

| Valve | Default | What it does |
| --- | --- | --- |
| `enabled` | on | Turns the filter off without uninstalling it. |
| `legacy_only` | on | Act only for Legacy models. Native models can use the built-in tool directly. |
| `show_status` | on | Show "Rendering visualization" while the visual is written. |

Each person can turn visuals off for themselves in their user valves.

## Tests

- **35 unit tests** (`test_knowledge_visuals.py`, `pytest`). They pass with or without Open WebUI installed, and cover:
  - reading the tag, including attributes, code fences, titles and Chart.js;
  - hiding the tag at every chunk size;
  - when the filter acts;
  - removing earlier calls from the history;
  - the full inlet → stream → outlet flow and the plain-text fallback.
- **27 browser checks** (`tests/e2e.mjs`, Playwright). They run on a real Open WebUI 0.13.4 with a real knowledge base and retrieval, against a test model (`tests/fake_model.py`) that streams in random 1–7 character pieces. They check that:
  - the instructions are Open WebUI's own;
  - the tag never shows while streaming;
  - the model's HTML and script run in the built-in frame, and Chart.js charts are drawn;
  - citations are kept;
  - the visual survives a reload;
  - no tool call reaches the model on the next turn;
  - an invalid visual falls back to text;
  - greetings and Native models are left alone.

## Limits

- The model writes the HTML itself, so the quality and frequency of visuals depend on the model. Small models (around 1–3B parameters) may not follow the format; the answer then stays plain text.
- One visual per answer.
