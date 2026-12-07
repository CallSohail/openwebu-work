"""Unit tests for Knowledge Visuals. Run: python -m pytest -q test_knowledge_visuals.py

They need only pydantic and pytest. Open WebUI's own tool entry is replaced by a stand-in; the browser test
(tests/e2e.mjs) runs the real one inside Open WebUI 0.13.4. With Open WebUI installed, one more test builds the real entry.
"""

import asyncio
import importlib.util
import os
import pathlib

import pytest

spec = importlib.util.spec_from_file_location("knowledge_visuals", pathlib.Path(__file__).with_name("knowledge_visuals.py"))
kv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kv)

LEGACY = {"info": {"params": {"function_calling": "legacy"}}}
SPEC = {"name": "render_visualization", "description": "builtin", "parameters": {"type": "object", "properties": {}}}
TOOL = {"tool_id": "builtin:render_visualization", "callable": None, "spec": SPEC, "type": "builtin"}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def stand_in(monkeypatch):
    seen = {}

    async def fake(extra):
        seen["extra"] = extra
        return dict(TOOL)

    monkeypatch.setattr(kv, "builtin_tool", fake)
    return seen


def body():
    return {"messages": [{"role": "user", "content": "How do I register?"}]}


def test_legacy_model_gets_the_builtin_tool(stand_in):
    b, metadata = body(), {"chat_id": "c", "message_id": "m"}
    run(kv.Filter().inlet(b, __metadata__=metadata, __model__=LEGACY, __user__={"id": "u"}))
    assert b["tools"] == [{"type": "function", "function": SPEC}]
    assert metadata["tools"]["render_visualization"]["tool_id"] == "builtin:render_visualization"
    assert b["messages"] == body()["messages"]  # the prompt and the question are not touched
    assert stand_in["extra"]["__metadata__"] is metadata and stand_in["extra"]["__chat_id__"] == "c"


def test_legacy_read_from_request_params(stand_in):
    b, metadata = body(), {"params": {"function_calling": "legacy"}}
    run(kv.Filter().inlet(b, __metadata__=metadata, __model__={}))
    assert "tools" in b


def test_existing_tools_are_kept_and_not_duplicated(stand_in):
    other = {"type": "function", "function": {"name": "search"}}
    b = body() | {"tools": [other]}
    metadata = {"tools": {"search": {"x": 1}}}
    filt = kv.Filter()
    run(filt.inlet(b, __metadata__=metadata, __model__=LEGACY))
    run(filt.inlet(b, __metadata__=metadata, __model__=LEGACY))
    assert [t["function"]["name"] for t in b["tools"]] == ["search", "render_visualization"]
    assert set(metadata["tools"]) == {"search", "render_visualization"}


@pytest.mark.parametrize("case", ["native", "task", "user_off", "disabled", "no_metadata"])
def test_left_alone(stand_in, case):
    filt = kv.Filter()
    b, metadata, model, user = body(), {}, LEGACY, None
    if case == "native":
        model = {"info": {"params": {}}}
    if case == "task":
        metadata = {"task": "title_generation"}
    if case == "user_off":
        user = {"valves": filt.UserValves(enabled=False)}
    if case == "disabled":
        filt.valves.enabled = False
    if case == "no_metadata":
        metadata = None
    run(filt.inlet(b, __user__=user, __metadata__=metadata, __model__=model))
    assert b == body() and "extra" not in stand_in


def test_without_open_webui_nothing_changes(monkeypatch):
    async def missing(extra):
        return None

    monkeypatch.setattr(kv, "builtin_tool", missing)
    b, metadata = body(), {}
    run(kv.Filter().inlet(b, __metadata__=metadata, __model__=LEGACY))
    assert b == body() and metadata == {}


def test_stream_puts_the_tool_back_when_open_webui_rebuilt_tools(stand_in):
    metadata = {}
    filt = kv.Filter()
    run(filt.inlet(body(), __metadata__=metadata, __model__=LEGACY))
    metadata["tools"] = {"clock": {}}  # what Open WebUI does when the model has other tools
    event = {"choices": [{"delta": {"content": "x"}}]}
    assert run(filt.stream(event, __metadata__=metadata)) is event
    assert set(metadata["tools"]) == {"clock", "render_visualization"}


def test_stream_ignores_requests_it_did_not_touch():
    metadata = {"tools": {"clock": {}}}
    run(kv.Filter().stream({"choices": []}, __metadata__=metadata))
    run(kv.Filter().stream({"choices": []}, __metadata__=None))
    assert metadata == {"tools": {"clock": {}}}


def test_real_open_webui_entry_when_installed(tmp_path):
    pytest.importorskip("open_webui")
    os.environ.setdefault("WEBUI_SECRET_KEY", "test")
    os.environ.setdefault("DATA_DIR", str(tmp_path))
    tool = run(kv.builtin_tool({}))
    if tool is None:
        pytest.skip("Open WebUI could not start here")
    assert tool["tool_id"] == "builtin:render_visualization" and tool["type"] == "builtin"
    assert tool["spec"]["name"] == "render_visualization" and "Render an interactive chart" in tool["spec"]["description"]
    assert set(tool["spec"]["parameters"]["properties"]) >= {"title", "html"}
    assert run(tool["callable"](title="T", html="<p>x</p>")) == {"status": "accepted"}
