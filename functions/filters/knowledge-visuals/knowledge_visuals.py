"""
title: Knowledge Visuals
author: Muhammad Sohail
version: 2.0.0
license: MIT
required_open_webui_version: 0.13.4
description: Lets models on Legacy function calling use Open WebUI's built-in render_visualization, without switching to Native mode. The model gets Open WebUI's own visualization instructions and writes the visual as a tag in its answer; the filter hides the tag while streaming, checks it with Open WebUI's own validator and saves it as a real built-in render_visualization call, so Open WebUI's own frame draws it. RAG, citations, streaming and model settings are untouched.
"""

import copy
import json
import re
import time
import uuid
from typing import Any, Optional

from pydantic import BaseModel, Field

TOOL_NAME = "render_visualization"
TOOL_ID = "builtin:render_visualization"
CALL_PREFIX = "call_lv_"
MARKER = "<legacy_visualization>"
MARKER_END = "</legacy_visualization>"
OPEN_TAG = "<" + TOOL_NAME
OPEN_RE = re.compile(r"<render_visualization\b", re.I)
CLOSE_RE = re.compile(r"</render_visualization\s*>", re.I)
BLOCK_RE = re.compile(r"<render_visualization\b([^>]*)>(.*?)(?:</render_visualization\s*>|\Z)", re.I | re.S)
ATTR_RE = re.compile(r"""(\w+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
MAX_HTML_BYTES = 256 * 1024

# Used only when Open WebUI's own prompt can't be imported
FALLBACK_PROMPT = (
    "Render an interactive chart, SVG diagram, calculator, or explainer inline in chat. Use proactively when a visual "
    "helps the user understand the answer; prefer plain text for simple facts or short answers. Emit a self-contained "
    "HTML/SVG/CSS fragment, styles first, content next, inline scripts last. No external scripts, fetch or frames. "
    'Request libraries="chartjs" to get window.Chart. Use the CSS variables --owui-background, --owui-surface, '
    "--owui-text, --owui-muted, --owui-border, --owui-accent."
)

HOW_TO_CALL = """<legacy_visualization>
You have Open WebUI's built-in tool `render_visualization`. In this chat you call it by writing it as a tag inside your reply, never as a function call:
<render_visualization title="Short title">
...the complete HTML fragment...
</render_visualization>
Add libraries="chartjs" to the tag only when you draw a Chart.js chart. Write your explanation as normal text outside the tag; the tag itself is shown as the visual. At most one tag per answer. Build the visual only from facts in your answer and the provided context, and never mention the tag.

Tool description:
{prompt}
</legacy_visualization>"""

SMALLTALK = re.compile(
    r"^\W*(hi|hello|hey|yo|thanks?|thank you|ok(ay)?|bye|good (morning|evening|night)|bonjour|salut|merci|"
    r"au revoir|bonsoir|hola|gracias|hallo|danke|ciao|grazie|ola|obrigad[oa])\W*$",
    re.I,
)


def _new_id(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:24]


async def builtin_prompt() -> str:
    """Open WebUI's own render_visualization description: the admin's template if set, otherwise the default."""
    try:
        from open_webui.models.config import Config

        value = (await Config.get_many("chat.visualizations.prompt_template")).get("chat.visualizations.prompt_template")
        if isinstance(value, str) and value.strip():
            return value
    except (Exception, SystemExit):  # an import that can't run here must never break a chat
        pass
    try:
        from open_webui.tools.visualizations import DEFAULT_VISUALIZATION_PROMPT_TEMPLATE

        return DEFAULT_VISUALIZATION_PROMPT_TEMPLATE
    except (Exception, SystemExit):  # an import that can't run here must never break a chat
        return FALLBACK_PROMPT


async def validate(title: str, html_text: str, libraries: Optional[list]) -> bool:
    """Open WebUI's own render_visualization check, so a saved call is one the built-in tool would accept."""
    try:
        from open_webui.tools.visualizations import render_visualization
    except (Exception, SystemExit):  # an import that can't run here must never break a chat
        return 1 <= len(title.strip()) <= 160 and bool(html_text.strip()) and len(html_text.encode("utf-8")) <= MAX_HTML_BYTES
    try:
        result = await render_visualization(title=title, html=html_text, libraries=libraries)
        return isinstance(result, dict) and result.get("status") == "accepted"
    except (Exception, SystemExit):  # an import that can't run here must never break a chat
        return False


def parse_block(block: str) -> Optional[dict]:
    """A <render_visualization ...>HTML</render_visualization> tag as the tool's arguments, or None."""
    match = BLOCK_RE.search(block)
    if not match:
        return None
    attrs = {m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3)) for m in ATTR_RE.finditer(match.group(1))}
    body = match.group(2).strip()
    # Small models often wrap the HTML in a code fence
    fence = re.match(r"^(`{3,}|~{3,})[\w-]*\s*\n(.*?)\n?\1\s*$", body, re.S)
    if fence:
        body = fence.group(2).strip()
    if not body:
        return None
    title = (attrs.get("title") or "").strip()
    if not title:
        heading = re.search(r"<h[1-6][^>]*>(.*?)</h[1-6]>", body, re.I | re.S)
        title = re.sub(r"<[^>]+>", "", heading.group(1)).strip() if heading else ""
    title = (title or "Visualization")[:160]
    args: dict = {"title": title, "html": body}
    if "chart" in (attrs.get("libraries") or "").lower() or "new Chart(" in body:
        args["libraries"] = ["chartjs"]
    return args


