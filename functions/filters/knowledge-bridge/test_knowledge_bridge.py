"""Tests for Knowledge Bridge. No Open WebUI needed.

    python -m pip install "pydantic>=2,<3" pytest
    python -m pytest -q test_knowledge_bridge.py
"""

import asyncio
import importlib.util
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("knowledge_bridge", HERE / "knowledge_bridge.py")
kb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kb)

KNOWLEDGE = [{"id": "kb1", "name": "Général Evebot", "type": "collection"}]
MODEL = {"id": "m", "info": {"meta": {"knowledge": KNOWLEDGE, "capabilities": {"file_context": True}}}}
NATIVE = {"chat_id": "c1", "message_id": "m1", "session_id": "s1", "params": {}}


def run(coro):
    return asyncio.run(coro)


def body(text="Comment se connecter au Wi-Fi ?"):
    return {"messages": [{"role": "user", "content": text}]}


class Recorder:
    def __init__(self):
        self.events = []

    async def __call__(self, event):
        self.events.append(event)


def test_native_requests_get_the_knowledge_as_legacy_does():
    rec = Recorder()
    b = run(kb.Filter().inlet(body(), __metadata__=NATIVE, __model__=MODEL, __event_emitter__=rec))
    assert b["files"] == [{"id": "kb1", "name": "Général Evebot", "type": "collection", "knowledge_bridge": True}]
    assert rec.events[0]["data"]["action"] == "knowledge_search" and rec.events[0]["data"]["done"] is False


def test_old_knowledge_formats_are_converted_like_legacy():
    model = {"info": {"meta": {"capabilities": {"file_context": True}, "knowledge": [
        {"collection_name": "abc", "name": "Old"},
        {"collection_names": ["file-1", "file-2"], "name": "Older"},
    ]}}}
    b = run(kb.Filter().inlet(body(), __metadata__=NATIVE, __model__=model))
    assert b["files"][0] == {"id": "abc", "name": "Old", "legacy": True, "knowledge_bridge": True}
    assert b["files"][1]["type"] == "collection" and b["files"][1]["collection_names"] == ["file-1", "file-2"]


def test_chat_files_are_kept_and_knowledge_is_not_added_twice():
    b = body()
    b["files"] = [{"type": "file", "id": "f1"}, {"id": "kb1", "type": "collection", "name": "Général Evebot"}]
    run(kb.Filter().inlet(b, __metadata__=NATIVE, __model__=MODEL))
    assert len(b["files"]) == 2 and b["files"][0]["id"] == "f1"


def test_legacy_tasks_api_and_models_without_knowledge_are_left_alone():
    f = kb.Filter()
    for meta, model in [
        ({**NATIVE, "params": {"function_calling": "legacy"}}, MODEL),
        ({**NATIVE, "task": "title_generation"}, MODEL),
        ({"chat_id": "c1"}, MODEL),  # API call: no session, no native tools
        (NATIVE, {"info": {"meta": {"capabilities": {"file_context": True}}}}),
    ]:
        b = body()
        run(f.inlet(b, __metadata__=meta, __model__=model))
        assert "files" not in b


def test_without_file_context_nothing_changes_and_only_admins_are_told():
    model = {"info": {"meta": {"knowledge": KNOWLEDGE, "capabilities": {}}}}
    for role, told in [("admin", True), ("user", False)]:
        rec = Recorder()
        b = run(kb.Filter().inlet(body(), __user__={"role": role}, __metadata__=NATIVE, __model__=model, __event_emitter__=rec))
        assert "files" not in b and bool(rec.events) is told
        if told:
            assert "File Context" in rec.events[0]["data"]["description"]


def tools(*names):
    return [{"type": "function", "function": {"name": n}} for n in names]


def test_request_hides_knowledge_tools_once_bridged():
    meta = {**NATIVE, "files": [{"id": "kb1", "type": "collection", "knowledge_bridge": True}]}
    b = {"tools": tools("query_knowledge_files", "render_visualization", "search_knowledge_files", "view_file")}
    run(kb.Filter().request(b, __metadata__=meta))
    assert [t["function"]["name"] for t in b["tools"]] == ["render_visualization", "view_file"]


def test_request_leaves_tools_alone_when_nothing_was_bridged_or_the_valve_is_off():
    b = {"tools": tools("query_knowledge_files", "render_visualization")}
    run(kb.Filter().request(b, __metadata__=NATIVE))
    assert len(b["tools"]) == 2
    f = kb.Filter()
    f.valves.hide_knowledge_tools = False
    meta = {**NATIVE, "files": [{"id": "kb1", "knowledge_bridge": True}]}
    run(f.request(b, __metadata__=meta))
    assert len(b["tools"]) == 2


def test_an_empty_tool_list_is_removed():
    meta = {**NATIVE, "files": [{"id": "kb1", "knowledge_bridge": True}]}
    b = {"tools": tools("query_knowledge_files")}
    run(kb.Filter().request(b, __metadata__=meta))
    assert "tools" not in b
