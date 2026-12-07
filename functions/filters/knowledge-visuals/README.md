# Knowledge Visuals for Open WebUI

Gives a model on **Legacy** function calling Open WebUI's real built-in `render_visualization` tool, while it keeps Legacy's document retrieval.

In Open WebUI 0.13.4 you have to choose. **Legacy** mode searches a model's knowledge bases on every question and puts the documents in the prompt, which suits a documentation assistant such as EveBot. **Native** mode gives the model built-in tools such as Visualization, but leaves the search to the model. This filter combines the two. EveBot stays on Legacy, so retrieval and citations work as they do now, and the filter adds the built-in visualization tool to the request. The model calls it natively, and Open WebUI's own tool loop and frame handle the call exactly as they would in Native mode. The filter has no renderer, prompt or HTML of its own.

Version v3.0.0. Filter Function. Requires Open WebUI v0.13.4 or later and a model that supports tool calling. Tested in a browser on v0.13.4.

| Legacy model with knowledge, real built-in visual | Chart.js on a narrow screen |
| --- | --- |
| ![An answer about registering, with its citation chip, followed by the built-in Visualization frame showing the model's list of steps, a closing sentence and "1 Source".](screenshots/steps-light.png) | ![A bar chart of fees per degree drawn with Open WebUI's bundled Chart.js on a 420-pixel-wide screen.](screenshots/chart-mobile.png) |

## How it works

![How Knowledge Visuals works: an architecture diagram.](diagrams/architecture.svg)

1. **Legacy RAG runs as before.** Open WebUI searches EveBot's knowledge bases and puts the documents and citation sources in the prompt. The filter doesn't touch this.
2. **`inlet` adds the built-in tool.** The filter takes `render_visualization` from Open WebUI itself: the same function, the same tool description (the admin's *Visualization prompt template* if set, otherwise Open WebUI's default) and the same tool entry. It adds it to the request's tools and to the tools Open WebUI will run. Open WebUI keeps tools that a filter adds, so the model receives it as a normal tool.
3. **The model calls it natively.** When a visual helps, following Open WebUI's own instructions, the model writes its answer and makes a `render_visualization` tool call. Open WebUI's native tool loop checks it, runs it, sends the result back to the model and streams the visual into the built-in frame. The visual is saved with the message and is still there after a reload.
4. **`stream`** puts the tool back in Open WebUI's tool list if Open WebUI rebuilt that list because the model has other tools. Nothing else is changed while the answer streams.

The filter skips Native models (Open WebUI's own *Visualizations* switch decides for them) and background tasks such as titles and tags.

## Set it up for EveBot

1. In **Admin Panel > Functions**, create a function, paste [`knowledge_visuals.py`](knowledge_visuals.py), then save it and switch it on. Don't make it global.
2. In **Workspace > Models > EveBot**, tick **Knowledge Visuals** under **Filters** and save.
3. Leave EveBot's **Function Calling** on **Legacy**. Its knowledge, prompt and provider stay as they are.
4. Make sure the model behind EveBot supports tool calling (most current OpenAI-compatible models and vLLM or Ollama models with tool support do).

## Better-looking visuals (recommended)

Open WebUI's default tool description asks for flat, minimal layouts and offers no icons, so models often draw a plain list. [`visualization_prompt_template.txt`](visualization_prompt_template.txt) is a production replacement. It keeps every technical rule of the default and adds:
- a layout for each kind of content: step flow, decision diagram, role workflow, comparison cards, timeline, checklist, key figures, contact cards;
- 20 inline icons (Lucide, ISC licence), such as wifi, laptop, lock, user and euro;
- theme-safe styling and a short example.

Paste it into **Admin Panel > Settings > Interface > Visualization prompt**. The filter passes it to the model automatically. It also applies to Native models with Visualizations on.

| Procedure | Decision (dark) |
| --- | --- |
| ![A numbered step flow with icons for connecting to eduroam, and an amber warning row.](screenshots/wifi-light.png) | ![A Yes/No decision diagram choosing between eduroam and the guest Wi-Fi, in dark mode.](screenshots/network-dark.png) |
| **Workflow** | **Comparison (dark)** |
| ![Four role cards joined by arrows: staff member, first validator, approver, expense claim.](screenshots/mission-light.png) | ![Two comparison cards, annual leave and RTT, with the same rows in each, in dark mode.](screenshots/leave-dark.png) |

These screenshots are the test model's answers drawn in Open WebUI's real frame, to show what the template asks for. A real model's output will vary.

## Settings

| Valve | Default | What it does |
| --- | --- | --- |
| `enabled` | on | Turns the filter off without uninstalling it. |

Each person can turn visuals off for themselves in their user valves.

## Tests

- **12 unit tests** (`test_knowledge_visuals.py`, `pytest`) cover:
  - adding the tool for Legacy models only, without duplicating it;
  - keeping a model's other tools;
  - skipping tasks, Native models and people who turned it off;
  - doing nothing when Open WebUI's tool can't be loaded;
  - putting the tool back after Open WebUI rebuilds its list.
- **16 browser checks** (`tests/e2e.mjs`, Playwright) run on a real Open WebUI 0.13.4 with a real knowledge base and retrieval. They use a tool-calling test model (`tests/fake_model.py`) that streams its tool-call arguments in uneven pieces. They check that:
  - Legacy retrieval still puts the documents in the prompt;
  - the model gets Open WebUI's real tool and description;
  - Open WebUI's native loop runs the call and returns the result;
  - the visual and its script run in the built-in frame, and Chart.js charts are drawn;
  - citations are kept, and the visual survives a reload;
  - the next turn works again;
  - a model with another tool attached still works;
  - Native models are left alone.

## Limits

- The model must support tool calling. If it doesn't, its provider may ignore the tool or reject the request; turn the filter off for that model.
- When to draw a visual, and how good it is, is up to the model, as in Native mode.