def split_text(text: str) -> tuple[str, list[str]]:
    """The answer without its tags, and the tags."""
    blocks = [m.group(0) for m in BLOCK_RE.finditer(text)]
    visible = BLOCK_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", visible).strip(), blocks


class TagStripper:
    """Hides <render_visualization>...</render_visualization> from a stream, however it is chunked."""

    def __init__(self) -> None:
        self.buffer = ""
        self.capturing = False
        self.opened = False
        self.blocks: list[str] = []

    def feed(self, text: str) -> str:
        self.buffer += text
        out = ""
        while True:
            if not self.capturing:
                match = OPEN_RE.search(self.buffer)
                if not match:
                    # Hold back a tail that could be the start of the tag
                    keep = 0
                    tail = self.buffer[-len(OPEN_TAG):].lower()
                    for size in range(len(tail), 0, -1):
                        if OPEN_TAG.startswith(tail[-size:]):
                            keep = size
                            break
                    cut = len(self.buffer) - keep
                    out += self.buffer[:cut]
                    self.buffer = self.buffer[cut:]
                    return out
                out += self.buffer[: match.start()]
                self.buffer = self.buffer[match.start():]
                self.capturing = self.opened = True
            else:
                match = CLOSE_RE.search(self.buffer)
                if not match:
                    return out
                self.blocks.append(self.buffer[: match.end()])
                self.buffer = self.buffer[match.end():]
                self.capturing = False

    def finish(self) -> str:
        rest, self.buffer = self.buffer, ""
        if self.capturing:
            self.capturing = False
            self.blocks.append(rest)
            return ""
        return rest


