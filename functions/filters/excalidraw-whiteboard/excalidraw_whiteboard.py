"""
title: Excalidraw Whiteboard
author: CallSohail
author_url: https://github.com/CallSohail/openwebu-work
version: 1.0.0
required_open_webui_version: 0.13.0
license: MIT
description: A shared Excalidraw whiteboard per chat, in the Artifacts panel. The model draws, you edit, both stay in sync. Images, Mermaid diagrams, undo, read-only viewers, self-hosted editor.
"""

# Excalidraw Whiteboard for Open WebUI.
#
# Based on "Excalidraw" 3.2.0 by Zaven (https://github.com/zmnatz/open-webui-plugin-protocol),
# MIT License, Copyright (c) 2026 Zaven. Rewritten and extended by CallSohail, MIT License,
# Copyright (c) 2026 CallSohail. Both notices must stay with any copy of this file.
#
# Permission is hereby granted, free of charge, to any person obtaining a copy of this software
# and associated documentation files (the "Software"), to deal in the Software without
# restriction, including without limitation the rights to use, copy, modify, merge, publish,
# distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
# Software is furnished to do so, subject to the following conditions: The above copyright notice
# and this permission notice shall be included in all copies or substantial portions of the
# Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.
#
# One file, two roles. Installed as a Filter (make it Global), it serves the editor, adds it to
# replies as an artifact, and installs this same file as the companion tool "excalidraw_whiteboard".
# Loaded as that tool, only the Tools class is used. See README.md for the full picture.

import asyncio
import base64
import binascii
import copy
import hashlib
import hmac
import html as _html
import json
import logging
import os
import random
import re
import secrets
import sys
import time
import types
from collections import OrderedDict
from typing import Any, Callable, Optional
from urllib.parse import quote, urlparse

from pydantic import BaseModel, Field

try:  # Open WebUI loads plugins with postponed annotations: FastAPI resolves route parameter
    from fastapi import Request  # types by name in this module's globals, so Request lives here.
except ImportError:  # outside Open WebUI (unit tests)
    Request = Any

log = logging.getLogger(__name__)

PREFIX = "/excalidraw-whiteboard"
TOOL_ID = "excalidraw_whiteboard"
SCENE_KEY = "excalidraw_whiteboard"  # chat.meta key holding the drawing
HISTORY_KEY = "excalidraw_whiteboard_history"  # chat.meta key holding undo snapshots
LEGACY_KEY = "excalidraw"  # read once from the original Excalidraw plugin, never written
MARKER = "excalidraw_whiteboard_artifact"  # set in show_whiteboard's result; the outlet adds the editor
EXCALIDRAW_VERSION = "0.18.0"
REACT_VERSION = "18.3.1"
MERMAID_VERSION = "1.1.2"
NO_STORE = {"Cache-Control": "no-store"}

CHAT_ID = re.compile(r"[A-Za-z0-9_:-]{1,128}")  # chat UUIDs, plus "local:..." temporary chats
ELEMENT_ID = re.compile(r"[A-Za-z0-9_:.-]{1,128}")
FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")

SHAPES = {"rectangle", "ellipse", "diamond"}
DRAWN = SHAPES | {"text", "arrow", "line", "freedraw", "image", "frame", "magicframe"}
EMBEDS = {"embeddable", "iframe"}
SAFE_LINK = re.compile(r"(?:https?://|mailto:)[^\s\"'<>\\]{1,2000}", re.I)

IMAGE_TYPES = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",),
    "image/bmp": (b"BM",),
    "image/avif": (),
    "image/svg+xml": (),
}
MAX_PENDING = 10
MAX_MERMAID_CHARS = 20000
READ_LIMIT = 300  # elements read_whiteboard shows the model at most


class ChatNotSaved(RuntimeError):
    """The chat has no database row yet. The message is what a model sees."""

    def __init__(self, chat_id: str = ""):
        super().__init__("This chat is not saved yet: send a message first, then try again.")


class TooLarge(ValueError):
    """A drawing or image over the admin's limits. The message is what a person or model sees."""


class Busy(RuntimeError):
    """Too many writers at once; the caller may retry."""


# ------------------------------------------------------------------------------------------------
# The drawing: pure functions, no Open WebUI imports (tests run them directly).
#
# A scene is {"version", "writer", "elements", "updated_at", "written", "files", "pending"}.
#   written: element id -> version that last added, changed or removed it (for merging saves)
#   files:   Excalidraw file id -> {"file": Open WebUI file id, "mime", "size"} (images)
#   pending: Mermaid diagrams the model added that an open editor still has to convert
# ------------------------------------------------------------------------------------------------


def empty_scene() -> dict:
    return {"version": 0, "writer": "tool", "elements": [], "written": {}, "files": {}, "pending": []}


def valid_scene(scene: Any) -> Optional[dict]:
    """A stored scene with every field present, or None if it isn't one."""
    if isinstance(scene, str):
        try:
            scene = json.loads(scene)
        except ValueError:
            return None
    if not (isinstance(scene, dict) and isinstance(scene.get("elements"), list)):
        return None
    out = dict(scene)
    version = out.get("version")
    out["version"] = version if isinstance(version, int) and not isinstance(version, bool) and version >= 0 else 0
    out["elements"] = [e for e in out["elements"] if isinstance(e, dict)]
    for key, kind in (("written", dict), ("files", dict), ("pending", list)):
        if not isinstance(out.get(key), kind):
            out[key] = kind()
    return out


def new_id() -> str:
    return secrets.token_urlsafe(8)


def as_list(elements: Any) -> list:
    """Models pass elements as a list, one object, or JSON text; accept all of them."""
    if elements is None:
        return []
    if isinstance(elements, str):
        text = elements.strip()
        if not text:
            return []
        try:
            elements = json.loads(text)
        except ValueError as error:
            raise ValueError(f"elements is not valid JSON: {error}") from None
    if isinstance(elements, dict):
        elements = elements.get("elements", [elements]) if "type" not in elements else [elements]
    if not isinstance(elements, list):
        raise ValueError("elements must be a list of element objects")
    out = []
    for item in elements:
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except ValueError:
                raise ValueError("each element must be an object, not text") from None
        if not isinstance(item, dict):
            raise ValueError("each element must be an object")
        out.append(item)
    return out


def safe_link(value: Any) -> Optional[str]:
    """A link an element may carry: http(s) or mailto only (no javascript:, data:, file:)."""
    if isinstance(value, str) and SAFE_LINK.fullmatch(value.strip()):
        return value.strip()
    return None


def sanitize(elements: list, *, allow_images: bool = True, allow_embeds: bool = False, existing: Optional[set] = None) -> tuple:
    """Keep only elements that are safe to store and draw. Returns (elements, dropped count).

    Drops: non-objects, deleted elements, unknown or disabled types, ids that aren't plain.
    Cleans: links that aren't http(s)/mailto, and the same in a model's nested label.
    With `existing` (the ids already drawn), a change to one of them may leave out its type:
    {"id": "api", "backgroundColor": "#ffc9c9"} changes only that colour."""
    allowed = set(DRAWN) | (EMBEDS if allow_embeds else set())
    if not allow_images:
        allowed.discard("image")
    out, dropped, seen = [], 0, set()
    for e in elements:
        partial = isinstance(e, dict) and "type" not in e and existing is not None and e.get("id") in existing
        if not isinstance(e, dict) or e.get("isDeleted") is True or (e.get("type") not in allowed and not partial):
            dropped += 1
            continue
        e = dict(e)
        element_id = e.get("id")
        if element_id is None:
            e["id"] = element_id = new_id()
        if not isinstance(element_id, str) or not ELEMENT_ID.fullmatch(element_id) or element_id in seen:
            dropped += 1
            continue
        seen.add(element_id)
        if "link" in e:
            e["link"] = safe_link(e["link"])
        if e.get("type") in EMBEDS and not safe_link(e.get("link")):
            dropped += 1
            continue
        if e.get("type") == "image" and not (isinstance(e.get("fileId"), str) and FILE_ID.fullmatch(e["fileId"])):
            dropped += 1
            continue
        label = e.get("label")
        if isinstance(label, dict) and "text" in label and not isinstance(label["text"], str):
            label = {**label, "text": str(label["text"])}
            e["label"] = label
        out.append(e)
    return out, dropped


def bump(e: dict) -> dict:
    """Mark a full Excalidraw element as changed so the editor redraws it. Excalidraw caches the
    drawing of an element by its version: a change that keeps the version shows stale shapes."""
    if "seed" not in e:
        return e
    e = dict(e)
    version = e.get("version")
    e["version"] = (version if isinstance(version, int) and not isinstance(version, bool) else 0) + 1
    e["versionNonce"] = random.randint(1, 2**31 - 1)
    e["updated"] = int(time.time() * 1000)
    return e


def with_ids(elements: list) -> list:
    """Models often omit ids: give each element one so it can be read, changed and removed later."""
    return [e if isinstance(e.get("id"), str) and e["id"] else {**e, "id": new_id()} for e in elements]


def merge(existing: list, incoming: list) -> list:
    """The model's elements laid over the stored ones by id; new ones are added at the end.

    The model names only the fields it changes, so a stored element keeps the rest (such as the
    bindings the editor added). A new `label` replaces the shape's bound text, which the editor
    then builds again from it. A changed full element gets a new version so it is redrawn."""
    incoming = with_ids(incoming)
    by_id = {}
    for e in incoming:
        by_id[e["id"]] = {**by_id.get(e["id"], {}), **e}
    relabelled = {i for i, e in by_id.items() if "label" in e}
    merged = []
    for e in existing:
        if e.get("type") == "text" and e.get("containerId") in relabelled:
            continue
        change = by_id.pop(e.get("id"), None)
        if change is None:
            merged.append(e)
            continue
        new = {**e, **change}
        if change["id"] in relabelled and isinstance(e.get("boundElements"), list):
            new["boundElements"] = [b for b in e["boundElements"] if isinstance(b, dict) and b.get("type") != "text"]
        merged.append(bump(new) if new != e else e)
    added = []
    for e in incoming:
        if e["id"] in by_id:
            added.append(by_id.pop(e["id"]))
    return merged + added


def remove(existing: list, ids: Any) -> tuple:
    """Remove elements by id, with the text bound to them, and unhook everything that pointed at
    them (arrow bindings, bound-element lists, frames). Returns (elements, how many were removed)."""
    drop = {i for i in (ids or []) if isinstance(i, str)}
    gone = {e.get("id") for e in existing if e.get("id") in drop}
    gone |= {e.get("id") for e in existing if e.get("type") == "text" and e.get("containerId") in gone}
    out = []
    for e in existing:
        if e.get("id") in gone:
            continue
        new = dict(e)
        if isinstance(new.get("boundElements"), list):
            new["boundElements"] = [b for b in new["boundElements"] if not (isinstance(b, dict) and b.get("id") in gone)]
        for side in ("startBinding", "endBinding"):
            if isinstance(new.get(side), dict) and new[side].get("elementId") in gone:
                new[side] = None
        for side in ("start", "end"):
            if isinstance(new.get(side), dict) and new[side].get("id") in gone:
                new.pop(side)
        if new.get("frameId") in gone:
            new["frameId"] = None
        out.append(bump(new) if new != e else e)
    return out, len({i for i in gone if i in drop})


# Fields Excalidraw rewrites on its own (z-order index, version stamps): an editor saving a drawing
# it didn't change must not look like it changed everything, or it would win every merge.
BOOKKEEPING = frozenset({"index", "version", "versionNonce", "updated", "seed"})


def meaningful(e: Optional[dict]) -> Optional[dict]:
    return None if e is None else {k: v for k, v in e.items() if k not in BOOKKEEPING}


def written_after(written: dict, old: list, new: list, version: int, keep: int = 200) -> dict:
    """`written` with every id added, changed or removed between old and new set to version.
    Ids no longer in the drawing are forgotten once `keep` versions old, so the map stays small."""
    before = {e.get("id"): e for e in old}
    after = {e.get("id"): e for e in new}
    touched = {
        i for i in before.keys() | after.keys() if i is not None and meaningful(before.get(i)) != meaningful(after.get(i))
    }
    out = {**written, **dict.fromkeys(touched, version)}
    return {i: v for i, v in out.items() if i in after or (isinstance(v, int) and v > version - keep)}


