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
3. Optionally also tick **Rich Visuals** for icons and better layouts (see below).
4. Leave EveBot's **Function Calling** on **Legacy**. Its knowledge, prompt and provider stay as they are.
5. Make sure the model behind EveBot supports tool calling (most current OpenAI-compatible models and vLLM or Ollama models with tool support do).

## Icons and layouts: add Rich Visuals (recommended)

Attach [Rich Visuals](../rich-visuals/) to the same model. It adds two short lines to the prompt: which layout fits the question (numbered steps, a decision diagram, comparison cards, a role workflow, a timeline or a chart), and the names of about 15 icons that fit the topic, such as wifi, laptop and lock for IT questions or briefcase, calendar and euro for HR questions. The model writes `[[icon:wifi]]`, and Rich Visuals turns it into a real SVG icon in the visual. Keep Open WebUI's default *Visualization prompt*; no long prompt is needed.

![An eduroam answer on a Legacy model, in dark mode: numbered steps in the built-in frame, each with a real icon (download, wifi, lock, warning).](screenshots/eduroam-icons-dark.png)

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