class Filter:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Order among filters; lower runs first.")
        enabled: bool = Field(default=True, description="Turn the filter off without uninstalling it.")
        legacy_only: bool = Field(
            default=True,
            description="Act only for models whose Function Calling is Legacy. Native models can use the built-in tool directly.",
        )
        show_status: bool = Field(default=True, description="Show a short status line while the visual is being written.")

    class UserValves(BaseModel):
        enabled: bool = Field(default=True, description="Show visuals in my answers.")

    def __init__(self) -> None:
        self.valves = self.Valves()
        self._streams: dict[str, dict] = {}

    # ---------------------------------------------------------- helpers

    @staticmethod
    def _key(metadata: Optional[dict]) -> Optional[str]:
        metadata = metadata or {}
        key = metadata.get("message_id") or metadata.get("chat_id")
        return str(key) if key else None

    @staticmethod
    def _user_enabled(user: Optional[dict]) -> bool:
        raw = (user or {}).get("valves")
        if isinstance(raw, BaseModel):
            raw = raw.model_dump()
        return not (isinstance(raw, dict) and raw.get("enabled") is False)

    @staticmethod
    def _legacy(model: Optional[dict], metadata: dict) -> bool:
        params = metadata.get("params") or {}
        value = params.get("function_calling") or (((model or {}).get("info") or {}).get("params") or {}).get("function_calling")
        return str(value or "native") == "legacy"

    @staticmethod
    def _last_user_text(messages: list) -> str:
        for message in reversed(messages or []):
            if isinstance(message, dict) and message.get("role") == "user":
                content = message.get("content")
                if isinstance(content, list):
                    return " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
                return content if isinstance(content, str) else ""
        return ""

    @staticmethod
    def _inject(messages: list, text: str) -> None:
        for message in messages:
            if isinstance(message, dict) and message.get("role") == "system" and isinstance(message.get("content"), str):
                content = message["content"]
                if MARKER in content:
                    start = content.index(MARKER)
                    end = content.find(MARKER_END, start)
                    content = (content[:start] + (content[end + len(MARKER_END):] if end != -1 else "")).strip()
                message["content"] = (content + "\n\n" + text).strip()
                return
        messages.insert(0, {"role": "system", "content": text})

    @staticmethod
    def _forget_own_calls(messages: list) -> None:
        """Earlier visuals are saved as tool calls; a Legacy model sees only the text of those answers."""
        dropped: set[str] = set()
        for message in messages:
            if not isinstance(message, dict) or message.get("role") != "assistant" or not isinstance(message.get("tool_calls"), list):
                continue
            calls = message["tool_calls"]
            keep = [c for c in calls if not str((c or {}).get("id") or "").startswith(CALL_PREFIX)]
            if len(keep) == len(calls):
                continue
            dropped |= {str(c.get("id")) for c in calls if c not in keep}
            if keep:
                message["tool_calls"] = keep
            else:
                message.pop("tool_calls", None)
                message["content"] = message.get("content") or ""
        if not dropped:
            return
        merged: list = []
        for m in messages:
            if isinstance(m, dict) and m.get("role") == "tool" and m.get("tool_call_id") in dropped:
                continue
            prev = merged[-1] if merged else None
            if (isinstance(prev, dict) and isinstance(m, dict) and m.get("role") == prev.get("role") == "assistant"
                    and not m.get("tool_calls") and not prev.get("tool_calls")
                    and isinstance(m.get("content"), str) and isinstance(prev.get("content"), str)):
                prev["content"] = "\n\n".join(p for p in (prev["content"], m["content"]) if p)
                continue
            merged.append(m)
        messages[:] = [m for m in merged if not (isinstance(m, dict) and m.get("role") == "assistant" and m.get("content") == "" and not m.get("tool_calls"))]

    async def _status(self, emitter: Any, done: bool) -> None:
        if emitter and self.valves.show_status:
            try:
                await emitter({"type": "status", "data": {"description": "Rendering visualization", "done": done, "hidden": done}})
            except Exception:
                pass

    # ---------------------------------------------------------- hooks

    async def inlet(self, body: dict, __user__: Optional[dict] = None, __metadata__: Optional[dict] = None, __model__: Optional[dict] = None) -> dict:
        if not self.valves.enabled or not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            return body
        metadata = __metadata__ or {}
        messages = body["messages"]
        try:
            self._forget_own_calls(messages)
        except Exception:
            pass
        if metadata.get("task") or body.get("task") or not self._user_enabled(__user__):
            return body
        if self.valves.legacy_only and not self._legacy(__model__, metadata):
            return body
        if SMALLTALK.match(self._last_user_text(messages).strip()):
            return body
        self._inject(messages, HOW_TO_CALL.replace("{prompt}", await builtin_prompt()))
        key = self._key(metadata)
        if key:
            now = time.monotonic()
            for old in [k for k, v in self._streams.items() if now - v["at"] > 1800]:
                self._streams.pop(old, None)
            self._streams[key] = {"at": now, "strippers": {}, "status": False}
        return body

    async def stream(self, event: dict, __metadata__: Optional[dict] = None, __event_emitter__: Any = None) -> dict:
        key = self._key(__metadata__)
        state = self._streams.get(key) if key else None
        if not state or not isinstance(event, dict):
            return event
        try:
            for index, choice in enumerate(event.get("choices") or []):
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
                stripper = state["strippers"].setdefault(index, TagStripper())
                if isinstance(delta.get("content"), str) and delta["content"]:
                    delta["content"] = stripper.feed(delta["content"])
                if choice.get("finish_reason"):
                    delta["content"] = (delta.get("content") or "") + stripper.finish()
                    choice["delta"] = delta
                if stripper.opened and not state["status"]:
                    state["status"] = True
                    await self._status(__event_emitter__, False)
        except Exception:
            return event
        state["at"] = time.monotonic()
        return event

    async def outlet(self, body: dict, __metadata__: Optional[dict] = None, __event_emitter__: Any = None) -> dict:
        key = self._key(__metadata__)
        state = self._streams.pop(key, None) if key else None
        if not self.valves.enabled or not isinstance(body, dict):
            return body
        try:
            return await self._finish(body, state, __metadata__ or {}, __event_emitter__)
        except Exception:
            return body  # The written answer is always there; without a visual it stays plain text
        finally:
            if state and state.get("status"):
                await self._status(__event_emitter__, True)

    async def _finish(self, body: dict, state: Optional[dict], metadata: dict, emitter: Any) -> dict:
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return body
        message_id = metadata.get("message_id")
        target = next((m for m in reversed(messages) if isinstance(m, dict) and m.get("role") == "assistant" and message_id and m.get("id") == message_id), None)
        if target is None and isinstance(messages[-1], dict) and messages[-1].get("role") == "assistant":
            target = messages[-1]
        if target is None:
            return body
        # Tags hidden while streaming, and any still in the saved text (a non-streamed answer)
        blocks: list[str] = []
        if state:
            for stripper in state["strippers"].values():
                stripper.finish()
                blocks += stripper.blocks
        if isinstance(target.get("content"), str) and OPEN_RE.search(target["content"]):
            target["content"], found = split_text(target["content"])
            blocks += found
        output = copy.deepcopy(target["output"]) if isinstance(target.get("output"), list) else []
        for item in output:
            parts = item.get("content") if isinstance(item, dict) and item.get("type") == "message" else None
            for part in parts if isinstance(parts, list) else []:
                if isinstance(part, dict) and isinstance(part.get("text"), str) and OPEN_RE.search(part["text"]):
                    part["text"], found = split_text(part["text"])
                    blocks += [b for b in found if b not in blocks]
        args = None
        for block in blocks:
            candidate = parse_block(block)
            if candidate and await validate(candidate["title"], candidate["html"], candidate.get("libraries")):
                args = candidate
                break
        if args is None:
            if output:
                target["output"] = output
            return body  # No valid visual: the answer stays plain text
        if not output:
            text = target.get("content") if isinstance(target.get("content"), str) else ""
            if text:
                output = [{"type": "message", "id": _new_id("msg_"), "status": "completed", "role": "assistant",
                           "content": [{"type": "output_text", "text": text}]}]
        call_id = _new_id(CALL_PREFIX)
        output.append({"type": "function_call", "id": call_id, "call_id": call_id, "name": TOOL_NAME,
                       "arguments": json.dumps(args, ensure_ascii=False), "status": "completed", "tool_id": TOOL_ID, "tool_type": "builtin"})
        output.append({"type": "function_call_output", "id": _new_id("fco_lv_"), "call_id": call_id, "status": "completed",
                       "output": [{"type": "input_text", "text": json.dumps({"status": "accepted"})}]})
        target["output"] = output
        if emitter:
            # The page shows the visual at once; Open WebUI saves the same output right after this hook
            try:
                await emitter({"type": "chat:completion", "data": {"output": output}})
            except Exception:
                pass
        return body