def rebase(editor: list, stored: list, written: dict, base: int) -> list:
    """The editor's elements, made from version `base`, on top of what changed since: an element
    changed after base keeps its stored state, one removed after base stays removed, and the
    editor's copy wins everywhere else."""
    since = {i for i, v in written.items() if isinstance(v, int) and v > base}
    stored_by_id = {e.get("id"): e for e in stored}
    out, seen = [], set()
    for e in editor:
        i = e.get("id")
        seen.add(i)
        if i not in since:
            out.append(e)
        elif i in stored_by_id:
            out.append(stored_by_id[i])
    return out + [e for e in stored if e.get("id") in since and e.get("id") not in seen]


def scene_bytes(elements: list) -> int:
    return len(json.dumps(elements, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def check_limits(elements: list, max_elements: int, max_kb: int) -> None:
    if len(elements) > max_elements:
        raise TooLarge(f"The drawing would have {len(elements)} elements; the limit is {max_elements}.")
    size = scene_bytes(elements)
    if size > max_kb * 1024:
        raise TooLarge(f"The drawing would be {size // 1024} KB; the limit is {max_kb} KB.")


# Fields worth showing the model; Excalidraw elements carry about 30 more.
KEEP = ("id", "type", "x", "y", "width", "height", "text", "strokeColor", "backgroundColor", "points", "angle", "link")


def simplify(elements: list) -> list:
    """The compact view for the model: bound text folded into `label`, bindings as start/end ids."""
    labels = {
        e["containerId"]: e.get("text", "")
        for e in elements
        if e.get("type") == "text" and e.get("containerId") and not e.get("isDeleted")
    }
    out = []
    for e in elements:
        if e.get("isDeleted") or (e.get("type") == "text" and e.get("containerId")):
            continue
        s = {k: e[k] for k in KEEP if k in e and e[k] is not None}
        for k in ("x", "y", "width", "height", "angle"):
            if isinstance(s.get(k), float):
                s[k] = round(s[k], 1)
        if isinstance(s.get("points"), list) and len(s["points"]) > 20:
            s["points"] = s["points"][:: max(1, len(s["points"]) // 20)]
        label = labels.get(e.get("id"))
        if not label and isinstance(e.get("label"), dict):
            label = e["label"].get("text")
        elif not label and isinstance(e.get("label"), str):
            label = e["label"]
        if label:
            s["label"] = label
        for side in ("start", "end"):
            binding = e.get(f"{side}Binding")
            if isinstance(binding, dict) and binding.get("elementId"):
                s[side] = {"id": binding["elementId"]}
            elif isinstance(e.get(side), dict):
                s[side] = e[side]
        if e.get("type") == "image":
            s["image"] = True
        out.append(s)
    return out


def for_model(scene: dict, limit: int = READ_LIMIT) -> dict:
    """What read_whiteboard gives the model: compact, bounded, with what still needs attention."""
    shown = simplify(scene["elements"])
    view = {"version": scene["version"]}
    pending = [
        {"id": p.get("id"), **({"error": p["error"]} if p.get("error") else {"status": "waiting for the open editor"})}
        for p in scene.get("pending") or []
    ]
    if pending:  # what needs attention comes first
        view["mermaid"] = pending
    view["element_count"] = len(shown)
    if len(shown) > limit:
        view["truncated"] = f"Only the first {limit} of {len(shown)} elements are listed."
    if shown:
        xs = [e.get("x", 0) for e in shown if isinstance(e.get("x"), (int, float))]
        ys = [e.get("y", 0) for e in shown if isinstance(e.get("y"), (int, float))]
        if xs and ys:
            view["bounds"] = {"min_x": round(min(xs)), "min_y": round(min(ys)), "max_x": round(max(xs)), "max_y": round(max(ys))}
    view["elements"] = shown[:limit]
    return view


def resolve_pending(pending: list, resolved: Any, failed: Any) -> list:
    """Pending Mermaid diagrams after an editor converted some (`resolved` ids) or could not
    (`failed`: [{id, error}]). A failed one stays, with its error, for the model to fix."""
    done = {i for i in (resolved or []) if isinstance(i, str)}
    errors = {
        f.get("id"): str(f.get("error") or "could not be converted")[:300]
        for f in (failed or [])
        if isinstance(f, dict) and isinstance(f.get("id"), str)
    }
    out = []
    for p in pending:
        if p.get("id") in done:
            continue
        if p.get("id") in errors:
            p = {**p, "error": errors[p["id"]]}
        out.append(p)
    return out


def sniff_image(mime: str, data: bytes) -> bool:
    """Whether the bytes are really the image type claimed (a renamed script is refused)."""
    if mime not in IMAGE_TYPES or not data:
        return False
    if mime == "image/svg+xml":
        head = data[:2048].lstrip().lower()
        return head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in data[:4096].lower())
    if mime == "image/avif":
        return data[4:12] in (b"ftypavif", b"ftypavis")
    if mime == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return any(data.startswith(m) for m in IMAGE_TYPES[mime])


def decode_data_url(data_url: Any) -> tuple:
    """(mime, bytes) from a base64 data: URL, or raise ValueError."""
    if not isinstance(data_url, str):
        raise ValueError("dataURL must be text")
    match = re.fullmatch(r"data:([a-z0-9.+/-]+)(?:;[a-z0-9=._-]+)*;base64,([A-Za-z0-9+/=\s]+)", data_url, re.I | re.S)
    if not match:
        raise ValueError("dataURL must be a base64 data: URL")
    try:
        return match.group(1).lower(), base64.b64decode(match.group(2), validate=False)
    except (binascii.Error, ValueError):
        raise ValueError("dataURL is not valid base64") from None


# --------------------------------------------------------------------------- access tokens
# The editor's API calls carry a short-lived token minted by the page route, which checked the
# person's session and their access to the chat. It names the chat, the person and the mode.


def mint_token(secret: bytes, chat_id: str, user_id: str, mode: str, hours: float) -> str:
    expiry = int(time.time() + max(0.05, hours) * 3600)
    mac = _token_mac(secret, chat_id, user_id, mode, expiry)
    return f"w1.{mode}.{user_id}.{expiry}.{mac}"


def _token_mac(secret: bytes, chat_id: str, user_id: str, mode: str, expiry: int) -> str:
    digest = hmac.new(secret, f"{chat_id}\n{user_id}\n{mode}\n{expiry}".encode(), hashlib.sha256).digest()[:24]
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def read_token(secret: bytes, token: Any, chat_id: str) -> Optional[dict]:
    """{"user", "mode"} for a valid, unexpired token for this chat, else None."""
    parts = str(token or "").split(".")
    if len(parts) != 5 or parts[0] != "w1" or parts[1] not in ("r", "w") or not parts[3].isdigit():
        return None
    _, mode, user_id, expiry, mac = parts
    if int(expiry) < time.time() or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", user_id):
        return None
    if not hmac.compare_digest(mac.encode(), _token_mac(secret, chat_id, user_id, mode, int(expiry)).encode()):
        return None
    return {"user": user_id, "mode": mode}


# ------------------------------------------------------------------------------------------------
# Open WebUI glue
# ------------------------------------------------------------------------------------------------


def module_role() -> tuple:
    """("function" | "tool" | None, id) from the module name Open WebUI gives this file:
    function_<id>_<32 hex> or tool_<id>_<32 hex>."""
    match = re.fullmatch(r"(function|tool)_(.+?)(?:_[0-9a-f]{32})?", __name__)
    return (match.group(1), match.group(2)) if match else (None, None)


def owui_app():
    return getattr(sys.modules.get("open_webui.main"), "app", None)


def shared_state() -> types.ModuleType:
    """State shared by every load of this file in one process (Open WebUI loads a function's
    module again on each save, and the tool is a separate module): locks, caches, temp chats."""
    state = sys.modules.get("_excalidraw_whiteboard_state")
    if state is None:
        state = types.ModuleType("_excalidraw_whiteboard_state")
        state.locks = {}
        state.temp = OrderedDict()  # temporary chats' scenes, in memory, least recently used first
        state.temp_history = {}
        state.access = OrderedDict()  # (user, chat, permission) -> (until, allowed)
        state.valves = {}
        state.sink = None
        state.synced = 0.0
        state.function_id = None
        sys.modules["_excalidraw_whiteboard_state"] = state
    return state


async def function_is_active(function_id: Optional[str]) -> bool:
    """Whether the function is still installed and on. True when that can't be told: callers use
    it to stop work, and stopping on a hiccup would be worse than carrying on."""
    if not function_id:
        return True
    try:
        from open_webui.models.functions import Functions

        function = await Functions.get_function_by_id(function_id)
    except Exception:
        return True
    return bool(function and function.is_active)


async def stored_valves(valves_cls, function_id: Optional[str], ttl: float = 10.0):
    """The function's valves as saved. A running instance only gets them applied when a chat runs
    the filter, so routes and the tool read them here, reusing a read for `ttl` seconds."""
    state = shared_state()
    cached = state.valves.get(function_id)
    if cached and time.monotonic() - cached[0] < ttl:
        return cached[1]
    stored = {}
    if function_id:
        try:
            from open_webui.models.functions import Functions

            stored = await Functions.get_function_valves_by_id(function_id) or {}
        except Exception:
            log.warning("whiteboard: could not read the saved valves", exc_info=True)
    try:
        valves = valves_cls(**stored)
    except Exception:
        log.warning("whiteboard: saved valves are invalid; using the defaults")
        valves = valves_cls()
    state.valves[function_id] = (time.monotonic(), valves)
    return valves


def mount_routes(app, router, owner: str) -> None:
    """Mount `router` (every path under PREFIX), replacing what an earlier load of this function
    mounted, and put the routes before Open WebUI's catch-all "/" mount, which otherwise
    swallows anything added after it. Only routes tagged as this plugin's are ever removed."""
    routes = app.router.routes
    routes[:] = [r for r in routes if getattr(r, "whiteboard_owner", None) != owner]
    before = len(routes)
    app.include_router(router)
    added = routes[before:]
    for route in added:
        route.whiteboard_owner = owner
    spa = next((i for i, r in enumerate(routes) if getattr(r, "name", None) == "spa-static-files"), None)
    if spa is not None and added:
        del routes[before:]
        routes[spa:spa] = added


async def session_user(request):
    """The signed-in Open WebUI user of this request (bearer header or `token` cookie), or None.
    Only the roles user and admin count, as in Open WebUI's get_verified_user."""
    from fastapi import BackgroundTasks, HTTPException, Response
    from fastapi.security import HTTPAuthorizationCredentials
    from open_webui.utils.auth import get_current_user

    scheme, _, credentials = (request.headers.get("Authorization") or "").partition(" ")
    auth = (
        HTTPAuthorizationCredentials(scheme=scheme, credentials=credentials.strip())
        if scheme.lower() == "bearer" and credentials.strip()
        else None
    )
    try:
        user = await get_current_user(request, Response(), BackgroundTasks(), auth)
    except HTTPException:
        return None
    except Exception:
        log.debug("whiteboard: session lookup failed", exc_info=True)
        return None
    return user if getattr(user, "role", None) in ("user", "admin") else None


def is_temp(chat_id: str) -> bool:
    return str(chat_id).startswith("local:")


async def chat_access(user, chat_id: str) -> Optional[str]:
    """"w", "r" or None: what this person may do with the chat's drawing."""
    if is_temp(chat_id):
        return "w"
    from open_webui.models.chats import Chats

    if await Chats.has_chat_access(chat_id, user, permission="write"):
        return "w"
    if await Chats.has_chat_access(chat_id, user, permission="read"):
        return "r"
    return None


async def still_allowed(user_id: str, chat_id: str, mode: str) -> bool:
    """Re-check a token's holder against the chat's current sharing, at most every 30 s, so that
    taking someone's access away also ends their open editor."""
    if is_temp(chat_id):
        return True
    state = shared_state()
    key = (user_id, chat_id, mode)
    cached = state.access.get(key)
    now = time.monotonic()
    if cached and cached[0] > now:
        return cached[1]
    allowed = False
    try:
        from open_webui.models.users import Users

        user = await Users.get_user_by_id(user_id)
        if user is not None and user.role in ("user", "admin"):
            granted = await chat_access(user, chat_id)
            allowed = granted == "w" or (mode == "r" and granted == "r")
    except Exception:
        log.warning("whiteboard: access check failed", exc_info=True)
        return cached[1] if cached else False
    state.access[key] = (now + 30, allowed)
    state.access.move_to_end(key)
    while len(state.access) > 5000:
        state.access.popitem(last=False)
    return allowed


def token_secret(function_id: Optional[str]) -> bytes:
    """Scoped to this function, so its tokens never validate anywhere else."""
    from open_webui.env import WEBUI_SECRET_KEY

    return hashlib.sha256(f"excalidraw-whiteboard:{function_id}:{WEBUI_SECRET_KEY}".encode()).digest()


# ------------------------------------------------------------------------------------------------
# Storage: the scene lives in chat.meta[SCENE_KEY], written in place with a compare-and-swap on
# its version, so concurrent writers (two tabs, the model and the editor, several workers or
# replicas) never lose each other's changes. Only our key is touched; tags and the rest of
# meta stay as Open WebUI keeps them, and updated_at is left alone so a save doesn't reorder
# the chat list. Temporary chats ("local:...") keep their drawing in this process's memory.
# ------------------------------------------------------------------------------------------------


def _parse_json(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


async def _dialect(session) -> str:
    try:
        return session.get_bind().dialect.name
    except Exception:
        return ""


async def db_read(chat_id: str) -> tuple:
    """(scene or None, legacy scene or None, history list) for a saved chat. Reads only our keys,
    never the whole meta. Raises ChatNotSaved if the chat has no row."""
    from open_webui.internal.db import get_async_db_context
    from open_webui.models.chats import Chat
    from sqlalchemy import select, text

    table = Chat.__tablename__
    async with get_async_db_context() as session:
        dialect = await _dialect(session)
        if dialect == "sqlite":
            row = (
                await session.execute(
                    text(
                        f"SELECT json_extract(meta, '$.{SCENE_KEY}'), json_extract(meta, '$.{LEGACY_KEY}'), "
                        f"json_extract(meta, '$.{HISTORY_KEY}') FROM {table} WHERE id = :id"
                    ),
                    {"id": chat_id},
                )
            ).first()
        elif dialect == "postgresql":
            row = (
                await session.execute(
                    text(
                        f"SELECT CAST(meta AS jsonb)->'{SCENE_KEY}', CAST(meta AS jsonb)->'{LEGACY_KEY}', "
                        f"CAST(meta AS jsonb)->'{HISTORY_KEY}' FROM {table} WHERE id = :id"
                    ),
                    {"id": chat_id},
                )
            ).first()
        else:
            meta_row = (await session.execute(select(Chat.meta).filter_by(id=chat_id))).first()
            if meta_row is None:
                raise ChatNotSaved(chat_id)
            meta = _parse_json(meta_row[0]) or {}
            row = (meta.get(SCENE_KEY), meta.get(LEGACY_KEY), meta.get(HISTORY_KEY))
    if row is None:
        raise ChatNotSaved(chat_id)
    history = _parse_json(row[2])
    return valid_scene(_parse_json(row[0])), valid_scene(_parse_json(row[1])), history if isinstance(history, list) else []


async def db_version(chat_id: str) -> int:
    """The drawing's version without reading the drawing (the editor asks every second or two)."""
    from open_webui.internal.db import get_async_db_context
    from open_webui.models.chats import Chat
    from sqlalchemy import text

    table = Chat.__tablename__
    async with get_async_db_context() as session:
        dialect = await _dialect(session)
        if dialect == "sqlite":
            sql = (
                f"SELECT json_extract(meta, '$.{SCENE_KEY}.version'), json_extract(meta, '$.{LEGACY_KEY}.version') "
                f"FROM {table} WHERE id = :id"
            )
        elif dialect == "postgresql":
            sql = (
                f"SELECT CAST(meta AS jsonb)->'{SCENE_KEY}'->>'version', CAST(meta AS jsonb)->'{LEGACY_KEY}'->>'version' "
                f"FROM {table} WHERE id = :id"
            )
        else:
            scene, legacy, _ = await db_read(chat_id)
            return (scene or legacy or empty_scene())["version"]
        row = (await session.execute(text(sql), {"id": chat_id})).first()
    if row is None:
        raise ChatNotSaved(chat_id)
    for value in row:
        try:
            if value is not None:
                return int(value)
        except (TypeError, ValueError):
            continue
    return 0


async def db_write(chat_id: str, key: str, value: Any, expect: Optional[int]) -> bool:
    """Write meta[key] = value in place. With `expect`, only if the stored scene's version is still
    `expect` (-1: no scene yet); returns False when another writer got there first."""
    from open_webui.internal.db import get_async_db_context
    from open_webui.models.chats import Chat
    from sqlalchemy import select, text, update

    encoded = json.dumps(value, separators=(",", ":"))
    table = Chat.__tablename__
    async with get_async_db_context() as session:
        dialect = await _dialect(session)
        params = {"v": encoded, "id": chat_id}
        if dialect == "sqlite":
            guard = ""
            if expect is not None:
                guard = f" AND COALESCE(json_extract(meta, '$.{SCENE_KEY}.version'), -1) = :ev"
                params["ev"] = expect
            result = await session.execute(
                text(
                    f"UPDATE {table} SET meta = json_set(CASE WHEN json_valid(meta) AND json_type(meta) = 'object' "
                    f"THEN meta ELSE '{{}}' END, '$.{key}', json(:v)) WHERE id = :id{guard}"
                ),
                params,
            )
        elif dialect == "postgresql":
            guard = ""
            if expect is not None:
                guard = f" AND COALESCE(CAST(CAST(meta AS jsonb)->'{SCENE_KEY}'->>'version' AS integer), -1) = :ev"
                params["ev"] = expect
            result = await session.execute(
                text(
                    f"UPDATE {table} SET meta = CAST((CASE WHEN jsonb_typeof(CAST(meta AS jsonb)) = 'object' THEN CAST(meta AS jsonb) "
                    f"ELSE CAST('{{}}' AS jsonb) END) "
                    f"|| jsonb_build_object('{key}', CAST(:v AS jsonb)) AS json) WHERE id = :id{guard}"
                ),
                params,
            )
        else:  # other databases: read-modify-write, still guarded by the in-process lock
            row = (await session.execute(select(Chat.meta).filter_by(id=chat_id))).first()
            if row is None:
                raise ChatNotSaved(chat_id)
            meta = _parse_json(row[0]) or {}
            current = (valid_scene(meta.get(SCENE_KEY)) or {}).get("version", -1) if meta.get(SCENE_KEY) else -1
            if expect is not None and current != expect:
                return False
            result = await session.execute(update(Chat).filter_by(id=chat_id).values(meta={**meta, key: value}))
        await session.commit()
    if result.rowcount == 0:
        if expect is None:
            raise ChatNotSaved(chat_id)
        await db_version(chat_id)  # raises ChatNotSaved if the chat is gone, else it's a conflict
        return False
    return True


def _lock(chat_id: str) -> asyncio.Lock:
    """One lock per chat in this process; it only cuts down on retries, the compare-and-swap is
    what keeps writers from different processes apart. Unused locks are dropped."""
    locks = shared_state().locks
    lock = locks.get(chat_id)
    if lock is None:
        if len(locks) > 2000:
            for key in [k for k, v in locks.items() if not v.locked()][:1000]:
                locks.pop(key, None)
        lock = locks[chat_id] = asyncio.Lock()
    return lock


def _temp_get(chat_id: str) -> Optional[dict]:
    temp = shared_state().temp
    scene = temp.get(chat_id)
    if scene is not None:
        temp.move_to_end(chat_id)
    return scene


def _temp_put(chat_id: str, scene: dict, limit: int = 300) -> None:
    state = shared_state()
    state.temp[chat_id] = scene
    state.temp.move_to_end(chat_id)
    while len(state.temp) > limit:
        old, _ = state.temp.popitem(last=False)
        state.temp_history.pop(old, None)


async def read_scene(chat_id: str) -> dict:
    """The drawing as it stands (a drawing from the original Excalidraw plugin is read as a start)."""
    if is_temp(chat_id):
        return copy.deepcopy(_temp_get(chat_id) or empty_scene())
    scene, legacy, _ = await db_read(chat_id)
    return scene or legacy or empty_scene()


async def read_version(chat_id: str) -> int:
    if is_temp(chat_id):
        return (_temp_get(chat_id) or empty_scene())["version"]
    return await db_version(chat_id)


async def read_history(chat_id: str) -> list:
    if is_temp(chat_id):
        return list(shared_state().temp_history.get(chat_id, []))
    return (await db_read(chat_id))[2]


async def write_history(chat_id: str, history: list) -> None:
    if is_temp(chat_id):
        shared_state().temp_history[chat_id] = history
    else:
        await db_write(chat_id, HISTORY_KEY, history, None)


def push_history(history: list, scene: dict, action: str, size: int, max_kb: int) -> list:
    """Keep the drawing as it was before a model's change, newest last, within count and size."""
    if size <= 0:
        return []
    entry = {"version": scene["version"], "action": action, "at": int(time.time()), "elements": scene["elements"]}
    out = [h for h in history if isinstance(h, dict) and isinstance(h.get("elements"), list)] + [entry]
    out = out[-size:]
    while len(out) > 1 and scene_bytes(out) > max_kb * 1024:
        out.pop(0)
    return out if scene_bytes(out) <= max_kb * 1024 else []


async def update_scene(chat_id: str, change: Callable, *, writer: str, limits: dict, history_action: str = "") -> dict:
    """Apply `change(scene)` and save the result as a new version.

    `change` returns a dict of the fields to replace ("elements", "files", "pending"), or None to
    keep the scene as it is. The new elements are checked against the limits (TooLarge). With
    `history_action`, the drawing as it was is kept for undo_whiteboard. Returns the new scene."""
    async with _lock(chat_id):
        for attempt in range(8):
            if is_temp(chat_id):
                current, expect, legacy = copy.deepcopy(_temp_get(chat_id) or empty_scene()), None, False
            else:
                stored, legacy_scene, _ = await db_read(chat_id)
                current = stored or legacy_scene or empty_scene()
                expect, legacy = (stored["version"] if stored else -1), stored is None and legacy_scene is not None
            fields = change(copy.deepcopy(current))
            if fields is None and not legacy:
                return current
            fields = fields or {}
            elements = fields.get("elements", current["elements"])
            check_limits(elements, limits.get("max_elements", 5000), limits.get("max_kb", 2048))
            version = current["version"] + 1
            scene = {
                "version": version,
                "writer": writer,
                "elements": elements,
                "updated_at": int(time.time()),
                "written": written_after(current["written"], current["elements"], elements, version),
                "files": fields.get("files", current["files"]),
                "pending": fields.get("pending", current["pending"])[:MAX_PENDING],
            }
            if is_temp(chat_id):
                _temp_put(chat_id, scene)
                saved = True
            else:
                saved = await db_write(chat_id, SCENE_KEY, scene, expect)
            if saved:
                if history_action:
                    try:
                        history = await read_history(chat_id)
                        await write_history(
                            chat_id,
                            push_history(history, current, history_action, limits.get("history", 10), limits.get("max_kb", 2048)),
                        )
                    except Exception:
                        log.warning("whiteboard: could not keep the undo step", exc_info=True)
                return scene
            await asyncio.sleep(0.02 * (attempt + 1) + random.random() * 0.03)
    raise Busy("The drawing is being changed by someone else right now; try again.")


async def undo_scene(chat_id: str, *, limits: dict) -> Optional[dict]:
    """Put back the drawing as it was before the model's last change. None when there's nothing."""
    history = await read_history(chat_id)
    if not history:
        return None
    entry = history[-1]
    scene = await update_scene(chat_id, lambda s: {"elements": entry["elements"]}, writer="undo", limits=limits)
    await write_history(chat_id, history[:-1])
    return scene


# --------------------------------------------------------------------------- images
# Pasted and dropped images go to Open WebUI's own file storage (local disk, S3, GCS or Azure,
# whatever the instance uses), not into chat.meta, which Open WebUI sends to the browser every
# time the chat opens. The scene keeps only Excalidraw's file id -> Open WebUI file id.


async def store_image(user_id: str, chat_id: str, file_id: str, mime: str, data: bytes) -> str:
    """Save the bytes and return the new Open WebUI file id."""
    import io
    import uuid

    from open_webui.models.files import FileForm, Files
    from open_webui.storage.provider import Storage

    owui_id = str(uuid.uuid4())
    extension = {"image/svg+xml": "svg", "image/jpeg": "jpg"}.get(mime, mime.split("/")[-1])
    name = f"whiteboard-{file_id[:40]}.{extension}"
    _, path = await asyncio.to_thread(
        Storage.upload_file, io.BytesIO(data), f"{owui_id}_{name}", {"OpenWebUI-User-Id": user_id, "OpenWebUI-File-Id": owui_id}
    )
    await Files.insert_new_file(
        user_id,
        FileForm(
            id=owui_id,
            filename=name,
            path=path,
            data={},
            meta={"name": name, "content_type": mime, "size": len(data), "whiteboard_chat": chat_id},
        ),
    )
    return owui_id


async def load_image(owui_id: str) -> Optional[bytes]:
    from open_webui.models.files import Files
    from open_webui.storage.provider import Storage

    record = await Files.get_file_by_id(owui_id)
    if record is None or not record.path:
        return None
    path = await asyncio.to_thread(Storage.get_file, record.path)

    def read() -> bytes:
        with open(path, "rb") as handle:
            return handle.read()

    return await asyncio.to_thread(read)


async def delete_images(owui_ids: list) -> int:
    from open_webui.models.files import Files
    from open_webui.storage.provider import Storage

    removed = 0
    for owui_id in owui_ids:
        try:
            record = await Files.get_file_by_id(owui_id)
            if record is None:
                continue
            if record.path:
                await asyncio.to_thread(Storage.delete_file, record.path)
            await Files.delete_file_by_id(owui_id)
            removed += 1
        except Exception:
            log.warning("whiteboard: could not delete image %s", owui_id, exc_info=True)
    return removed


async def images_of_chat(chat_id: str, user_id: Optional[str] = None) -> list:
    """Open WebUI file ids of the images saved for a chat (or, with chat_id "*", for every chat of
    `user_id` that no longer exists)."""
    from open_webui.internal.db import get_async_db_context
    from open_webui.models.chats import Chat
    from open_webui.models.files import File
    from sqlalchemy import select

    async with get_async_db_context() as session:
        query = select(File.id, File.meta)
        if user_id:
            query = query.filter(File.user_id == user_id)
        rows = (await session.execute(query)).all()
        found = []
        for owui_id, meta in rows:
            meta = _parse_json(meta) or {}
            owner_chat = meta.get("whiteboard_chat") if isinstance(meta, dict) else None
            if not owner_chat:
                continue
            if chat_id == "*":
                exists = (await session.execute(select(Chat.id).filter_by(id=owner_chat))).first()
                if exists is None:
                    found.append(owui_id)
            elif owner_chat == chat_id:
                found.append(owui_id)
    return found


# ------------------------------------------------------------------------------------------------
# The editor page. Served at PREFIX/view/<chat id> inside the Artifacts panel. Everything it
# needs from the server is in CONFIG; the API calls carry the token in it.
# ------------------------------------------------------------------------------------------------

EDITOR_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Whiteboard</title>
<link rel="stylesheet" href="__CSS__">
<script type="importmap" nonce="__NONCE__">__IMPORT_MAP__</script>
<style nonce="__NONCE__">
html,body,#root{height:100%;margin:0}
body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.library-menu-browse-button{display:none!important}
#wb-status{position:fixed;right:12px;bottom:12px;z-index:10;display:flex;align-items:center;gap:6px;
  padding:5px 10px;border-radius:999px;font-size:12px;line-height:1;background:rgba(255,255,255,.92);
  color:#3d3d3d;box-shadow:0 1px 4px rgba(0,0,0,.18);pointer-events:none;transition:opacity .3s}
#wb-status[hidden]{display:flex;opacity:0}
#wb-status i{width:7px;height:7px;border-radius:50%;background:#9e9e9e;display:inline-block}
#wb-status[data-tone=ok] i{background:#2f9e44}#wb-status[data-tone=busy] i{background:#4a6cf7}
#wb-status[data-tone=warn] i{background:#e8a317}#wb-status[data-tone=err] i{background:#e03131}
.wb-dark #wb-status{background:rgba(35,35,41,.92);color:#e3e3e8}
#wb-fatal{position:fixed;inset:0;display:none;align-items:center;justify-content:center;padding:24px;
  text-align:center;background:#fff;color:#222;z-index:20;font-size:15px;line-height:1.5}
.wb-dark #wb-fatal{background:#121212;color:#e3e3e8}
#wb-fatal b{display:block;font-size:17px;margin-bottom:6px}
</style>
</head>
<body>
<div id="root"></div>
<div id="wb-status" role="status" aria-live="polite" hidden><i></i><span></span></div>
<div id="wb-fatal" role="alert"><div><b></b><span></span></div></div>
<script type="module" nonce="__NONCE__">
const CONFIG = __CONFIG__;
window.EXCALIDRAW_ASSET_PATH = CONFIG.assets + "/";

const statusEl = document.getElementById("wb-status");
let statusTimer = null;
function status(text, tone = "ok", sticky = false) {
  statusEl.querySelector("span").textContent = text;
  statusEl.dataset.tone = tone;
  statusEl.hidden = false;
  clearTimeout(statusTimer);
  if (!sticky) statusTimer = setTimeout(() => { statusEl.hidden = true; }, 2200);
}
function fatal(title, text) {
  const box = document.getElementById("wb-fatal");
  box.querySelector("b").textContent = title;
  box.querySelector("span").textContent = text;
  box.style.display = "flex";
}

// Open WebUI's own theme when the page shares its origin, else the system's.
function darkTheme() {
  let saved = "";
  try { saved = localStorage.getItem("theme") || ""; } catch (e) {}
  if (/dark|oled/.test(saved)) return true;
  if (/light|her/.test(saved)) return false;
  return matchMedia("(prefers-color-scheme: dark)").matches;
}
const dark = darkTheme();
document.documentElement.classList.toggle("wb-dark", dark);

let React, createRoot, X;
try {
  React = (await import("react")).default;
  ({ createRoot } = await import("react-dom/client"));
  X = await import("@excalidraw/excalidraw");
} catch (error) {
  fatal("The editor could not load", "Its code didn't download. If this server has no internet access, ask your administrator to host the editor (see the plugin's README).");
  throw error;
}
const { Excalidraw, MainMenu, convertToExcalidrawElements, restoreElements } = X;

// ---- element repair (adapted from the original Excalidraw plugin's static/elements.js, MIT).
// Models write Excalidraw skeletons, often with gaps. A non-finite x/y blanks the canvas
// (zoom "NaN%") with no way back, so geometry is repaired before and after conversion.
const num = (v) => (typeof v === "boolean" || v === "" || v === null ? NaN : Number(v));
const finite = (v) => Number.isFinite(num(v));
const mid = (e) => [num(e.x) + Math.abs(num(e.width) || 0) / 2, num(e.y) + Math.abs(num(e.height) || 0) / 2];
const edge = (e, to) => {
  const [cx, cy] = mid(e); const dx = to[0] - cx, dy = to[1] - cy;
  const w = Math.abs(num(e.width) || 0) / 2, h = Math.abs(num(e.height) || 0) / 2;
  const s = Math.min(dx ? w / Math.abs(dx) : Infinity, dy ? h / Math.abs(dy) : Infinity);
  return Number.isFinite(s) ? [cx + dx * s, cy + dy * s] : [cx, cy];
};
const repair = (els, converted) => {
  const list = (Array.isArray(els) ? els : [])
    .filter((e) => e && typeof e === "object" && !Array.isArray(e))
    .map((e) => ({ ...e, id: e.id || crypto.randomUUID() }));
  const byId = new Map(list.map((e) => [e.id, e]));
  const route = (e) => {
    const a = byId.get(e.start?.id), b = byId.get(e.end?.id);
    if (!a || !b || !finite(a.x) || !finite(a.y) || !finite(b.x) || !finite(b.y)) return null;
    const p = edge(a, mid(b)), q = edge(b, mid(a));
    return { x: p[0], y: p[1], points: [[0, 0], [q[0] - p[0], q[1] - p[1]]] };
  };
  return list.map((source) => {
    const e = { ...source };
    const ends = !converted && (e.type === "arrow" || e.type === "line") && !(finite(e.x) && finite(e.y)) ? route(e) : null;
    e.x = finite(e.x) ? num(e.x) : 0;
    e.y = finite(e.y) ? num(e.y) : 0;
    for (const k of ["width", "height", "angle", "fontSize"]) {
      const fallback = k === "fontSize" ? 16 : 0;
      if (!(k in e)) { if (converted && k !== "fontSize") e[k] = fallback; continue; }
      if (finite(e[k])) e[k] = num(e[k]); else if (converted) e[k] = fallback; else delete e[k];
    }
    if (Array.isArray(e.points)) {
      e.points = e.points.filter((p) => Array.isArray(p) && finite(p[0]) && finite(p[1])).map(([x, y]) => [num(x), num(y)]);
      if (!e.points.length) {
        if (converted && (e.type === "arrow" || e.type === "line")) e.points = [[0, 0], [1, 0]]; else delete e.points;
      }
    }
    if (typeof e.label === "string") e.label = { text: e.label };
    if (ends) Object.assign(e, ends);
    return e;
  });
};
const needsConversion = (els) => (Array.isArray(els) ? els : []).some(
  (e) => e && typeof e === "object" && (!("seed" in e) || "label" in e || "start" in e || "end" in e));
const SHAPES = new Set(["rectangle", "ellipse", "diamond"]);
const LABELLED = new Set([...SHAPES, "arrow", "line"]);
const LABEL_STYLE = ["fontSize", "fontFamily", "textAlign", "verticalAlign", "strokeColor"];
const overflowing = (box, t) => !finite(t.width) || !finite(t.height) || num(t.width) > num(box.width) + 1 || num(t.height) > num(box.height) + 1;
// A stored shape whose text outgrew it is handed back to the conversion with its text as a
// label, which wraps the words to the shape's width and grows its height.
const fit = (els) => {
  const bound = new Map();
  for (const e of els) { const h = e.type === "text" ? e.containerId : null; if (h && !bound.has(h)) bound.set(h, e); }
  const labels = new Map();
  for (const e of els) {
    if (!LABELLED.has(e.type)) continue;
    const t = bound.get(e.id);
    if (!t || "label" in e || !SHAPES.has(e.type) || !overflowing(e, t)) continue;
    const label = {};
    for (const k of LABEL_STYLE) if (k in t) label[k] = t[k];
    label.text = typeof t.text === "string" ? t.text : "";
    labels.set(e.id, label);
  }
  if (!labels.size) return els;
  return els.filter((e) => !(e.type === "text" && labels.has(e.containerId) && bound.get(e.containerId) === e)).map((e) => {
    const label = labels.get(e.id);
    if (!label) return e;
    const box = { ...e, label, boundElements: (e.boundElements || []).filter((b) => b.type !== "text") };
    for (const k of ["width", "height"]) if (num(box[k]) < 1) delete box[k];
    return box;
  });
};
const geometry = (t) => {
  const kept = {};
  for (const k of ["x", "y", "angle"]) if (finite(t[k])) kept[k] = num(t[k]);
  for (const k of ["width", "height"]) if (num(t[k]) > 0) kept[k] = num(t[k]);
  return kept;
};
const through = (stored, given) => {
  const rebuilt = new Set(given.filter((e) => "label" in e).map((e) => e.id));
  const kept = new Map(stored.filter((e) => e.type === "text" && "seed" in e && !rebuilt.has(e.containerId)).map((e) => [e.id, e]));
  return repair(convertToExcalidrawElements(given, { regenerateIds: false }), true).map((e) => {
    const was = e.type === "text" ? kept.get(e.id) : null;
    return was ? { ...e, ...geometry(was) } : e;
  });
};
function normalize(els) {
  const whole = repair(els, false);
  if (!needsConversion(whole) && fit(whole) === whole) return whole;
  const once = through(whole, fit(whole));
  const again = fit(once);
  return again === once ? once : through(once, again);
}

// ---- server calls
let token = CONFIG.token;
const api_url = (path, query = "") => `${CONFIG.base}/api/${path}/${encodeURIComponent(CONFIG.chat)}${query}${query ? "&" : "?"}t=${encodeURIComponent(token)}`;
async function call(path, { query = "", method = "GET", body = null, raw = false, keepalive = false } = {}) {
  for (let attempt = 0; attempt < 2; attempt++) {
    const r = await fetch(api_url(path, query), {
      method, keepalive, credentials: "same-origin", cache: "no-store",
      headers: body ? { "content-type": "application/json" } : {},
      body: body ? JSON.stringify(body) : null,
    });
    if (r.status === 401 && attempt === 0 && (await refreshToken())) continue;
    if (!r.ok) { const e = new Error(`HTTP ${r.status}`); e.status = r.status; try { e.detail = (await r.json()).detail; } catch (x) {} throw e; }
    return raw ? r : r.json();
  }
}
// A new token from the person's Open WebUI session, so an editor left open outlives its token.
async function refreshToken() {
  try {
    const r = await fetch(`${CONFIG.base}/token/${encodeURIComponent(CONFIG.chat)}`, { credentials: "same-origin", cache: "no-store" });
    if (!r.ok) return false;
    const d = await r.json();
    if (d.mode !== CONFIG.mode) { location.reload(); return false; }
    token = d.token;
    return true;
  } catch (e) { return false; }
}
function gone(error) {
  if (error.status === 401 || error.status === 403 || error.status === 404) {
    stopped = true;
    fatal(error.status === 404 ? "This drawing isn't available" : "Your session ended",
      error.status === 404 ? "The chat was deleted, or it's no longer shared with you." : "Sign in to Open WebUI again, then reopen this chat.");
    return true;
  }
  return false;
}

// ---- state
const me = crypto.randomUUID();
const writable = CONFIG.mode === "w";
const hash = (els) => els.map((e) => e.id + ":" + e.version).join(",");
let api = null, version = -1, lastHash = "", pointerDown = false, timer = null;
let saving = false, pending = null, stopped = false, failures = 0, scene = null;
const sentFiles = new Set(Object.keys(CONFIG.files || {}));
const loadingFiles = new Set();
let converting = false;

function show(els, { refit = true } = {}) {
  const shown = normalize(els);
  lastHash = hash(shown);
  api.updateScene({ elements: shown });
  if (refit) fitView(shown);
  return shown;
}
function adopt(next, { refit = true } = {}) {
  scene = next;
  version = next.version;
  for (const id of Object.keys(next.files || {})) sentFiles.add(id);
  const shown = show(next.elements, { refit });
  loadImages(shown);
  if (writable && needsConversion(next.elements)) save(shown);
  if (writable && (next.pending || []).some((p) => !p.error)) convertMermaid(next.pending);
}

async function save(elements, extra = null) {
  if (!writable || stopped) return;
  timer = null;
  if (saving) { pending = { elements, extra: extra || pending?.extra || null }; return; }
  saving = true;
  status("Saving…", "busy", true);
  try {
    const d = await call("scene", { method: "POST", body: { client: me, base: version, elements: elements.filter((e) => !e.isDeleted), ...(extra || {}) } });
    failures = 0;
    if (!d.merged) { version = d.version; status("Saved", "ok"); }
    else { status("Merged with the assistant's changes", "ok"); if (timer === null && pending === null) adopt(d.scene, { refit: false }); }
  } catch (error) {
    if (!gone(error)) {
      if (error.status === 413) status(error.detail || "Too large to save", "err", true);
      else { failures++; status("Offline: your changes will be saved when the connection is back", "warn", true); pending = pending || { elements, extra }; }
    }
  }
  saving = false;
  if (pending && !stopped) scheduleRetry();
}
// A save that failed is tried again with a growing pause, and at once when the browser says the
// connection is back. Until then the editor keeps showing the person's own, unsaved, drawing.
let retryTimer = null;
function scheduleRetry() {
  clearTimeout(retryTimer);
  retryTimer = setTimeout(flushPending, failures ? Math.min(30000, 1000 * 2 ** failures) : 0);
}
function flushPending() {
  clearTimeout(retryTimer);
  retryTimer = null;
  if (pending && !saving && !stopped) { const p = pending; pending = null; save(p.elements, p.extra); }
}
addEventListener("online", () => { failures = 0; flushPending(); if (api && !stopped) setTimeout(poll, 100); });

function onChange(elements, appState, files) {
  if (!writable) return;
  if (files) uploadImages(files);
  const h = hash(elements);
  if (h === lastHash) return;
  lastHash = h;
  clearTimeout(timer);
  timer = setTimeout(() => save(elements), 700);
}

function fitView(els) {
  if (api && els.length) api.scrollToContent(els, { fitToViewport: true, animate: true });
}
function recover() {
  if (!api) return;
  const s = api.getAppState();
  if (Number.isFinite(s.zoom?.value) && Number.isFinite(s.scrollX) && Number.isFinite(s.scrollY)) return;
  api.updateScene({ appState: { zoom: { value: 1 }, scrollX: 0, scrollY: 0 } });
  fitView(api.getSceneElements());
}

// ---- images: uploaded once, fetched when an element needs one the editor doesn't have
async function uploadImages(files) {
  for (const [id, file] of Object.entries(files)) {
    if (sentFiles.has(id) || !file?.dataURL) continue;
    sentFiles.add(id);
    if (!CONFIG.allowImages) { status("Images are turned off on this server", "warn"); continue; }
    if (file.dataURL.length * 0.75 > CONFIG.maxImageBytes) { status("That image is too large to keep", "err"); continue; }
    try {
      await call("files", { method: "POST", body: { id, mimeType: file.mimeType, dataURL: file.dataURL } });
    } catch (error) {
      sentFiles.delete(id);
      if (!gone(error)) status(error.detail || "The image couldn't be saved", "err");
    }
  }
}
async function loadImages(els) {
  if (!api) return;
  const have = api.getFiles();
  const wanted = [...new Set(els.filter((e) => e.type === "image" && e.fileId && !have[e.fileId]).map((e) => e.fileId))];
  for (const id of wanted) {
    if (loadingFiles.has(id)) continue;
    loadingFiles.add(id);
    try {
      const r = await call("files", { query: `?file=${encodeURIComponent(id)}`, raw: true });
      const blob = await r.blob();
      const dataURL = await new Promise((ok, no) => { const f = new FileReader(); f.onload = () => ok(f.result); f.onerror = no; f.readAsDataURL(blob); });
      api.addFiles([{ id, dataURL, mimeType: blob.type || "image/png", created: Date.now() }]);
    } catch (error) { if (!gone(error)) loadingFiles.delete(id); }
  }
}

// ---- Mermaid diagrams the model added: converted here, where the browser can lay them out
async function convertMermaid(list) {
  if (converting) return;
  converting = true;
  const resolved = [], failed = [], added = [];
  try {
    const { parseMermaidToExcalidraw } = await import("@excalidraw/mermaid-to-excalidraw");
    let offsetY = 0;
    const current = api.getSceneElements();
    if (current.length) offsetY = Math.max(...current.map((e) => (e.y || 0) + (e.height || 0))) + 80;
    for (const item of list) {
      if (item.error) continue;
      try {
        const { elements, files } = await parseMermaidToExcalidraw(item.code, { themeVariables: { fontSize: "16px" } });
        const full = convertToExcalidrawElements(elements, { regenerateIds: true });
        const dx = Number.isFinite(item.x) ? item.x : 0, dy = Number.isFinite(item.y) ? item.y : offsetY;
        const minX = Math.min(...full.map((e) => e.x)), minY = Math.min(...full.map((e) => e.y));
        for (const e of full) { e.x += dx - minX; e.y += dy - minY; }
        if (files) { api.addFiles(Object.values(files)); }
        added.push(...full);
        resolved.push(item.id);
        offsetY = Math.max(...full.map((e) => e.y + (e.height || 0))) + 80;
      } catch (error) {
        failed.push({ id: item.id, error: String(error?.message || error).slice(0, 300) });
      }
    }
  } catch (error) {
    for (const item of list) if (!item.error) failed.push({ id: item.id, error: "The Mermaid converter couldn't load." });
  }
  converting = false;
  if (!resolved.length && !failed.length) return;
  const elements = [...api.getSceneElementsIncludingDeleted().filter((e) => !e.isDeleted), ...added];
  lastHash = hash(elements);
  api.updateScene({ elements });
  if (added.length) fitView(elements);
  if (failed.length) status("A Mermaid diagram couldn't be drawn; the assistant can see why", "warn");
  save(elements, { resolved, failed });
}

// ---- keeping up with the assistant
async function poll() {
  if (stopped) return;
  try {
    if (api && ready && !pointerDown && timer === null && !saving && pending === null) {
      const d = await call("scene", { query: `?since=${version}` });
      failures = 0;
      if (d.changed && !saving && timer === null) {
        adopt(d.scene);
        if (d.scene.writer === "tool" || d.scene.writer === "undo") status("Updated by the assistant", "ok");
      }
    }
    else if (pending && !saving) { failures = 0; flushPending(); }
  } catch (error) {
    if (gone(error)) return;
    failures++;
    status("Offline: trying again…", "warn", true);
  }
  recover();
  const every = document.hidden ? Math.max(10000, CONFIG.poll) : CONFIG.poll;
  setTimeout(poll, failures ? Math.min(30000, every * 2 ** failures) : every);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && api && !stopped) setTimeout(poll, 50); });
// Save what's still waiting when the panel closes (small drawings only: browsers cap keepalive).
addEventListener("pagehide", () => {
  if (!writable || timer === null || !api) return;
  clearTimeout(timer);
  const body = { client: me, base: version, elements: api.getSceneElements() };
  if (JSON.stringify(body).length < 60000) call("scene", { method: "POST", body, keepalive: true }).catch(() => {});
});

// ---- start
let first;
try {
  first = (await call("scene")).scene;
} catch (error) {
  if (!gone(error)) fatal("The drawing couldn't be loaded", "Check your connection, then reopen the panel.");
  throw error;
}
scene = first;
version = first.version;
// Text is measured when it's converted, so the model's text waits for Excalidraw's fonts: measured
// with a fallback font, a title comes out too narrow and is cut off for good.
const initial = repair(first.elements, true).filter((e) => "seed" in e && !needsConversion([e]));
lastHash = hash(initial);

async function fontsReady() {
  try {
    await Promise.race([
      Promise.all(["20px Excalifont", "20px Nunito", "20px 'Lilita One'", "20px 'Comic Shanns'"].map((f) => document.fonts.load(f))).then(() => document.fonts.ready),
      new Promise((ok) => setTimeout(ok, 4000)),
    ]);
  } catch (e) {}
}
// Text saved with the wrong size (measured before its font loaded) is measured again once.
function remeasure(els) {
  if (!restoreElements) return els;
  try {
    const fixed = restoreElements(els, null, { refreshDimensions: true, repairBindings: true });
    const before = new Map(els.map((e) => [e.id, e]));
    const changed = fixed.some((e) => e.type === "text" && before.get(e.id) &&
      (Math.abs((before.get(e.id).width || 0) - e.width) > 0.5 || Math.abs((before.get(e.id).height || 0) - e.height) > 0.5));
    return changed ? fixed : els;
  } catch (e) { return els; }
}
async function settle() {
  await fontsReady();
  let els;
  try { els = normalize(first.elements); }
  catch (error) { console.error(error); els = initial; }
  const measured = remeasure(els);
  scene = first;
  version = first.version;
  lastHash = hash(measured);
  api.updateScene({ elements: measured });
  fitView(measured);
  loadImages(measured);
  if (writable && (measured !== els || needsConversion(first.elements))) save(measured);
  if (writable && (first.pending || []).some((p) => !p.error)) convertMermaid(first.pending);
  ready = true;
}
let ready = false;

const D = MainMenu.DefaultItems;
const menu = React.createElement(MainMenu, null,
  React.createElement(D.SaveAsImage), React.createElement(D.Export), React.createElement(D.SearchMenu),
  writable ? React.createElement(D.ClearCanvas) : null, React.createElement(MainMenu.Separator),
  React.createElement(D.ToggleTheme), React.createElement(D.ChangeCanvasBackground));

createRoot(document.getElementById("root")).render(
  React.createElement(Excalidraw, {
    // Excalidraw's dark theme inverts the canvas, so the stored background stays white.
    initialData: { elements: initial, scrollToContent: initial.length > 0, appState: { viewBackgroundColor: "#ffffff" } },
    excalidrawAPI: (a) => {
      api = a;
      window.__whiteboard = { api: a, get version() { return version; }, get scene() { return scene; }, get saving() { return saving || timer !== null; } };
      setTimeout(settle, 0);
    },
    onChange,
    onPointerDown: () => { pointerDown = true; },
    onPointerUp: () => { pointerDown = false; },
    theme: dark ? "dark" : "light",
    viewModeEnabled: !writable,
    validateEmbeddable: CONFIG.allowEmbeds ? undefined : false,
    UIOptions: { canvasActions: { loadScene: false } },
  }, menu),
);
if (!writable) status("Read only: you can look, not change", "muted", true);
poll();
</script>
</body>
</html>
"""

HELP_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Whiteboard</title>
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;box-sizing:border-box;
font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#fff;color:#222}
@media (prefers-color-scheme:dark){body{background:#121212;color:#e3e3e8}code{background:#2a2a30}}
main{max-width:440px}h1{font-size:18px;margin:0 0 8px}code{background:#f1f1f4;padding:1px 5px;border-radius:4px}
ol{padding-left:20px}
</style></head><body><main>__BODY__</main></body></html>
"""

HELP_SIGN_IN = """<h1>The whiteboard needs one setting</h1>
<p>Open WebUI shows artifacts in a sealed frame, so the whiteboard can't tell who you are yet.</p>
<ol><li>Open <b>Settings → Interface</b> (an administrator can also turn it on for everyone in
the default interface settings).</li>
<li>Turn on <b>iframe Sandbox Allow Same Origin</b>.</li>
<li>Reopen this chat.</li></ol>
<p>If it's already on, sign in to Open WebUI again.</p>"""

HELP_NOT_FOUND = """<h1>This drawing isn't available</h1>
<p>The chat was deleted, or it isn't shared with you.</p>"""


def asset_settings(valves) -> dict:
    """Where the browser loads the editor from, in this order:
    1. ASSETS_URL, a web address an administrator hosts it at;
    2. a folder on the server (ASSETS_DIR, by default <DATA_DIR>/excalidraw-whiteboard), served
       by this function itself, so a server without internet access needs nothing else;
    3. esm.sh, a public CDN (the default when neither is set up)."""
    url = (valves.ASSETS_URL or "").strip().rstrip("/")
    if url and re.fullmatch(r"(?:https?://|/)[A-Za-z0-9._~:/?#\[\]@!$&()*+,;=%-]*", url):
        origin = "" if url.startswith("/") else "{0.scheme}://{0.netloc}".format(urlparse(url))
        return {
            "kind": "url",
            "assets": url,
            "css": f"{url}/index.css",
            "imports": {
                "react": f"{url}/react.js",
                "react-dom/client": f"{url}/react-dom-client.js",
                "@excalidraw/excalidraw": f"{url}/excalidraw.js",
                "@excalidraw/mermaid-to-excalidraw": f"{url}/excalidraw.js",
            },
            "origin": origin,
        }
    folder = assets_dir(valves)
    if folder:
        base = f"{PREFIX}/assets"
        return {
            "kind": "local",
            "assets": base,
            "css": f"{base}/index.css",
            "imports": {
                "react": f"{base}/react.js",
                "react-dom/client": f"{base}/react-dom-client.js",
                "@excalidraw/excalidraw": f"{base}/excalidraw.js",
                "@excalidraw/mermaid-to-excalidraw": f"{base}/excalidraw.js",
            },
            "origin": "",
        }
    excalidraw = f"https://esm.sh/@excalidraw/excalidraw@{EXCALIDRAW_VERSION}"
    react, react_dom = (f"https://esm.sh/{p}@{REACT_VERSION}" for p in ("react", "react-dom"))
    return {
        "kind": "esm.sh",
        "assets": f"{excalidraw}/dist/prod",
        "css": f"{excalidraw}/dist/prod/index.css",
        "imports": {
            "react": react,
            "react/jsx-runtime": f"{react}/jsx-runtime",
            "react-dom": react_dom,
            "react-dom/client": f"{react_dom}/client",
            "@excalidraw/excalidraw": f"{excalidraw}?external=react,react-dom",
            "@excalidraw/mermaid-to-excalidraw": f"https://esm.sh/@excalidraw/mermaid-to-excalidraw@{MERMAID_VERSION}",
        },
        "origin": "https://esm.sh",
    }


def assets_dir(valves) -> Optional[str]:
    """The folder holding a self-hosted editor (with excalidraw.js in it), or None."""
    folder = (valves.ASSETS_DIR or "").strip()
    if not folder:
        try:
            from open_webui.env import DATA_DIR

            folder = os.path.join(str(DATA_DIR), "excalidraw-whiteboard")
        except Exception:
            return None
    folder = os.path.realpath(folder)
    return folder if os.path.isfile(os.path.join(folder, "excalidraw.js")) else None


def content_security_policy(nonce: str, origin: str, allow_embeds: bool) -> str:
    extra = f" {origin}" if origin else ""
    return "; ".join(
        [
            "default-src 'none'",
            f"script-src 'self' 'nonce-{nonce}' 'wasm-unsafe-eval'{extra}",
            f"style-src 'self' 'unsafe-inline'{extra}",
            f"font-src 'self' data: blob:{extra}",
            f"img-src 'self' data: blob:{extra}",
            f"connect-src 'self' data: blob:{extra}",
            f"worker-src 'self' blob:{extra}",
            "frame-src https:" if allow_embeds else "frame-src 'none'",
            "object-src 'none'",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'self'",
        ]
    )


def editor_page(config: dict, assets: dict, nonce: str) -> str:
    import_map = json.dumps({"imports": assets["imports"]}).replace("</", "<\\/")
    config_json = json.dumps(config).replace("</", "<\\/")
    return (
        EDITOR_HTML.replace("__IMPORT_MAP__", import_map)
        .replace("__CSS__", _html.escape(assets["css"], quote=True))
        .replace("__NONCE__", nonce)
        .replace("__CONFIG__", config_json)
    )


def help_page(body: str) -> str:
    return HELP_HTML.replace("__BODY__", body)


def editor_artifact(chat_id: str) -> str:
    """The artifact that opens this chat's whiteboard in the Artifacts panel."""
    src = f"{PREFIX}/view/{quote(chat_id, safe='')}"
    return (
        f'<iframe src="{src}" title="Whiteboard" '
        'style="position:fixed;inset:0;width:100%;height:100%;border:0" '
        'allow="clipboard-read; clipboard-write"></iframe>'
    )


# ------------------------------------------------------------------------------------------------
# Routes
# ------------------------------------------------------------------------------------------------


def limits_of(valves) -> dict:
    return {
        "max_elements": valves.MAX_ELEMENTS,
        "max_kb": valves.MAX_DRAWING_KB,
        "history": valves.UNDO_STEPS,
    }


def for_editor(scene: dict) -> dict:
    """What the editor gets: the scene without bookkeeping or storage ids."""
    out = {k: v for k, v in scene.items() if k not in ("written", "files")}
    out["files"] = {fid: {"mime": f.get("mime"), "size": f.get("size")} for fid, f in (scene.get("files") or {}).items() if isinstance(f, dict)}
    return out


async def read_body(request, limit: int) -> bytes:
    """The request body, refused (413) beyond `limit` bytes without reading it all into memory."""
    from fastapi import HTTPException

    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, "Too large to save.")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(413, "Too large to save.")
        chunks.append(chunk)
    return b"".join(chunks)


def make_router(function_id: str, valves_cls):
    from fastapi import APIRouter, HTTPException
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

    router = APIRouter(prefix=PREFIX)

    async def valves():
        return await stored_valves(valves_cls, function_id)

    async def active() -> None:
        if not await function_is_active(function_id):
            raise HTTPException(404, "Not found")

    async def authorise(chat_id: str, t: str, write: bool) -> dict:
        """The token's holder, after checking it is valid for this chat and still allowed."""
        await active()
        if not CHAT_ID.fullmatch(chat_id):
            raise HTTPException(404, "Not found")
        holder = read_token(token_secret(function_id), t, chat_id)
        if holder is None:
            raise HTTPException(401, "This editor's session ended.")
        if write and holder["mode"] != "w":
            raise HTTPException(403, "This drawing is read only for you.")
        if not await still_allowed(holder["user"], chat_id, holder["mode"]):
            raise HTTPException(404, "Not found")
        return holder

    def page(body: str, code: int) -> HTMLResponse:
        return HTMLResponse(
            help_page(body),
            status_code=code,
            headers={**NO_STORE, "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'", "X-Content-Type-Options": "nosniff"},
        )

    @router.get("/view/{chat_id}", response_class=HTMLResponse)
    async def view(request: Request, chat_id: str):
        await active()
        if not CHAT_ID.fullmatch(chat_id):
            return page(HELP_NOT_FOUND, 404)
        user = await session_user(request)
        if user is None:
            return page(HELP_SIGN_IN, 401)
        mode = await chat_access(user, chat_id)
        if mode is None:
            return page(HELP_NOT_FOUND, 404)
        v = await valves()
        assets = asset_settings(v)
        nonce = secrets.token_urlsafe(16)
        try:
            files = (await read_scene(chat_id)).get("files") or {}
        except ChatNotSaved:
            files = {}
        config = {
            "chat": chat_id,
            "base": PREFIX,
            "mode": mode,
            "token": mint_token(token_secret(function_id), chat_id, user.id, mode, v.SESSION_TOKEN_HOURS),
            "assets": assets["assets"],
            "poll": int(max(0.5, v.POLL_SECONDS) * 1000),
            "allowImages": v.ALLOW_IMAGES,
            "allowEmbeds": v.ALLOW_EMBEDS,
            "maxImageBytes": int(v.MAX_IMAGE_MB * 1024 * 1024),
            "files": {fid: True for fid in files},
        }
        return HTMLResponse(
            editor_page(config, assets, nonce),
            headers={
                **NO_STORE,
                "Content-Security-Policy": content_security_policy(nonce, assets["origin"], v.ALLOW_EMBEDS),
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/token/{chat_id}")
    async def fresh_token(request: Request, chat_id: str):
        await active()
        user = await session_user(request)
        if user is None:
            raise HTTPException(401, "Sign in to Open WebUI first.")
        if not CHAT_ID.fullmatch(chat_id):
            raise HTTPException(404, "Not found")
        mode = await chat_access(user, chat_id)
        if mode is None:
            raise HTTPException(404, "Not found")
        v = await valves()
        token = mint_token(token_secret(function_id), chat_id, user.id, mode, v.SESSION_TOKEN_HOURS)
        return JSONResponse({"token": token, "mode": mode}, headers=NO_STORE)

    @router.get("/api/scene/{chat_id}")
    async def get_scene(chat_id: str, t: str = "", since: int = -1):
        await authorise(chat_id, t, write=False)
        try:
            if since >= 0 and await read_version(chat_id) == since:
                return JSONResponse({"changed": False, "version": since}, headers=NO_STORE)
            scene = await read_scene(chat_id)
        except ChatNotSaved:
            raise HTTPException(404, "Not found") from None
        return JSONResponse({"changed": True, "version": scene["version"], "scene": for_editor(scene)}, headers=NO_STORE)

    @router.post("/api/scene/{chat_id}")
    async def put_scene(request: Request, chat_id: str, t: str = ""):
        await authorise(chat_id, t, write=True)
        v = await valves()
        raw = await read_body(request, v.MAX_DRAWING_KB * 1024 * 2 + 65536)
        try:
            body = json.loads(raw)
            elements, client, base = body["elements"], str(body.get("client", ""))[:64], body.get("base")
            if not isinstance(elements, list) or not all(isinstance(e, dict) for e in elements):
                raise ValueError
            if base is not None and (isinstance(base, bool) or not isinstance(base, int)):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise HTTPException(400, "Expected {client, base, elements}.") from None
        elements, _ = sanitize(elements, allow_images=v.ALLOW_IMAGES, allow_embeds=v.ALLOW_EMBEDS)
        resolved, failed = body.get("resolved"), body.get("failed")
        merged = False

        def change(scene: dict):
            nonlocal merged
            if base is None or base >= scene["version"]:
                new = elements
            else:
                new = rebase(elements, scene["elements"], scene["written"], base)
                merged = new != elements
            pending = resolve_pending(scene["pending"], resolved, failed) if (resolved or failed) else scene["pending"]
            if new == scene["elements"] and pending == scene["pending"]:
                return None
            return {"elements": new, "pending": pending}

        try:
            scene = await update_scene(chat_id, change, writer=f"editor:{client}", limits=limits_of(v))
        except ChatNotSaved:
            raise HTTPException(404, "Not found") from None
        except TooLarge as error:
            raise HTTPException(413, str(error)) from None
        except Busy as error:
            raise HTTPException(503, str(error)) from None
        reply = {"version": scene["version"], "merged": merged}
        if merged:
            reply["scene"] = for_editor(scene)
        return JSONResponse(reply, headers=NO_STORE)

    @router.get("/api/files/{chat_id}")
    async def get_file(chat_id: str, t: str = "", file: str = ""):
        await authorise(chat_id, t, write=False)
        if not FILE_ID.fullmatch(file):
            raise HTTPException(404, "Not found")
        found = None
        if is_temp(chat_id):
            found = shared_state().temp.get(f"{chat_id}#files", {}).get(file)
            data, mime = (found or (None, None))[1], (found or (None, None))[0]
        else:
            try:
                entry = (await read_scene(chat_id)).get("files", {}).get(file)
            except ChatNotSaved:
                entry = None
            if not isinstance(entry, dict) or not entry.get("file"):
                raise HTTPException(404, "Not found")
            mime = entry.get("mime") or "application/octet-stream"
            data = await load_image(entry["file"])
        if not data or mime not in IMAGE_TYPES:
            raise HTTPException(404, "Not found")
        return Response(
            data,
            media_type=mime,
            headers={
                "Cache-Control": "private, max-age=86400",
                "X-Content-Type-Options": "nosniff",
                # An SVG opened on its own can't run scripts at Open WebUI's address.
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox",
                "Content-Disposition": "inline",
            },
        )

    @router.post("/api/files/{chat_id}")
    async def put_file(request: Request, chat_id: str, t: str = ""):
        holder = await authorise(chat_id, t, write=True)
        v = await valves()
        if not v.ALLOW_IMAGES:
            raise HTTPException(403, "Images are turned off on this server.")
        limit = int(v.MAX_IMAGE_MB * 1024 * 1024)
        raw = await read_body(request, int(limit * 1.4) + 4096)
        try:
            body = json.loads(raw)
            file_id, claimed = str(body.get("id", "")), str(body.get("mimeType", "")).lower()
            mime, data = decode_data_url(body.get("dataURL"))
        except (ValueError, TypeError, AttributeError) as error:
            raise HTTPException(400, f"Not an image: {error}") from None
        if not FILE_ID.fullmatch(file_id):
            raise HTTPException(400, "Bad image id.")
        if len(data) > limit:
            raise HTTPException(413, f"Images can be at most {v.MAX_IMAGE_MB:g} MB.")
        if mime not in IMAGE_TYPES or (claimed and claimed != mime) or not sniff_image(mime, data):
            raise HTTPException(415, "Only PNG, JPEG, GIF, WebP, BMP, AVIF and SVG images can be kept.")
        if is_temp(chat_id):
            files = shared_state().temp.setdefault(f"{chat_id}#files", {})
            if file_id not in files and len(files) >= v.MAX_IMAGES:
                raise HTTPException(413, f"A drawing can hold at most {v.MAX_IMAGES} images.")
            files[file_id] = (mime, data)
            return JSONResponse({"ok": True}, headers=NO_STORE)
        try:
            scene = await read_scene(chat_id)
        except ChatNotSaved:
            raise HTTPException(404, "Not found") from None
        if file_id in scene["files"]:
            return JSONResponse({"ok": True}, headers=NO_STORE)
        if len(scene["files"]) >= v.MAX_IMAGES:
            raise HTTPException(413, f"A drawing can hold at most {v.MAX_IMAGES} images.")
        owui_id = await store_image(holder["user"], chat_id, file_id, mime, data)

        def add(s: dict):
            if file_id in s["files"]:
                return None
            return {"files": {**s["files"], file_id: {"file": owui_id, "mime": mime, "size": len(data)}}}

        try:
            await update_scene(chat_id, add, writer="editor", limits=limits_of(v))
        except Exception:
            await delete_images([owui_id])
            raise HTTPException(503, "The image couldn't be saved; try again.") from None
        return JSONResponse({"ok": True}, headers=NO_STORE)

    @router.get("/assets/{path:path}")
    async def assets(path: str):
        await active()
        folder = assets_dir(await valves())
        if folder is None:
            raise HTTPException(404, "Not found")
        target = os.path.realpath(os.path.join(folder, path))
        if not target.startswith(folder + os.sep) or not os.path.isfile(target):
            raise HTTPException(404, "Not found")
        hashed = re.search(r"-[A-Z0-9]{8}\.js$", path) or path.startswith("fonts/")
        return FileResponse(
            target,
            headers={
                "Cache-Control": "public, max-age=31536000, immutable" if hashed else "no-cache",
                "X-Content-Type-Options": "nosniff",
                "Access-Control-Allow-Origin": "*",
            },
        )

    return router


# ------------------------------------------------------------------------------------------------
# The companion tool. While the function is on, it keeps a tool with this same file installed
# (id excalidraw_whiteboard), readable by every signed-in user; when the function is turned
# off or deleted, the tool goes too. Access grants an admin sets on the tool are left alone.
# ------------------------------------------------------------------------------------------------

FUNCTION_EVENTS = {"function.enabled", "function.disabled", "function.updated", "function.valves_updated", "function.deleted"}


async def sync_tool(function_id: str) -> None:
    """Make the tool match the function. Never raises."""
    try:
        from open_webui.models.functions import Functions

        function = await Functions.get_function_by_id(function_id)
        wanted = bool(function and function.is_active)
        if wanted:
            v = await stored_valves(Filter.Valves, function_id, ttl=0)
            wanted = v.INSTALL_TOOL
        if wanted:
            await install_tool(function)
        else:
            await remove_tool(function_id)
    except Exception:
        log.exception("whiteboard: could not sync the companion tool")


async def install_tool(function) -> None:
    from open_webui.models.tools import ToolForm, ToolMeta, Tools
    from open_webui.utils.plugin import load_tool_module_by_id, replace_imports
    from open_webui.utils.tools import get_tool_specs

    content = replace_imports(function.content)
    tool = await Tools.get_tool_by_id(TOOL_ID)
    if tool is not None:
        if (tool.meta.manifest or {}).get("parent_function_id") != function.id:
            log.warning("whiteboard: a tool named %r exists and isn't this plugin's; left alone", TOOL_ID)
            return
        if tool.content == content:
            return
    instance, frontmatter, module = await load_tool_module_by_id(TOOL_ID, content=content)
    meta = ToolMeta(
        description=(frontmatter or {}).get("description"),
        manifest={**(frontmatter or {}), "parent_function_id": function.id},
        has_user_valves=False,
    )
    specs = get_tool_specs(instance)
    if tool is None:
        form = ToolForm(
            id=TOOL_ID,
            name="Excalidraw Whiteboard",
            content=content,
            meta=meta,
            access_grants=[{"principal_type": "user", "principal_id": "*", "permission": "read"}],
        )
        await Tools.insert_new_tool(function.user_id, form, specs, module=module)
        log.info("whiteboard: installed the tool %r", TOOL_ID)
    else:
        await Tools.update_tool_by_id(
            TOOL_ID, {"content": content, "meta": meta.model_dump(), "specs": specs}, user_id=function.user_id, module=module
        )
        log.info("whiteboard: updated the tool %r", TOOL_ID)


async def remove_tool(function_id: str) -> None:
    from open_webui.models.tools import Tools

    tool = await Tools.get_tool_by_id(TOOL_ID)
    if tool is not None and (tool.meta.manifest or {}).get("parent_function_id") == function_id:
        await Tools.delete_tool_by_id(TOOL_ID)
        log.info("whiteboard: removed the tool %r", TOOL_ID)


class EventSink:
    """Open WebUI stops loading a function once it's off, so the function never sees that itself.
    An event sink still runs: it keeps the tool in step, and deletes a chat's images with it."""

    def __init__(self, function_id: str):
        self.function_id = function_id

    async def handle_event(self, first, event=None, **kwargs) -> None:
        event = event if event is not None else kwargs.get("event")
        get = event.get if isinstance(event, dict) else (lambda key: getattr(event, key, None))
        name = get("event")
        try:
            if name in FUNCTION_EVENTS and (get("subject") or {}).get("id") == self.function_id:
                if (get("data") or {}).get("scope") != "user":
                    await sync_tool(self.function_id)
            elif name == "chat.deleted":
                chat_id = (get("subject") or {}).get("id")
                if chat_id:
                    shared_state().temp.pop(chat_id, None)
                    owner = (get("actor") or {}).get("id")
                    await delete_images(await images_of_chat(chat_id, owner))
            elif name == "chat.deleted_all":
                owner = (get("actor") or {}).get("id")
                if owner:
                    await delete_images(await images_of_chat("*", owner))
        except Exception:
            log.warning("whiteboard: event %s not handled", name, exc_info=True)


def start(app=None) -> None:
    """Run when this file loads as the function: mount the routes, register the event sink and
    sync the tool. Loaded as the tool, it only checks that its function still exists."""
    role, own_id = module_role()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    state = shared_state()
    if role == "function":
        state.function_id = own_id
        app = app or owui_app()
        if app is not None:
            mount_routes(app, make_router(own_id, Filter.Valves), owner=f"excalidraw-whiteboard:{own_id}")
            state.mounted = True
        try:
            from open_webui.events import EVENT_SINKS

            if state.sink is not None and state.sink in EVENT_SINKS:
                EVENT_SINKS.remove(state.sink)
            state.sink = EventSink(own_id)
            EVENT_SINKS.append(state.sink)
        except Exception:
            log.debug("whiteboard: no event sinks in this Open WebUI")
        if loop is not None:
            loop.create_task(sync_tool(own_id))
    elif role == "tool" and loop is not None:
        loop.create_task(check_parent())


async def check_parent() -> None:
    """Remove the tool if its function was turned off while Open WebUI was down."""
    try:
        parent = await parent_function_id()
        if parent and not await function_is_active(parent):
            await remove_tool(parent)
    except Exception:
        log.debug("whiteboard: could not check the parent function", exc_info=True)


async def parent_function_id() -> Optional[str]:
    state = shared_state()
    if state.function_id:
        return state.function_id
    from open_webui.models.tools import Tools

    tool = await Tools.get_tool_by_id(TOOL_ID)
    parent = ((tool.meta.manifest or {}) if tool else {}).get("parent_function_id")
    if parent:
        state.function_id = parent
    return parent


# ------------------------------------------------------------------------------------------------
# The filter: adds the editor to the reply in which a whiteboard tool ran.
# ------------------------------------------------------------------------------------------------


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in value)
    return ""


def _reply(body: dict) -> Optional[dict]:
    messages = body.get("messages") or []
    target = body.get("id")
    for m in reversed(messages):
        if target and m.get("id") == target:
            return m
    for m in reversed(messages):
        if m.get("role") == "assistant":
            return m
    return None


def _shown(message: dict) -> str:
    return _text(message.get("content")) + "".join(
        _text(item.get("content")) for item in message.get("output") or [] if isinstance(item, dict) and item.get("type") == "message"
    )


def _first_json_object(text: str) -> Any:
    start = text.find("{")
    if start == -1:
        return None
    try:
        return json.JSONDecoder().raw_decode(text, start)[0]
    except ValueError:
        return None


def asks_for_editor(message: dict) -> bool:
    """Whether a whiteboard tool ran in this reply (its result carries MARKER)."""
    for item in message.get("output") or []:
        if isinstance(item, dict) and item.get("type") == "function_call_output":
            result = _first_json_object(_text(item.get("output")))
            if isinstance(result, dict) and result.get(MARKER) is True:
                return True
    return False


class Filter:
    class Valves(BaseModel):
        INSTALL_TOOL: bool = Field(default=True, description="Install the companion tool 'excalidraw_whiteboard' while this function is on.")
        SESSION_TOKEN_HOURS: float = Field(default=12, ge=0.1, le=168, description="How long an open editor's access lasts before it renews it from the person's Open WebUI session.")
        POLL_SECONDS: float = Field(default=1.5, ge=0.5, le=30, description="How often an open editor checks for the assistant's changes (every 10 s or more while the tab is hidden).")
        MAX_ELEMENTS: int = Field(default=5000, ge=10, le=100000, description="Most elements a drawing may hold.")
        MAX_DRAWING_KB: int = Field(default=2048, ge=64, le=65536, description="Largest drawing, in KB, kept in the chat (images are stored separately).")
        UNDO_STEPS: int = Field(default=10, ge=0, le=50, description="How many of the assistant's changes undo_whiteboard can take back. 0 turns undo off.")
        ALLOW_IMAGES: bool = Field(default=True, description="Let people paste or drop images; they go to Open WebUI's file storage.")
        MAX_IMAGE_MB: float = Field(default=4, ge=0.1, le=50, description="Largest image, in MB.")
        MAX_IMAGES: int = Field(default=50, ge=1, le=1000, description="Most images in one drawing.")
        ALLOW_EMBEDS: bool = Field(default=False, description="Allow web embeds (YouTube and the like) in drawings. Off: they are removed.")
        ASSETS_URL: str = Field(default="", description="Web address where you host the editor's files. Empty: a folder on the server (ASSETS_DIR), else esm.sh.")
        ASSETS_DIR: str = Field(default="", description="Folder on the server with the editor's files (see the README). Empty: <DATA_DIR>/excalidraw-whiteboard.")

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body: dict, __request__=None) -> dict:
        state = shared_state()
        if __request__ is not None and not getattr(state, "mounted", False):
            start(__request__.app)
        elif time.monotonic() - state.synced > 300 and state.function_id:
            state.synced = time.monotonic()
            asyncio.get_running_loop().create_task(sync_tool(state.function_id))
        return body

    def outlet(self, body: dict, __request__=None, __metadata__: Optional[dict] = None) -> dict:
        try:
            message = _reply(body)
            if message is None or not asks_for_editor(message):
                return body
            chat_id = body.get("chat_id") or (__metadata__ or {}).get("chat_id")
            if not chat_id or not CHAT_ID.fullmatch(str(chat_id)):
                return body
            frame = editor_artifact(chat_id)
            # The panel keeps the blocks of every reply, so the editor is added once per chat.
            if any(frame in _shown(m) for m in body.get("messages") or [] if m.get("role") == "assistant"):
                return body
            text = f"\n\n```html\n{frame}\n```"
            message["content"] = (message.get("content") or "") + text
            output = message.get("output")
            if isinstance(output, list) and output:
                output.append(
                    {
                        "type": "message",
                        "id": f"msg_{MARKER}_{len(output)}",
                        "status": "completed",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": text.lstrip()}],
                    }
                )
        except Exception:
            log.warning("whiteboard: could not add the editor to the reply", exc_info=True)
        return body


# ------------------------------------------------------------------------------------------------
# The tool the model uses (installed as "excalidraw_whiteboard").
# ------------------------------------------------------------------------------------------------

ELEMENT_DOC = """\
Elements use Excalidraw's skeleton format. Give every element a numeric "x" and "y" (y grows
downward) and every shape an "id" so arrows and later changes can refer to it:
  {"type":"rectangle","id":"api","x":0,"y":0,"width":180,"height":80,"label":{"text":"API"}}
  {"type":"ellipse"|"diamond", ... same fields}
  {"type":"text","id":"t1","x":0,"y":-60,"text":"Title","fontSize":28}
  {"type":"arrow","id":"a1","x":180,"y":40,"points":[[0,0],[140,0]],"start":{"id":"api"},"end":{"id":"db"},"label":{"text":"reads"}}
  {"type":"line","x":0,"y":0,"points":[[0,0],[200,0]]}
  {"type":"frame","id":"f1","x":-20,"y":-20,"width":600,"height":300,"name":"Backend"}
Optional: strokeColor, backgroundColor ("#a5d8ff"), fillStyle ("solid"|"hachure"|"cross-hatch"),
strokeStyle ("solid"|"dashed"|"dotted"), strokeWidth (1-4), roughness (0 clean, 1 sketchy),
roundness ({"type":3} for rounded corners), link ("https://...").
Layout: about 220 px between columns and 140 px between rows. Keep labels short."""


async def _tool_limits() -> tuple:
    """The parent function's valves. If they can't be found (the tool was installed by hand, or
    the database is busy), the defaults apply rather than failing the model's call."""
    try:
        v = await stored_valves(Filter.Valves, await parent_function_id())
    except Exception:
        log.warning("whiteboard: using default limits; the function's valves couldn't be read", exc_info=True)
        v = Filter.Valves()
    return v, limits_of(v)


def _chat_of(__metadata__: Optional[dict]) -> str:
    chat_id = (__metadata__ or {}).get("chat_id")
    if not chat_id or not CHAT_ID.fullmatch(str(chat_id)):
        raise ChatNotSaved()
    return str(chat_id)


def _problem(error: Exception) -> dict:
    if isinstance(error, (ChatNotSaved, TooLarge, Busy, ValueError)):
        return {"ok": False, "error": str(error)}
    log.exception("whiteboard: tool call failed")
    return {"ok": False, "error": "The whiteboard couldn't be changed because of a server problem. Try again."}


class Tools:
    def __init__(self):
        self.citation = False

    async def show_whiteboard(self, elements: Optional[list[dict[str, Any]]] = None, __metadata__: Optional[dict] = None) -> dict:
        """
        Open this chat's whiteboard for the user, as a live Excalidraw editor they can draw in.
        Creates it on first use. Call it whenever the user asks for a diagram, sketch, flowchart,
        mind map, wireframe or whiteboard, passing the first elements in the same call. The editor
        opens in the side panel by itself: never paste a link or HTML for it. Later changes go
        through update_whiteboard and appear in the open editor within a couple of seconds.

        :param elements: Optional elements to add. See the element format below.
        """
        try:
            chat_id = _chat_of(__metadata__)
            v, limits = await _tool_limits()
            given = as_list(elements)
            dropped = 0

            def change(scene: dict):
                nonlocal dropped
                incoming, dropped = sanitize(given, allow_images=False, allow_embeds=v.ALLOW_EMBEDS, existing={e.get("id") for e in scene["elements"]})
                if incoming:
                    return {"elements": merge(scene["elements"], incoming)}
                return {} if scene["version"] == 0 else None

            scene = await update_scene(chat_id, change, writer="tool", limits=limits, history_action="show" if given else "")
            result = {
                "ok": True,
                "version": scene["version"],
                "element_count": len(simplify(scene["elements"])),
                "note": "The whiteboard opens in the side panel when your reply ends. Don't paste a link for it. Use update_whiteboard to change it and read_whiteboard to see the user's edits.",
                MARKER: True,
            }
            if dropped:
                result["skipped"] = f"{dropped} element(s) were not valid and were left out."
            return result
        except Exception as error:
            return _problem(error)

    async def read_whiteboard(self, __metadata__: Optional[dict] = None) -> dict:
        """
        Read the whiteboard as the user sees it now, including their own edits. Bound text is shown
        as each shape's `label`, arrows list the `start` and `end` shape ids, and Mermaid diagrams
        that couldn't be drawn are listed with their error. Call it before changing a drawing the
        user has worked on.
        """
        try:
            return {"ok": True, **for_model(await read_scene(_chat_of(__metadata__)))}
        except Exception as error:
            return _problem(error)

    async def update_whiteboard(self, elements: list[dict[str, Any]], __metadata__: Optional[dict] = None) -> dict:
        """
        Add elements to the whiteboard, or change existing ones by id (name only the fields that
        change). Elements you don't mention are left as they are, so the user's work is kept.
        Prefer this to replace_whiteboard.

        :param elements: Elements to add or change. See the element format below.
        """
        try:
            chat_id = _chat_of(__metadata__)
            v, limits = await _tool_limits()
            given = as_list(elements)
            dropped, changed = 0, 0

            def change(scene: dict):
                nonlocal dropped, changed
                incoming, dropped = sanitize(given, allow_images=False, allow_embeds=v.ALLOW_EMBEDS, existing={e.get("id") for e in scene["elements"]})
                changed = len(incoming)
                return {"elements": merge(scene["elements"], incoming)} if incoming else None

            scene = await update_scene(chat_id, change, writer="tool", limits=limits, history_action="update")
            if not changed:
                return {"ok": False, "error": "No valid elements were given. New elements need a type; changes need the id of an element on the whiteboard (see read_whiteboard).", MARKER: True}
            result = {"ok": True, "version": scene["version"], "changed": changed, MARKER: True}
            if dropped:
                result["skipped"] = f"{dropped} element(s) were not valid and were left out."
            return result
        except Exception as error:
            return _problem(error)

    async def replace_whiteboard(self, elements: list[dict[str, Any]], __metadata__: Optional[dict] = None) -> dict:
        """
        Replace everything on the whiteboard. This discards the user's edits (undo_whiteboard can
        bring them back), so use it only to start over or when the user asks.

        :param elements: The complete new set of elements. See the element format below.
        """
        try:
            chat_id = _chat_of(__metadata__)
            v, limits = await _tool_limits()
            incoming, dropped = sanitize(with_ids(as_list(elements)), allow_images=False, allow_embeds=v.ALLOW_EMBEDS)
            scene = await update_scene(chat_id, lambda s: {"elements": incoming}, writer="tool", limits=limits, history_action="replace")
            result = {"ok": True, "version": scene["version"], "element_count": len(incoming), MARKER: True}
            if dropped:
                result["skipped"] = f"{dropped} element(s) were not valid and were left out."
            return result
        except Exception as error:
            return _problem(error)

    async def delete_from_whiteboard(self, ids: list[str], __metadata__: Optional[dict] = None) -> dict:
        """
        Remove elements from the whiteboard by id (get the ids from read_whiteboard). Text inside a
        removed shape goes with it, and arrows that pointed at it are unhooked.

        :param ids: Ids of the elements to remove.
        """
        try:
            chat_id = _chat_of(__metadata__)
            v, limits = await _tool_limits()
            if isinstance(ids, str):
                ids = [ids]
            removed = 0

            def change(scene: dict):
                nonlocal removed
                elements, removed = remove(scene["elements"], ids)
                return {"elements": elements} if removed else None

            scene = await update_scene(chat_id, change, writer="tool", limits=limits, history_action="delete")
            if not removed:
                return {"ok": False, "error": "None of those ids are on the whiteboard. Call read_whiteboard for the current ids."}
            return {"ok": True, "version": scene["version"], "removed": removed, MARKER: True}
        except Exception as error:
            return _problem(error)

    async def add_mermaid_diagram(
        self, mermaid: str, x: Optional[float] = None, y: Optional[float] = None, __metadata__: Optional[dict] = None
    ) -> dict:
        """
        Draw a Mermaid diagram on the whiteboard as editable shapes. Often the easiest way to make
        a flowchart (graph TD / flowchart LR) or a sequence diagram; other Mermaid types appear as a
        picture. The open editor converts it within a couple of seconds; if it can't, read_whiteboard
        shows the error so you can fix the Mermaid code and try again.

        :param mermaid: The Mermaid source, for example "flowchart LR\n  A[Login] --> B{Valid?}\n  B -->|yes| C[Home]".
        :param x: Optional left position. Default: below what is already drawn.
        :param y: Optional top position.
        """
        try:
            chat_id = _chat_of(__metadata__)
            v, limits = await _tool_limits()
            code = str(mermaid or "").strip()
            if code.startswith("```"):
                code = re.sub(r"^```(?:mermaid)?\s*|\s*```$", "", code).strip()
            if not code:
                return {"ok": False, "error": "The Mermaid source is empty."}
            if len(code) > MAX_MERMAID_CHARS:
                return {"ok": False, "error": f"The Mermaid source is longer than {MAX_MERMAID_CHARS} characters."}
            item = {"id": new_id(), "code": code}
            if isinstance(x, (int, float)) and not isinstance(x, bool):
                item["x"] = x
            if isinstance(y, (int, float)) and not isinstance(y, bool):
                item["y"] = y

            def change(scene: dict):
                waiting = [p for p in scene["pending"] if not p.get("error")]
                if len(waiting) >= MAX_PENDING:
                    raise ValueError("Several Mermaid diagrams are still waiting for the editor; open the whiteboard first.")
                return {"pending": [p for p in scene["pending"] if not p.get("error")] + [item]}

            scene = await update_scene(chat_id, change, writer="tool", limits=limits, history_action="mermaid")
            return {
                "ok": True,
                "version": scene["version"],
                "mermaid_id": item["id"],
                "note": "The diagram is drawn as soon as the whiteboard is open. Call read_whiteboard afterwards to check it.",
                MARKER: True,
            }
        except Exception as error:
            return _problem(error)

    async def undo_whiteboard(self, __metadata__: Optional[dict] = None) -> dict:
        """
        Take back the assistant's last change to the whiteboard (for example after replace_whiteboard
        removed the user's work). Each call goes one step further back.
        """
        try:
            chat_id = _chat_of(__metadata__)
            v, limits = await _tool_limits()
            scene = await undo_scene(chat_id, limits=limits)
            if scene is None:
                return {"ok": False, "error": "There is nothing to undo."}
            return {"ok": True, "version": scene["version"], "element_count": len(simplify(scene["elements"])), MARKER: True}
        except Exception as error:
            return _problem(error)


for _method in (Tools.show_whiteboard, Tools.update_whiteboard, Tools.replace_whiteboard):
    _head, _sep, _params = (_method.__doc__ or "").partition(":param")
    _method.__doc__ = _head.rstrip() + "\n\n" + ELEMENT_DOC + "\n\n        " + _sep + _params

start()
