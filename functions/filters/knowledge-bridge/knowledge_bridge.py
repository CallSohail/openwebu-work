"""
title: Knowledge Bridge
author: Muhammad Sohail
version: 1.0.0
license: MIT
required_open_webui_version: 0.14.0
description: Legacy knowledge search, native tools. With Native function calling, Open WebUI stops searching a model's attached knowledge on its own and leaves it to the model to call a search tool, which many models forget to do. Knowledge Bridge gives the request back to the Legacy search: the knowledge is searched before the model answers, the passages go into the prompt and the sources show under the answer, while the model keeps every Native tool, including the built-in Visualization.
"""

# How it works (Open WebUI 0.14.0, backend/open_webui/utils/middleware.py):
# - Legacy function calling adds the model's knowledge to the request's files before the inlet filters run, and
#   chat_completion_files_handler then searches them and puts the passages into the prompt.
# - Native function calling skips both, and offers query_knowledge_files and similar tools instead.
# - Filter inlets run before the request's files are read, and chat_completion_files_handler runs in Native mode
#   too when the model's "File Context" capability is on. So this inlet adds the knowledge exactly as Legacy does,
#   and Open WebUI does the rest: search, prompt, sources. The request hook then hides the knowledge search tools,
#   so the model answers from the passages instead of searching again.

from typing import Any, Optional

from pydantic import BaseModel, Field

# Built-in tools that search or browse knowledge; hidden once the knowledge was searched for the model
KNOWLEDGE_TOOLS = {
    "query_knowledge_files",
    "search_knowledge_files",
    "grep_knowledge_files",
    "list_knowledge",
    "query_knowledge_bases",
    "search_knowledge_bases",
    "kb_exec",
}

MARK = "knowledge_bridge"


def knowledge_files(model: Optional[dict]) -> list[dict]:
    """The model's attached knowledge as request files, converted exactly as Open WebUI's Legacy path does."""
    items = ((model or {}).get("info") or {}).get("meta", {}).get("knowledge") or []
    files: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("collection_name"):
            files.append({"id": item.get("collection_name"), "name": item.get("name"), "legacy": True})
        elif item.get("collection_names"):
            files.append({"name": item.get("name"), "type": "collection", "collection_names": item.get("collection_names"), "legacy": True})
        else:
            files.append(dict(item))
    for f in files:
        f[MARK] = True
    return files


def _same(a: dict, b: dict) -> bool:
    keys = ("type", "id", "collection_names")
    return all(a.get(k) == b.get(k) for k in keys)


class Filter:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Order among filters; lower runs first.")
        enabled: bool = Field(default=True, description="Turn Knowledge Bridge off for everyone without uninstalling it.")
        hide_knowledge_tools: bool = Field(
            default=True,
            description="Hide the knowledge search tools (query_knowledge_files and similar) once the knowledge was searched, so the model answers from the passages instead of searching again. Other tools, Visualization included, stay.",
        )
        warn_admins: bool = Field(
            default=True,
            description="Show administrators a status line when the model's File Context capability is off, which stops the knowledge from being searched.",
        )

    def __init__(self) -> None:
        self.valves = self.Valves()

    @staticmethod
    def _native_web_chat(metadata: dict) -> bool:
        """Native tools are offered only in chats from the web page with Native function calling."""
        return bool(metadata.get("session_id")) and (metadata.get("params") or {}).get("function_calling") != "legacy"

    @staticmethod
    def _file_context_on(model: Optional[dict]) -> bool:
        capabilities = (((model or {}).get("info") or {}).get("meta") or {}).get("capabilities") or {}
        return capabilities.get("file_context") is True

    async def inlet(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __metadata__: Optional[dict] = None,
        __model__: Optional[dict] = None,
        __event_emitter__: Any = None,
    ) -> dict:
        if not self.valves.enabled or not isinstance(body, dict):
            return body
        metadata = __metadata__ or {}
        # Titles, tags, follow-ups and other background tasks; and Legacy requests, which Open WebUI already handles
        if metadata.get("task") or body.get("task") or not self._native_web_chat(metadata):
            return body
        files = knowledge_files(__model__)
        if not files:
            return body
        if not self._file_context_on(__model__):
            # Without File Context, Open WebUI would not search the files in Native mode: leave the request as it is
            if self.valves.warn_admins and (__user__ or {}).get("role") == "admin" and __event_emitter__:
                await __event_emitter__({"type": "status", "data": {
                    "description": "Knowledge Bridge: turn on File Context in this model's Capabilities to search its knowledge.",
                    "done": True}})
            return body
        current = body.get("files")
        current = current if isinstance(current, list) else []
        added = [f for f in files if not any(isinstance(c, dict) and _same(c, f) for c in current)]
        if not added:
            return body
        body["files"] = current + added
        if __event_emitter__:
            # The same "searching knowledge" status Legacy shows; Open WebUI closes it when the search is done
            user_message = ""
            for message in reversed(body.get("messages") or []):
                if isinstance(message, dict) and message.get("role") == "user":
                    content = message.get("content")
                    user_message = content if isinstance(content, str) else " ".join(
                        p.get("text", "") for p in content or [] if isinstance(p, dict) and p.get("type") == "text")
                    break
            await __event_emitter__({"type": "status", "data": {"action": "knowledge_search", "query": user_message, "done": False}})
        return body

    async def request(self, body: dict, __metadata__: Optional[dict] = None) -> dict:
        """Runs before every call to the model, once Open WebUI has resolved the tools."""
        if not self.valves.enabled or not self.valves.hide_knowledge_tools or not isinstance(body, dict):
            return body
        metadata = __metadata__ or body.get("metadata") or {}
        bridged = any(isinstance(f, dict) and f.get(MARK) for f in metadata.get("files") or [])
        tools = body.get("tools")
        if bridged and isinstance(tools, list):
            kept = [t for t in tools if ((t or {}).get("function") or {}).get("name") not in KNOWLEDGE_TOOLS]
            if kept:
                body["tools"] = kept
            else:
                body.pop("tools", None)  # some providers reject an empty tool list
        return body
