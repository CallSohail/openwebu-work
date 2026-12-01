"""Unit tests for the Excalidraw Whiteboard function.

    python -m pytest -q tests/test_excalidraw_whiteboard.py

Needs pydantic, sqlalchemy, aiosqlite and pytest. The storage tests run the real SQL against a
real SQLite database through stand-ins for the two Open WebUI modules it imports.
"""

import asyncio
import base64
import importlib.util
import json
import os
import pathlib
import sys
import time
import types

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SOURCE = HERE.parent / "excalidraw_whiteboard.py"


def load(name="excalidraw_whiteboard_under_test"):
    spec = importlib.util.spec_from_file_location(name, SOURCE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


wb = load()


@pytest.fixture(autouse=True)
def fresh_locks():
    """Each test step runs its own event loop; a lock belongs to one loop."""
    wb.shared_state().locks.clear()
    yield
    wb.shared_state().locks.clear()


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def full(id, **extra):
    """An element as Excalidraw stores it (has a seed and a version)."""
    return {"id": id, "type": "rectangle", "x": 0, "y": 0, "width": 100, "height": 50, "seed": 1, "version": 3, "versionNonce": 7, **extra}


# ----------------------------------------------------------------------------- file shape


def test_frontmatter_and_credits():
    head = SOURCE.read_text(encoding="utf-8")[:3000]
    assert "title: Excalidraw Whiteboard" in head and "author: CallSohail" in head and "license: MIT" in head
    assert "Copyright (c) 2026 Zaven" in head, "the original author's MIT notice must stay"
    assert "required_open_webui_version: 0.13.0" in head


def test_loading_outside_open_webui_has_no_side_effects():
    assert wb.module_role() == (None, None)
    assert hasattr(wb, "Filter") and hasattr(wb, "Tools")


def test_tool_docs_carry_the_element_format():
    for name in ("show_whiteboard", "update_whiteboard", "replace_whiteboard"):
        doc = getattr(wb.Tools, name).__doc__
        assert "skeleton format" in doc and doc.index("skeleton format") < doc.index(":param")


def test_no_raw_line_separators_in_the_page():
    text = SOURCE.read_text(encoding="utf-8")
    assert " " not in text and " " not in text


# ----------------------------------------------------------------------------- input


def test_as_list_accepts_what_models_send():
    assert wb.as_list(None) == [] and wb.as_list("") == []
    assert wb.as_list('[{"type":"text"}]') == [{"type": "text"}]
    assert wb.as_list({"type": "text"}) == [{"type": "text"}]
    assert wb.as_list({"elements": [{"type": "text"}]}) == [{"type": "text"}]
    assert wb.as_list(['{"type":"text"}']) == [{"type": "text"}]
    with pytest.raises(ValueError, match="not valid JSON"):
        wb.as_list("[{")
    with pytest.raises(ValueError):
        wb.as_list([1])
    with pytest.raises(ValueError):
        wb.as_list(42)


def test_sanitize_drops_unsafe_and_broken_elements():
    els = [
        {"id": "a", "type": "rectangle"},
        {"id": "b", "type": "script"},
        {"id": "c", "type": "rectangle", "isDeleted": True},
        {"id": "a", "type": "ellipse"},  # duplicate id
        {"id": "d e", "type": "text"},  # not a plain id
        {"type": "text", "text": "no id"},
        {"id": "f", "type": "embeddable", "link": "https://www.youtube.com/watch?v=x"},
        {"id": "g", "type": "image"},  # no file
        {"id": "h", "type": "image", "fileId": "abc"},
        {"id": "i", "type": "rectangle", "link": "javascript:alert(1)"},
        {"id": "j", "type": "rectangle", "link": "https://example.com/x"},
        "nonsense",
    ]
    out, dropped = wb.sanitize(els)
    ids = [e["id"] for e in out]
    assert ids[:1] == ["a"] and "b" not in ids and "c" not in ids and "f" not in ids and "g" not in ids
    assert "h" in ids and len([i for i in ids if i == "a"]) == 1
    assert any(e.get("text") == "no id" and e["id"] for e in out)
    assert next(e for e in out if e["id"] == "i")["link"] is None
    assert next(e for e in out if e["id"] == "j")["link"] == "https://example.com/x"
    assert dropped == 7


def test_sanitize_embeds_and_images_follow_the_valves():
    embed = {"id": "f", "type": "embeddable", "link": "https://www.youtube.com/watch?v=x"}
    assert wb.sanitize([embed], allow_embeds=True)[0][0]["id"] == "f"
    assert wb.sanitize([{**embed, "link": "javascript:x"}], allow_embeds=True)[0] == []
    assert wb.sanitize([{"id": "h", "type": "image", "fileId": "abc"}], allow_images=False)[0] == []


def test_partial_changes_keep_to_existing_elements():
    out, dropped = wb.sanitize([{"id": "api", "backgroundColor": "#ffc9c9"}, {"id": "new", "x": 1}], existing={"api"})
    assert out == [{"id": "api", "backgroundColor": "#ffc9c9"}] and dropped == 1, "a change may leave out the type; a new element may not"
    assert wb.sanitize([{"id": "api", "x": 1}])[1] == 1, "without the drawing to check against, the type is required"
    assert wb.sanitize([{"id": "api", "type": "script"}], existing={"api"})[1] == 1, "a given type must still be allowed"


@pytest.mark.parametrize("link", ["javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "  ", "https://a b", "vbscript:x", 5])
def test_unsafe_links_are_removed(link):
    assert wb.safe_link(link) is None


# ----------------------------------------------------------------------------- merging


def test_merge_keeps_unnamed_fields_and_redraws_changed_elements():
    stored = [full("a", boundElements=[{"id": "arrow", "type": "arrow"}]), full("b")]
    out = wb.merge(stored, [{"id": "a", "backgroundColor": "#ffc9c9"}, {"type": "text", "text": "new"}])
    a = out[0]
    assert a["backgroundColor"] == "#ffc9c9" and a["boundElements"] == [{"id": "arrow", "type": "arrow"}]
    assert a["version"] == 4 and a["versionNonce"] != 7, "Excalidraw redraws an element only when its version changes"
    assert out[1] is stored[1], "untouched elements stay as they are"
    assert out[2]["text"] == "new" and out[2]["id"]


def test_merge_relabel_drops_the_old_bound_text():
    stored = [full("box", boundElements=[{"id": "t", "type": "text"}, {"id": "arr", "type": "arrow"}]), {"id": "t", "type": "text", "containerId": "box", "text": "old"}]
    out = wb.merge(stored, [{"id": "box", "label": {"text": "new"}}])
    assert [e["id"] for e in out] == ["box"]
    assert out[0]["label"] == {"text": "new"} and out[0]["boundElements"] == [{"id": "arr", "type": "arrow"}]


def test_merge_combines_repeated_ids_and_skips_noops():
    stored = [full("a")]
    out = wb.merge(stored, [{"id": "n", "type": "text", "text": "1"}, {"id": "n", "x": 5}])
    assert out[1] == {"id": "n", "type": "text", "text": "1", "x": 5}
    same = wb.merge(stored, [{"id": "a", "x": 0}])
    assert same[0] is stored[0], "a change that changes nothing doesn't bump the version"


def test_remove_unhooks_everything_that_pointed_at_it():
    stored = [
        full("box", boundElements=[{"id": "t", "type": "text"}, {"id": "arr", "type": "arrow"}]),
        {"id": "t", "type": "text", "containerId": "box"},
        full("other", boundElements=[{"id": "arr", "type": "arrow"}]),
        {"id": "arr", "type": "arrow", "seed": 1, "version": 1, "startBinding": {"elementId": "box"}, "endBinding": {"elementId": "other"}},
        {"id": "sk", "type": "arrow", "start": {"id": "box"}, "end": {"id": "other"}},
        full("inside", frameId="box"),
    ]
    out, removed = wb.remove(stored, ["box", "missing"])
    ids = [e["id"] for e in out]
    assert removed == 1 and "box" not in ids and "t" not in ids
    arrow = next(e for e in out if e["id"] == "arr")
    assert arrow["startBinding"] is None and arrow["endBinding"] == {"elementId": "other"} and arrow["version"] == 2
    assert "start" not in next(e for e in out if e["id"] == "sk")
    assert next(e for e in out if e["id"] == "inside")["frameId"] is None
    assert wb.remove(stored, ["nope"])[1] == 0


def test_written_tracks_changes_and_forgets_old_removals():
    old = [{"id": "a", "x": 1}, {"id": "b"}]
    new = [{"id": "a", "x": 2}, {"id": "c"}]
    w = wb.written_after({"zombie": 1}, old, new, 500)
    assert w == {"a": 500, "b": 500, "c": 500}, "ids gone for over 200 versions are forgotten"


def test_bookkeeping_alone_is_not_a_change():
    old = [full("a", index="a0")]
    resaved = [{**full("a"), "index": "a1", "version": 9, "versionNonce": 3, "updated": 5}]
    assert wb.written_after({}, old, resaved, 7) == {}, "an editor re-saving unchanged elements must not win every merge"
    assert wb.written_after({}, old, [{**old[0], "x": 5}], 7) == {"a": 7}


def test_rebase_keeps_both_sides_work():
    stored = [{"id": "mine", "v": 1}, {"id": "model", "v": 2}, {"id": "added", "v": 1}]
    written = {"model": 5, "added": 6, "removed": 6, "mine": 2}
    editor = [{"id": "mine", "v": 9}, {"id": "model", "v": 0}, {"id": "removed"}, {"id": "new"}]
    out = wb.rebase(editor, stored, written, base=4)
    assert out == [{"id": "mine", "v": 9}, {"id": "model", "v": 2}, {"id": "new"}, {"id": "added", "v": 1}]


def test_limits():
    wb.check_limits([{"id": "a"}] * 10, 10, 64)
    with pytest.raises(wb.TooLarge, match="limit is 10"):
        wb.check_limits([{"id": "a"}] * 11, 10, 64)
    with pytest.raises(wb.TooLarge, match="KB"):
        wb.check_limits([{"id": "a", "text": "x" * 70000}], 10, 64)


# ----------------------------------------------------------------------------- the model's view


def test_simplify_folds_labels_and_bindings():
    els = [
        full("box", x=10.04),
        {"id": "t", "type": "text", "containerId": "box", "text": "API"},
        {"id": "arr", "type": "arrow", "startBinding": {"elementId": "box"}, "endBinding": None, "end": {"id": "db"}},
        {"id": "gone", "type": "text", "isDeleted": True},
        {"id": "img", "type": "image", "fileId": "f"},
        {"id": "draw", "type": "freedraw", "points": [[i, i] for i in range(100)]},
    ]
    out = {e["id"]: e for e in wb.simplify(els)}
    assert set(out) == {"box", "arr", "img", "draw"}
    assert out["box"]["label"] == "API" and out["box"]["x"] == 10.0
    assert out["arr"]["start"] == {"id": "box"} and out["arr"]["end"] == {"id": "db"}
    assert out["img"]["image"] is True and len(out["draw"]["points"]) <= 21


def test_for_model_is_bounded_and_reports_mermaid():
    scene = {**wb.empty_scene(), "version": 4, "elements": [{"id": str(i), "type": "rectangle", "x": i, "y": 0} for i in range(350)],
             "pending": [{"id": "m1", "code": "x"}, {"id": "m2", "code": "y", "error": "Parse error on line 1"}]}
    view = wb.for_model(scene)
    assert view["element_count"] == 350 and len(view["elements"]) == 300 and "first 300" in view["truncated"]
    assert view["bounds"] == {"min_x": 0, "min_y": 0, "max_x": 349, "max_y": 0}
    assert view["mermaid"] == [{"id": "m1", "status": "waiting for the open editor"}, {"id": "m2", "error": "Parse error on line 1"}]


def test_resolve_pending():
    pending = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    out = wb.resolve_pending(pending, ["a"], [{"id": "b", "error": "x" * 500}, {"nope": 1}])
    assert [p["id"] for p in out] == ["b", "c"] and len(out[0]["error"]) == 300


def test_valid_scene_repairs_what_it_can():
    assert wb.valid_scene(None) is None and wb.valid_scene({"elements": "x"}) is None and wb.valid_scene("{") is None
    s = wb.valid_scene('{"elements":[{"id":"a"},3],"version":true,"files":[]}')
    assert s["elements"] == [{"id": "a"}] and s["version"] == 0 and s["files"] == {} and s["pending"] == [] and s["written"] == {}


# ----------------------------------------------------------------------------- images


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20


@pytest.mark.parametrize(
    "mime,data,ok",
    [
        ("image/png", PNG, True),
        ("image/png", b"<script>", False),
        ("image/jpeg", b"\xff\xd8\xff\xe0", True),
        ("image/gif", b"GIF89a....", True),
        ("image/webp", b"RIFF\0\0\0\0WEBPVP8 ", True),
        ("image/webp", b"RIFF\0\0\0\0WAVE", False),
        ("image/svg+xml", b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"/>', True),
        ("image/svg+xml", b"<html><script>", False),
        ("text/html", b"<svg>", False),
        ("image/png", b"", False),
    ],
)
def test_sniff_image(mime, data, ok):
    assert wb.sniff_image(mime, data) is ok


def test_decode_data_url():
    url = "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert wb.decode_data_url(url) == ("image/png", PNG)
    for bad in (None, "data:image/png,raw", "http://x/a.png", "data:image/png;base64,***"):
        with pytest.raises(ValueError):
            wb.decode_data_url(bad)


# ----------------------------------------------------------------------------- tokens


def test_tokens():
    key = b"k" * 32
    t = wb.mint_token(key, "chat-1", "user-1", "w", 1)
    assert wb.read_token(key, t, "chat-1") == {"user": "user-1", "mode": "w"}
    assert wb.read_token(key, t, "chat-2") is None, "bound to the chat"
    assert wb.read_token(b"x" * 32, t, "chat-1") is None, "bound to the server's secret"
    assert wb.read_token(key, t.replace(".w.", ".r."), "chat-1") is None, "the mode can't be changed"
    assert wb.read_token(key, t.replace("user-1", "user-2"), "chat-1") is None, "nor the person"
    expired = wb.mint_token(key, "chat-1", "user-1", "r", 1)
    parts = expired.split(".")
    parts[3] = str(int(time.time()) - 10)
    assert wb.read_token(key, ".".join(parts), "chat-1") is None
    for junk in (None, "", "w1", "w1.x.u.1.m", "a.b.c.d.e.f"):
        assert wb.read_token(key, junk, "chat-1") is None


# ----------------------------------------------------------------------------- history and temp chats


def test_history_is_capped_by_count_and_size():
    scene = {**wb.empty_scene(), "version": 1, "elements": [{"id": "a"}]}
    h = []
    for i in range(15):
        h = wb.push_history(h, {**scene, "version": i}, "update", 10, 64)
    assert len(h) == 10 and h[0]["version"] == 5 and h[-1]["version"] == 14
    big = {**scene, "elements": [{"id": "a", "text": "x" * 40000}]}
    two = wb.push_history(wb.push_history(h, big, "replace", 10, 64), big, "replace", 10, 64)
    assert len(two) == 1 and two[0]["action"] == "replace", "oldest steps go first to stay under the size cap"
    assert wb.push_history(h, {**scene, "elements": [{"id": "a", "text": "x" * 70000}]}, "replace", 10, 64) == []
    assert wb.push_history(h, scene, "update", 0, 64) == []


def test_temp_chats_are_safe_under_concurrency_and_undo_works():
    limits = {"max_elements": 5000, "max_kb": 2048, "history": 10}

    async def scenario():
        chat = "local:test-concurrency"
        await asyncio.gather(*[
            wb.update_scene(chat, lambda s, i=i: {"elements": wb.merge(s["elements"], [{"id": f"e{i}", "type": "text", "text": str(i)}])}, writer="t", limits=limits)
            for i in range(40)
        ])
        scene = await wb.read_scene(chat)
        assert scene["version"] == 40 and len(scene["elements"]) == 40, "no write lost another"
        await wb.update_scene(chat, lambda s: {"elements": []}, writer="tool", limits=limits, history_action="replace")
        assert (await wb.read_scene(chat))["elements"] == []
        back = await wb.undo_scene(chat, limits=limits)
        assert len(back["elements"]) == 40
        assert await wb.undo_scene(chat, limits=limits) is None
        with pytest.raises(wb.TooLarge):
            await wb.update_scene(chat, lambda s: {"elements": [{"id": "x"}] * 6000}, writer="t", limits=limits)

    run(scenario())


def test_tool_update_changes_one_field_of_a_drawn_element():
    async def scenario():
        chat = "local:partial-update"
        tools = wb.Tools()
        meta = {"chat_id": chat}
        first = await tools.show_whiteboard([{"type": "rectangle", "id": "api", "x": 0, "y": 0, "width": 10, "height": 10}], __metadata__=meta)
        assert first["ok"] and first[wb.MARKER] is True
        done = await tools.update_whiteboard([{"id": "api", "backgroundColor": "#ffc9c9"}, {"id": "ghost", "x": 3}], __metadata__=meta)
        assert done["ok"] and done["changed"] == 1 and "1 element" in done["skipped"]
        api = next(e for e in (await wb.read_scene(chat))["elements"] if e["id"] == "api")
        assert api["backgroundColor"] == "#ffc9c9" and api["type"] == "rectangle"
        nothing = await tools.update_whiteboard([{"id": "ghost", "x": 3}], __metadata__=meta)
        assert nothing["ok"] is False and "read_whiteboard" in nothing["error"]
        read = await tools.read_whiteboard(__metadata__=meta)
        assert read["ok"] and read["element_count"] == 1
        assert (await tools.read_whiteboard(__metadata__={}))["ok"] is False, "no chat yet: a clear message, not a crash"

    run(scenario())


def test_temp_chats_are_bounded():
    for i in range(320):
        wb._temp_put(f"local:bound-{i}", wb.empty_scene())
    assert len(wb.shared_state().temp) <= 300


# ----------------------------------------------------------------------------- real SQL (SQLite, and Postgres with WB_PG_URL)


DATABASES = ["sqlite"] + (["postgresql"] if os.environ.get("WB_PG_URL") else [])


@pytest.fixture(params=DATABASES)
def database(request, tmp_path, monkeypatch):
    """A real database: SQLite always; Postgres too when WB_PG_URL is set, for example
    WB_PG_URL=postgresql+asyncpg://user@127.0.0.1:5432/postgres."""
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("aiosqlite" if request.param == "sqlite" else "asyncpg")
    from contextlib import asynccontextmanager

    from sqlalchemy import JSON, Column, String
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.orm import declarative_base

    Base = declarative_base()

    class Chat(Base):
        __tablename__ = "chat"
        id = Column(String, primary_key=True)
        meta = Column(JSON, server_default="{}")

    url = f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}" if request.param == "sqlite" else os.environ["WB_PG_URL"]
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(url, poolclass=NullPool)  # each test step runs in its own event loop
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    @asynccontextmanager
    async def get_async_db_context(db=None):
        async with maker() as session:
            yield session

    owui = types.ModuleType("open_webui")
    internal = types.ModuleType("open_webui.internal")
    db_mod = types.ModuleType("open_webui.internal.db")
    db_mod.get_async_db_context = get_async_db_context
    models = types.ModuleType("open_webui.models")
    chats = types.ModuleType("open_webui.models.chats")
    chats.Chat = Chat
    for name, mod in {"open_webui": owui, "open_webui.internal": internal, "open_webui.internal.db": db_mod,
                      "open_webui.models": models, "open_webui.models.chats": chats}.items():
        monkeypatch.setitem(sys.modules, name, mod)

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        async with maker() as session:
            session.add(Chat(id="c1", meta={"tags": ["work"], "excalidraw": {"version": 7, "elements": [{"id": "old", "type": "text"}]}}))
            session.add(Chat(id="c2", meta=None))
            await session.commit()

    run(setup())
    yield maker, Chat
    run(engine.dispose())


def test_compare_and_swap(database):
    maker, Chat = database
    limits = {"max_elements": 5000, "max_kb": 2048, "history": 10}

    async def scenario():
        with pytest.raises(wb.ChatNotSaved):
            await wb.read_scene("missing")
        legacy = await wb.read_scene("c1")
        assert legacy["version"] == 7 and legacy["elements"][0]["id"] == "old", "the original plugin's drawing is read"
        assert await wb.read_version("c1") == 7

        scene = await wb.update_scene("c1", lambda s: {"elements": s["elements"] + [{"id": "n", "type": "text"}]}, writer="tool", limits=limits, history_action="update")
        assert scene["version"] == 8 and await wb.read_version("c1") == 8

        assert await wb.db_write("c1", wb.SCENE_KEY, {**scene, "version": 99}, expect=7) is False, "a stale writer is refused"
        assert await wb.read_version("c1") == 8

        async with maker() as session:
            meta = (await session.get(Chat, "c1")).meta
        assert meta["tags"] == ["work"], "Open WebUI's own meta is untouched"
        assert meta["excalidraw"]["version"] == 7, "the original plugin's key is never written"
        assert len(meta[wb.HISTORY_KEY]) == 1

        fresh = await wb.update_scene("c2", lambda s: {"elements": [{"id": "x", "type": "text"}]}, writer="tool", limits=limits)
        assert fresh["version"] == 1, "a chat whose meta is NULL works"

        results = await asyncio.gather(*[
            wb.update_scene("c2", lambda s, i=i: {"elements": s["elements"] + [{"id": f"p{i}", "type": "text"}]}, writer="t", limits=limits)
            for i in range(25)
        ])
        final = await wb.read_scene("c2")
        assert final["version"] == 26 and len(final["elements"]) == 26
        assert sorted(r["version"] for r in results) == list(range(2, 27))

    run(scenario())


def test_concurrent_writers_in_different_processes_dont_lose_work(database):
    """Two writers that both read version N: only one write lands, the other retries on top."""
    limits = {"max_elements": 5000, "max_kb": 2048, "history": 0}

    async def scenario():
        await wb.update_scene("c2", lambda s: {"elements": [{"id": "base", "type": "text"}]}, writer="t", limits=limits)
        state = wb.shared_state()
        real_lock = wb._lock
        wb._lock = lambda chat_id: asyncio.Lock()  # as if each writer were in its own process
        try:
            reads = 0
            original_read = wb.db_read

            async def slow_read(chat_id):
                nonlocal reads
                reads += 1
                out = await original_read(chat_id)
                await asyncio.sleep(0.05)  # both read before either writes
                return out

            wb.db_read = slow_read
            await asyncio.gather(
                wb.update_scene("c2", lambda s: {"elements": s["elements"] + [{"id": "from-a", "type": "text"}]}, writer="a", limits=limits),
                wb.update_scene("c2", lambda s: {"elements": s["elements"] + [{"id": "from-b", "type": "text"}]}, writer="b", limits=limits),
            )
        finally:
            wb._lock = real_lock
            wb.db_read = original_read
        ids = {e["id"] for e in (await wb.read_scene("c2"))["elements"]}
        assert ids == {"base", "from-a", "from-b"} and reads >= 3, "the loser re-read and re-applied its change"
        assert state is wb.shared_state()

    run(scenario())


# ----------------------------------------------------------------------------- the filter


def tool_output(result):
    return {"type": "function_call_output", "output": [{"type": "input_text", "text": json.dumps(result)}]}


def test_outlet_adds_the_editor_once_per_chat():
    f = wb.Filter()
    reply = {"id": "m2", "role": "assistant", "content": "Here you go.", "output": [tool_output({"ok": True, wb.MARKER: True})]}
    body = {"chat_id": "chat-1", "id": "m2", "messages": [{"role": "user", "content": "draw"}, reply]}
    out = f.outlet(body)
    frame = wb.editor_artifact("chat-1")
    assert out["messages"][-1]["content"].endswith(f"```html\n{frame}\n```")
    assert out["messages"][-1]["output"][-1]["content"][0]["text"].startswith("```html")
    again = {"chat_id": "chat-1", "id": "m3", "messages": [*out["messages"], {"id": "m3", "role": "assistant", "content": "More.", "output": [tool_output({wb.MARKER: True})]}]}
    assert f.outlet(again)["messages"][-1]["content"] == "More."


@pytest.mark.parametrize("body", [
    {"chat_id": "c", "messages": [{"role": "assistant", "content": "no tool"}]},
    {"chat_id": "c", "messages": [{"role": "assistant", "output": [tool_output({"ok": True})]}]},
    {"chat_id": "bad id!", "messages": [{"role": "assistant", "output": [tool_output({wb.MARKER: True})]}]},
    {"messages": []},
    {},
])
def test_outlet_leaves_other_replies_alone(body):
    before = json.dumps(body, sort_keys=True)
    assert json.dumps(wb.Filter().outlet(body), sort_keys=True) == before


def test_artifact_escapes_the_chat_id():
    assert 'src="/excalidraw-whiteboard/view/local%3Aabc"' in wb.editor_artifact("local:abc")


# ----------------------------------------------------------------------------- the page


def test_page_config_cannot_break_out_of_the_script():
    v = wb.Filter.Valves()
    assets = wb.asset_settings(v)
    html = wb.editor_page({"chat": "</script><script>alert(1)</script>"}, assets, "NONCE")
    assert "</script><script>alert(1)" not in html and "<\\/script>" in html
    assert html.count('nonce="NONCE"') == 3


def test_assets_order(tmp_path):
    v = wb.Filter.Valves(ASSETS_DIR=str(tmp_path / "none"))
    assert wb.asset_settings(v)["kind"] == "esm.sh"
    (tmp_path / "ed").mkdir()
    (tmp_path / "ed" / "excalidraw.js").write_text("export {}")
    local = wb.asset_settings(wb.Filter.Valves(ASSETS_DIR=str(tmp_path / "ed")))
    assert local["kind"] == "local" and local["imports"]["react"] == "/excalidraw-whiteboard/assets/react.js"
    url = wb.asset_settings(wb.Filter.Valves(ASSETS_URL="https://cdn.example.org/wb/", ASSETS_DIR=str(tmp_path / "ed")))
    assert url["kind"] == "url" and url["origin"] == "https://cdn.example.org"
    bad = wb.asset_settings(wb.Filter.Valves(ASSETS_URL="javascript:alert(1)", ASSETS_DIR=str(tmp_path / "none")))
    assert bad["kind"] == "esm.sh"


def test_csp():
    csp = wb.content_security_policy("N", "https://esm.sh", False)
    assert "script-src 'self' 'nonce-N' 'wasm-unsafe-eval' https://esm.sh" in csp
    assert "frame-src 'none'" in csp and "object-src 'none'" in csp and "'unsafe-eval'" not in csp.replace("wasm-unsafe-eval", "")
    assert "frame-src https:" in wb.content_security_policy("N", "", True)


def test_valves_have_safe_bounds():
    with pytest.raises(Exception):
        wb.Filter.Valves(MAX_IMAGE_MB=0)
    with pytest.raises(Exception):
        wb.Filter.Valves(POLL_SECONDS=0.1)
    assert wb.Filter.Valves().ALLOW_EMBEDS is False
