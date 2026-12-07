"""Unit tests for Knowledge Visuals. Run: python -m pytest -q test_knowledge_visuals.py

They need only pydantic and pytest. Without Open WebUI installed the filter uses its fallback prompt and checks;
with it installed (as in the browser test) it uses Open WebUI's own.
"""

import asyncio
import importlib.util
import json
import pathlib

import pytest

spec = importlib.util.spec_from_file_location("knowledge_visuals", pathlib.Path(__file__).with_name("knowledge_visuals.py"))
kv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kv)

TAG = '<render_visualization title="Steps">\n<ol><li>One [1]</li><li>Two</li></ol>\n<script>let a = "<b>";</script>\n</render_visualization>'
ANSWER = "Do this first [1].\n\n" + TAG + "\n"
LEGACY = {"info": {"params": {"function_calling": "legacy"}}}


def run(coro):
    return asyncio.run(coro)


def body(text="How do I register?", system=None):
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": text}]
    return {"messages": messages}


class Events:
    def __init__(self):
        self.items = []

    async def __call__(self, event):
        self.items.append(event)


def full_flow(answer=ANSWER, chunk=5, filt=None, metadata=None):
    filt = filt or kv.Filter()
    metadata = metadata or {"message_id": "m1", "chat_id": "c1"}
    events = Events()
    run(filt.inlet(body(), __metadata__=metadata, __model__=LEGACY))
    shown = ""
    pieces = [answer[i:i + chunk] for i in range(0, len(answer), chunk)]
    for i, piece in enumerate(pieces):
        event = {"choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": "stop" if i == len(pieces) - 1 else None}]}
        event = run(filt.stream(event, __metadata__=metadata, __event_emitter__=events))
        shown += event["choices"][0]["delta"].get("content") or ""
    saved = {"messages": [{"role": "user", "content": "How do I register?"}, {"role": "assistant", "id": "m1", "content": shown}]}
    run(filt.outlet(saved, __metadata__=metadata, __event_emitter__=events))
    return shown, saved["messages"][-1], events.items


# ------------------------------------------------------------------ parsing


def test_parse_block_reads_title_html_and_libraries():
    args = kv.parse_block('<render_visualization title="Fees" libraries="chartjs"><canvas></canvas></render_visualization>')
    assert args == {"title": "Fees", "html": "<canvas></canvas>", "libraries": ["chartjs"]}


def test_parse_block_single_quotes_fence_and_heading_title():
    args = kv.parse_block("<render_visualization>\n```html\n<h3>My <b>plan</b></h3><p>x</p>\n```\n</render_visualization>")
    assert args["html"] == "<h3>My <b>plan</b></h3><p>x</p>" and args["title"] == "My plan" and "libraries" not in args
    assert kv.parse_block("<render_visualization title='A'><p>x</p></render_visualization>")["title"] == "A"


def test_parse_block_chartjs_detected_from_script_and_unclosed_tag():
    args = kv.parse_block('<render_visualization title="C"><script>new Chart(c, {})</script>')
    assert args["libraries"] == ["chartjs"]


def test_parse_block_rejects_empty():
    assert kv.parse_block('<render_visualization title="x">  </render_visualization>') is None
    assert kv.parse_block("no tag") is None


def test_validate_uses_size_and_title_limits():
    assert run(kv.validate("T", "<p>x</p>", None))
    assert not run(kv.validate("", "<p>x</p>", None))
    assert not run(kv.validate("T", "x" * (kv.MAX_HTML_BYTES + 1), None))


# ------------------------------------------------------------------ stream hiding


@pytest.mark.parametrize("size", [1, 2, 3, 7, 13, 20, 50, 10000])
def test_stripper_hides_the_tag_at_any_chunk_size(size):
    text = "Before <b>bold</b> and a < sign.\n\n" + TAG + "\n\nAfter."
    stripper = kv.TagStripper()
    out = "".join(stripper.feed(text[i:i + size]) for i in range(0, len(text), size)) + stripper.finish()
    assert out == "Before <b>bold</b> and a < sign.\n\n\n\nAfter."
    assert stripper.blocks == [TAG] and stripper.opened


def test_stripper_releases_a_false_start_and_keeps_unclosed_tag():
    stripper = kv.TagStripper()
    assert stripper.feed("a <render") == "a "
    assert stripper.feed("ing> ok") == "<rendering> ok"
    stripper = kv.TagStripper()
    assert stripper.feed("x <render_visualization title='t'><p>y") == "x "
    assert stripper.finish() == "" and stripper.blocks == ["<render_visualization title='t'><p>y"]


# ------------------------------------------------------------------ inlet


def test_inlet_adds_builtin_instructions_once_for_legacy():
    filt = kv.Filter()
    b = body(system="You are EveBot.")
    run(filt.inlet(b, __metadata__={"message_id": "m"}, __model__=LEGACY))
    run(filt.inlet(b, __metadata__={"message_id": "m"}, __model__=LEGACY))
    system = b["messages"][0]["content"]
    assert system.startswith("You are EveBot.") and system.count(kv.MARKER) == 1
    assert "Render an interactive chart" in system and "<render_visualization" in system


def test_inlet_reads_legacy_from_request_params():
    b = body()
    run(kv.Filter().inlet(b, __metadata__={"params": {"function_calling": "legacy"}}, __model__={}))
    assert b["messages"][0]["role"] == "system"


