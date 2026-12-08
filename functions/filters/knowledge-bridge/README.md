# Knowledge Bridge

Legacy knowledge search, Native tools. With Native function calling, Open WebUI stops searching a model's attached knowledge on its own: it gives the model a `query_knowledge_files` tool instead, and many models answer without calling it. Legacy function calling searches the knowledge every time, but then the model gets no built-in tools, so no Visualization.

Knowledge Bridge gives you both. The knowledge is searched before the model answers, as in Legacy mode. The passages go into the prompt and the sources show under the answer. The model stays in Native mode and keeps every tool, including the built-in **Visualization** (`render_visualization`).

It works the way [Vision Bridge](https://github.com/Classic298/open-webui-plugins/tree/main/vision-bridge) does: no core changes, just a filter that fills the gap between two modes.

## How it works

Checked against the Open WebUI 0.14.0 source (`backend/open_webui/utils/middleware.py`):

| | Legacy | Native | Native + Knowledge Bridge |
| --- | --- | --- | --- |
| Model knowledge added to the request's files | yes | no | **yes** (filter inlet) |
| Knowledge searched before the answer, passages in the prompt | yes | no | **yes** (Open WebUI's own search) |
| Sources under the answer | yes | only if the model calls a tool | **yes** |
| Built-in tools (Visualization, web search, code…) | no | yes | **yes** |
| Knowledge search tools offered to the model | no | yes | hidden (valve) |

1. **`inlet`** runs before Open WebUI reads the request's files. It adds the model's knowledge to them exactly as the Legacy path does, and shows the same "searching knowledge" status.
2. **Open WebUI** then does what it does in Legacy mode: it generates search queries, searches the knowledge with your RAG settings (hybrid search, reranking, top K), puts the passages into the prompt with your RAG template, and lists the sources under the answer. In Native mode this step runs only when the model's **File Context** capability is on.
3. **`request`** runs before every call to the model, once the tools are resolved. It hides the knowledge search tools, so the model answers from the passages instead of searching again. Visualization and every other tool stay.

## Install

1. **Admin Panel > Functions**, create a function, paste [`knowledge_bridge.py`](knowledge_bridge.py), save and enable it.
2. **Workspace > Models**, edit the model (for example EveBot):
   1. **Filters**: tick **Knowledge Bridge**. Attach it to the models that have knowledge rather than making it global.
   2. **Capabilities**: turn on **File Context**. Without it Open WebUI does not search files in Native mode. Administrators see a status line as a reminder.
   3. **Builtin Tools**: turn on **Visualizations**.
   4. **Advanced Params > Function Calling**: **Native**.
3. Keep your knowledge base attached under **Knowledge** as before.

With Rich Visuals installed too, the visuals get real icons. Rich Visuals sees a Native model with Visualization, so it uses the built-in tool, not its Legacy fallback.

## Settings

| Valve | Default | What it does |
| --- | --- | --- |
| `enabled` | on | Turns the bridge off for everyone without uninstalling it. |
| `hide_knowledge_tools` | on | Hides `query_knowledge_files`, `search_knowledge_files`, `grep_knowledge_files`, `list_knowledge`, `query_knowledge_bases`, `search_knowledge_bases` and `kb_exec` once the knowledge was searched. Off: the model may also search again on its own. |
| `warn_admins` | on | Shows administrators a status line when File Context is off. |
| `priority` | 0 | Order among filters. |

## Notes

- File Context also changes chat uploads: files a person attaches in the chat go into the prompt through the same search, as in Legacy mode, instead of through file tools.
- Only the model's own knowledge is bridged. Knowledge from a chat folder still goes through the Native tools.
- Calls over the API get no Native built-in tools from Open WebUI, and the bridge leaves them alone. So do Legacy requests, which Open WebUI already searches.
- Requires Open WebUI 0.14.0 or newer: the `request` hook and the File Context capability.

## Testing

```bash
python -m pip install "pydantic>=2,<3" pytest
python -m pytest -q test_knowledge_bridge.py
```

8 tests: knowledge added as Legacy does, older knowledge formats, no duplicates, chat files kept, Legacy/API/tasks/no-knowledge left alone, the File Context reminder for administrators only, knowledge tools hidden only once bridged, and an empty tool list removed. Not yet run inside a live Open WebUI instance.
