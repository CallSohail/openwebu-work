"""
title: Knowledge Visuals
author: Muhammad Sohail
version: 3.0.0
license: MIT
required_open_webui_version: 0.13.4
description: Gives models on Legacy function calling Open WebUI's real built-in render_visualization tool. Legacy mode keeps doing what it does well, searching the model's knowledge bases and putting the documents in the prompt; the filter adds the built-in tool, so the model calls it natively and Open WebUI's own tool loop runs it and draws the visual, exactly as in Native mode. Needs a model that supports tool calling.
"""

from typing import Any, Optional

from pydantic import BaseModel, Field

TOOL_NAME = "render_visualization"


async def builtin_tool(extra: dict) -> Optional[dict]:
    """Open WebUI's own render_visualization tool entry, built with Open WebUI's own helpers, or None if unavailable."""
    try:
        from open_webui.models.config import Config
        from open_webui.tools.visualizations import DEFAULT_VISUALIZATION_PROMPT_TEMPLATE, render_visualization
        from open_webui.utils.tools import (
            get_async_tool_function_and_apply_extra_params,
            get_builtin_function_introspection,
            get_builtin_tool_spec,
        )
    except (Exception, SystemExit):
        return None
    try:
        prompt = (await Config.get_many("chat.visualizations.prompt_template")).get("chat.visualizations.prompt_template") or ""
    except Exception:
        prompt = ""
    spec = get_builtin_tool_spec(render_visualization)
    spec["description"] = prompt if prompt.strip() else DEFAULT_VISUALIZATION_PROMPT_TEMPLATE
    callable_ = await get_async_tool_function_and_apply_extra_params(
        render_visualization, extra, get_builtin_function_introspection(render_visualization)
    )
    return {"tool_id": "builtin:" + TOOL_NAME, "callable": callable_, "spec": spec, "type": "builtin"}


class Filter:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Order among filters; lower runs first.")
        enabled: bool = Field(default=True, description="Turn the filter off without uninstalling it.")

    class UserValves(BaseModel):
        enabled: bool = Field(default=True, description="Show visuals in my answers.")

    def __init__(self) -> None:
        self.valves = self.Valves()

    @staticmethod
    def _legacy(model: Optional[dict], metadata: dict) -> bool:
        params = metadata.get("params") or {}
        value = params.get("function_calling") or (((model or {}).get("info") or {}).get("params") or {}).get("function_calling")
        return str(value or "native") == "legacy"

    @staticmethod
    def _user_enabled(user: Optional[dict]) -> bool:
        raw = (user or {}).get("valves")
        if isinstance(raw, BaseModel):
            raw = raw.model_dump()
        return not (isinstance(raw, dict) and raw.get("enabled") is False)

    @staticmethod
    def _register(metadata: dict, tool: dict) -> None:
        tools = metadata.get("tools")
        if not isinstance(tools, dict):
            tools = {}
            metadata["tools"] = tools
        tools.setdefault(TOOL_NAME, tool)

    async def inlet(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __metadata__: Optional[dict] = None,
        __model__: Optional[dict] = None,
        __request__: Any = None,
        __event_emitter__: Any = None,
        __event_call__: Any = None,
    ) -> dict:
        metadata = __metadata__ if isinstance(__metadata__, dict) else None
        if not self.valves.enabled or not isinstance(body, dict) or metadata is None:
            return body
        if metadata.get("task") or body.get("task") or not self._user_enabled(__user__):
            return body
        if not self._legacy(__model__, metadata):
            return body  # Native models get the tool from Open WebUI itself
        tool = await builtin_tool(
            {"__request__": __request__, "__user__": __user__ or {}, "__event_emitter__": __event_emitter__,
             "__event_call__": __event_call__, "__metadata__": metadata,
             "__chat_id__": metadata.get("chat_id"), "__message_id__": metadata.get("message_id")}
        )
        if not tool:
            return body
        # The model is offered the tool natively (Open WebUI keeps tools a filter adds) ...
        tools = body.get("tools") if isinstance(body.get("tools"), list) else []
        if not any(((t or {}).get("function") or {}).get("name") == TOOL_NAME for t in tools):
            tools.append({"type": "function", "function": tool["spec"]})
        body["tools"] = tools
        # ... and Open WebUI's own tool loop finds it when the model calls it
        self._register(metadata, tool)
        metadata["_kv_tool"] = tool
        return body

    async def stream(self, event: dict, __metadata__: Optional[dict] = None) -> dict:
        # Open WebUI rebuilds metadata["tools"] when the model has other tools; put the built-in one back
        if isinstance(__metadata__, dict) and isinstance(__metadata__.get("_kv_tool"), dict):
            self._register(__metadata__, __metadata__["_kv_tool"])
        return event