@pytest.mark.parametrize("case", ["native", "task", "smalltalk", "user_off", "disabled"])
def test_inlet_leaves_request_alone(case):
    filt = kv.Filter()
    b = body("Merci !" if case == "smalltalk" else "How do I register?")
    metadata, model, user = {}, LEGACY, None
    if case == "native":
        model = {"info": {"params": {}}}
    if case == "task":
        metadata = {"task": "title_generation"}
    if case == "user_off":
        user = {"valves": filt.UserValves(enabled=False)}
    if case == "disabled":
        filt.valves.enabled = False
    run(filt.inlet(b, __user__=user, __metadata__=metadata, __model__=model))
    assert b == body("Merci !" if case == "smalltalk" else "How do I register?")


def test_inlet_serves_native_when_legacy_only_off():
    filt = kv.Filter()
    filt.valves.legacy_only = False
    b = body()
    run(filt.inlet(b, __metadata__={}, __model__={}))
    assert kv.MARKER in b["messages"][0]["content"]


def test_inlet_removes_earlier_visual_calls_only():
    messages = [
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "answer [1]"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "call_lv_1", "function": {"name": "render_visualization"}}]},
        {"role": "tool", "tool_call_id": "call_lv_1", "content": "{}"},
        {"role": "assistant", "content": "x", "tool_calls": [{"id": "call_other", "function": {"name": "search"}}]},
        {"role": "tool", "tool_call_id": "call_other", "content": "r"},
        {"role": "user", "content": "q2"},
    ]
    run(kv.Filter().inlet({"messages": messages}, __metadata__={}, __model__=LEGACY))
    roles = [m["role"] for m in messages if m["role"] != "system"]
    assert roles == ["user", "assistant", "assistant", "tool", "user"]
    assert any(m.get("content") == "answer [1]" and "tool_calls" not in m for m in messages)
    assert not any(m.get("tool_call_id") == "call_lv_1" for m in messages)


# ------------------------------------------------------------------ the full flow


@pytest.mark.parametrize("chunk", [1, 4, 9, 64, 5000])
def test_full_flow_saves_a_builtin_call(chunk):
    shown, message, events = full_flow(chunk=chunk)
    assert "render_visualization" not in shown and "Do this first [1]." in shown
    call, result = message["output"][-2:]
    assert message["output"][0]["type"] == "message" and "[1]" in message["output"][0]["content"][0]["text"]
    assert call["type"] == "function_call" and call["name"] == "render_visualization"
    assert call["tool_id"] == "builtin:render_visualization" and call["tool_type"] == "builtin" and call["call_id"].startswith("call_lv_")
    assert json.loads(call["arguments"]) == {"title": "Steps", "html": '<ol><li>One [1]</li><li>Two</li></ol>\n<script>let a = "<b>";</script>'}
    assert result["type"] == "function_call_output" and result["call_id"] == call["call_id"] and result["status"] == "completed"
    statuses = [e["data"] for e in events if e["type"] == "status"]
    assert statuses[0]["done"] is False and statuses[-1]["done"] is True and statuses[-1]["hidden"] is True
    completions = [e for e in events if e["type"] == "chat:completion"]
    assert len(completions) == 1 and completions[0]["data"]["output"] == message["output"]


def test_full_flow_keeps_existing_output_items():
    filt = kv.Filter()
    run(filt.inlet(body(), __metadata__={"message_id": "m"}, __model__=LEGACY))
    existing = [{"type": "message", "id": "msg_1", "content": [{"type": "output_text", "text": ANSWER}]}]
    saved = {"messages": [{"role": "assistant", "id": "m", "content": ANSWER, "output": existing}]}
    run(filt.outlet(saved, __metadata__={"message_id": "m"}))
    out = saved["messages"][0]["output"]
    assert [i["type"] for i in out] == ["message", "function_call", "function_call_output"]
    assert out[0]["id"] == "msg_1" and "render_visualization" not in out[0]["content"][0]["text"]
    assert saved["messages"][0]["content"] == "Do this first [1]."


def test_invalid_visual_falls_back_to_plain_text():
    shown, message, events = full_flow(answer='Text [1].\n<render_visualization title="x">\n</render_visualization>')
    assert shown.strip() == "Text [1]." and "output" not in message
    assert not any(e["type"] == "chat:completion" for e in events)
    assert events[-1]["data"]["done"] is True


def test_answer_without_tag_is_untouched():
    shown, message, events = full_flow(answer="Just text with <b>html</b> and code `<x>`.")
    assert shown == "Just text with <b>html</b> and code `<x>`." and "output" not in message and events == []


def test_only_one_visual_is_saved():
    _, message, _ = full_flow(answer="a\n" + TAG + "\nb\n" + TAG.replace("Steps", "Two"))
    assert sum(1 for i in message["output"] if i["type"] == "function_call") == 1


def test_outlet_never_raises_and_ignores_other_messages():
    filt = kv.Filter()
    for odd in [{}, {"messages": []}, {"messages": [{"role": "user", "content": "x"}]}, {"messages": "x"}]:
        assert run(filt.outlet(odd, __metadata__={"message_id": "z"})) == odd


def test_stream_passes_odd_events_and_unknown_messages():
    filt = kv.Filter()
    assert run(filt.stream({"choices": [{"delta": {"content": "x"}}]}, __metadata__={"message_id": "none"})) == {"choices": [{"delta": {"content": "x"}}]}
    run(filt.inlet(body(), __metadata__={"message_id": "m"}, __model__=LEGACY))
    for odd in [{"choices": None}, {"choices": ["x"]}, {"choices": [{"delta": None}]}, {"usage": {}}]:
        assert run(filt.stream(odd, __metadata__={"message_id": "m"})) is not None


def test_status_can_be_turned_off():
    filt = kv.Filter()
    filt.valves.show_status = False
    _, _, events = full_flow(filt=filt)
    assert all(e["type"] != "status" for e in events)
