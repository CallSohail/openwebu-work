"""Tests for Knowledge Visuals.

    python -m pip install "pydantic>=2,<3" pytest
    python -m pytest -q test_knowledge_visuals.py

Node is used, when installed, to check that every generated script is valid JavaScript.
"""

import asyncio
import copy
import html.parser
import importlib.util
import json
import pathlib
import re
import shutil
import subprocess

import pytest

HERE = pathlib.Path(__file__).parent
_spec = importlib.util.spec_from_file_location("knowledge_visuals", HERE / "knowledge_visuals.py")
kv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kv)


def run(coro):
    return asyncio.run(coro)


LEGACY = {"params": {"function_calling": "legacy"}, "message_id": "m1", "chat_id": "c1"}

SPECS = {
    "steps": {"type": "steps", "title": "Register", "items": [{"title": "Create account", "text": "Portal [1]"}, {"title": "Pay", "tip": "Keep it"},
                                                             {"title": "Upload", "warning": "Before July"}]},
    "checklist": {"type": "checklist", "items": [{"text": "Passport", "required": True}, {"text": "Photo", "detail": "35x45"}, "Scholarship notice"]},
    "timeline": {"type": "timeline", "items": [{"date": "1 June", "title": "Open", "status": "done"}, {"date": "15 July", "title": "Deadline"}]},
    "flowchart": {"type": "flowchart", "nodes": [{"id": "s", "label": "Start", "kind": "start"}, {"id": "q", "label": "French degree?"},
                                                 {"id": "a", "label": "Parcoursup"}, {"id": "b", "label": "Campus France"}, {"id": "e", "label": "Done", "kind": "end"}],
                  "edges": [{"from": "s", "to": "q"}, {"from": "q", "to": "a", "label": "Yes"}, {"from": "q", "to": "b", "label": "No"},
                            {"from": "a", "to": "e"}, {"from": "b", "to": "e"}, {"from": "e", "to": "s", "label": "again"}]},
    "chart": {"type": "chart", "chart": "bar", "labels": ["L", "M", "D"], "series": [{"name": "Fee", "values": [178, "254", 397]}], "unit": "€"},
    "comparison": {"type": "comparison", "options": [{"name": "A", "pros": ["x"], "cons": ["y"]}, {"name": "B", "summary": "s"}],
                   "criteria": [{"label": "Cost", "values": ["1", "2"]}]},
    "stats": {"type": "stats", "items": [{"label": "Students", "value": "12 000", "tone": "good"}]},
    "cards": {"type": "cards", "items": [{"title": "Office", "text": "Building 1"}, {"title": "Library", "text": "Open 8-20"}]},
    "table": {"type": "table", "columns": ["Year", "Fee"], "rows": [["L", "178"], ["M", "254"]]},
}


class Checker(html.parser.HTMLParser):
    VOID = {"br", "input", "img", "hr", "meta", "link", "path", "rect", "polygon", "circle", "line", "polyline", "ellipse"}

    def __init__(self):
        super().__init__()
        self.stack = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        for name, _ in attrs:
            if name.startswith("on"):
                self.errors.append("event handler attribute " + name)
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unbalanced </{tag}> (open: {self.stack[-3:]})")
        else:
            self.stack.pop()


def check_html(markup):
    checker = Checker()
    checker.feed(markup)
    checker.close()
    assert not checker.errors, checker.errors
    assert not checker.stack, checker.stack


# ------------------------------------------------------------------ rendering every type


@pytest.mark.parametrize("name", list(SPECS))
def test_every_type_renders_valid_html(name):
    spec = kv.normalize(SPECS[name], kv.TYPES)
    assert spec and spec["type"] == name
    args = kv.render(spec, "en", {1: "guide.pdf"})
    assert args and 1 <= len(args["title"]) <= 160
    assert len(args["html"].encode()) <= kv.MAX_HTML_BYTES
    check_html(args["html"])
    assert args["libraries"] == (["chartjs"] if name == "chart" else [])


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
@pytest.mark.parametrize("name", list(SPECS))
def test_every_script_is_valid_javascript(name, tmp_path):
    args = kv.render(kv.normalize(SPECS[name], kv.TYPES), "en", {})
    for i, script in enumerate(re.findall(r"<script>([\s\S]*?)</script>", args["html"])):
        path = tmp_path / f"{name}{i}.js"
        path.write_text(script)
        result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr


def test_static_mode_has_no_scripts():
    for name in SPECS:
        args = kv.render(kv.normalize(SPECS[name], kv.TYPES), "en", {}, interactive=False)
        assert "<script" not in args["html"], name


def test_everything_the_model_wrote_is_escaped():
    evil = {"type": "cards", "title": "<b>t</b>", "items": [
        {"title": "<img src=x onerror=alert(1)>", "text": "</script><script>alert(2)</script>"},
        {"title": 'x" onmouseover="alert(3)', "text": "<a href='javascript:alert(4)'>y</a>"}],
        "followups": ["</script><script>alert(5)</script>"]}
    args = kv.render(kv.normalize(evil, kv.TYPES), "en", {})
    markup = args["html"]
    check_html(markup)
    assert "<img" not in markup and "<a " not in markup and "<script>alert" not in markup
    assert markup.count("<script>") == 1  # only the filter's own script
    # The data inside the script cannot close it
    script = re.search(r"<script>([\s\S]*?)</script>", markup).group(1)
    assert "</" not in script


def test_script_data_cannot_break_out_of_the_script():
    spec = kv.normalize({"type": "chart", "labels": ["</script><b>", "b"], "series": [{"name": "<!--", "values": [1, 2]}]}, kv.TYPES)
    markup = kv.render(spec, "en", {})["html"]
    script = re.search(r"<script>([\s\S]*?)</script>", markup).group(1)
    assert "</script" not in script.lower() and "<!--" not in script


def test_inline_formatting_and_citations():
    assert kv.rich("**Bold** and `code` [1] [2, 3]") == ('<strong>Bold</strong> and <code>code</code> <sup class="kv-cite">[1]</sup> '
                                                       '<sup class="kv-cite">[2]</sup><sup class="kv-cite">[3]</sup>')
    assert kv.rich("<b>") == "&lt;b&gt;"


def test_sources_footer_names_only_cited_sources():
    spec = kv.normalize(SPECS["steps"], kv.TYPES)
    markup = kv.render(spec, "en", {1: "guide.pdf", 2: "other.pdf"})["html"]
    assert "[1] guide.pdf" in markup and "other.pdf" not in markup


def test_source_numbers_follow_open_webui():
    sources = [{"source": {"id": "k1", "name": "Knowledge"}, "document": ["a", "b"], "metadata": [{"source": "f1", "name": "guide.pdf", "page": 2}, {"source": "f1"}]},
               {"source": {"id": "k1", "name": "Knowledge"}, "document": ["c"], "metadata": [{"source": "f2", "name": "fees.pdf"}]}]
    assert kv.source_names(sources) == {1: "guide.pdf p.3", 2: "fees.pdf"}
    assert kv.source_names(None) == {}


@pytest.mark.parametrize("lang,word", [("fr", "Suivant"), ("es", "Siguiente"), ("de", "Weiter"), ("ar", "التالي"), ("zh", "下一步")])
def test_controls_follow_the_answer_language(lang, word):
    markup = kv.render(kv.normalize(SPECS["steps"], kv.TYPES), lang, {})["html"]
    assert word in markup and f'lang="{lang}"' in markup
    assert ('dir="rtl"' in markup) == (lang == "ar")


def test_oversized_visual_is_refused():
    spec = kv.normalize({"type": "table", "columns": ["a", "b"], "rows": [["x" * 300, "y" * 300]] * 60}, kv.TYPES)
    big = copy.deepcopy(spec)
    big["rows"] = big["rows"] * 10
    assert kv.render(spec, "en", {}) is not None
    assert kv.render(big, "en", {}) is None


# ------------------------------------------------------------------ reading what models write


def test_loose_json_is_forgiven():
    assert kv.parse_json_loose('{"a": 1,}') == {"a": 1}
    assert kv.parse_json_loose('json\n{"a": [1, 2,],}') == {"a": [1, 2]}
    assert kv.parse_json_loose('{“a”: 1}') == {"a": 1}
    assert kv.parse_json_loose('{"type":"steps","items":[{"title":"A"},{"title":"B"') == {"type": "steps", "items": [{"title": "A"}, {"title": "B"}]}
    assert kv.parse_json_loose('{"items":[{"title":"A"},{"title":"B cut') == {"items": [{"title": "A"}, {"title": "B cut"}]}
    assert kv.parse_json_loose("not json at all") is None
    assert kv.parse_json_loose("") is None


def test_types_and_shapes_models_invent_are_understood():
    assert kv.normalize({"type": "guide", "steps": ["One", "Two"]}, kv.TYPES)["type"] == "steps"
    assert kv.normalize({"type": "pie", "data": {"A": 1, "B": 2}}, kv.TYPES)["chart"] == "pie"
    chart = kv.normalize({"type": "chart", "data": [{"label": "A", "value": "1,5"}, {"label": "B", "value": 2}]}, kv.TYPES)
    assert chart["labels"] == ["A", "B"] and chart["series"][0]["values"] == [1.5, 2.0]
    assert kv.normalize({"nodes": [{"id": "a", "label": "A", "next": "b"}, {"id": "b", "label": "B"}]}, kv.TYPES)["edges"] == [{"from": "a", "to": "b", "label": ""}]
    assert kv.normalize({"items": [{"date": "May", "title": "x"}, {"date": "June", "title": "y"}]}, kv.TYPES)["type"] == "timeline"
    table = kv.normalize({"type": "table", "rows": [{"Year": "L", "Fee": "1"}, {"Year": "M", "Fee": "2"}]}, kv.TYPES)
    assert table["columns"] == ["Year", "Fee"] and table["rows"][1] == ["M", "2"]


def test_flowchart_links_follow_their_own_node_when_one_is_skipped():
    spec = kv.normalize({"type": "flowchart", "nodes": [{"id": "x", "label": ""}, {"id": "a", "label": "A", "yes": "b", "no": "c"},
                                                         {"id": "b", "label": "B"}, {"id": "c", "label": "C"}]}, kv.TYPES)
    assert {(e["from"], e["to"], e["label"]) for e in spec["edges"]} == {("a", "b", "Yes"), ("a", "c", "No")}


def test_flowchart_with_a_loop_lays_out():
    spec = kv.normalize(SPECS["flowchart"], kv.TYPES)
    layout = kv.layout_flowchart(spec["nodes"], spec["edges"])
    ys = {k: round(b["y"]) for k, b in layout["boxes"].items()}
    assert ys["s"] < ys["q"] < ys["a"] == ys["b"] < ys["e"]
    assert ("e", "s") in layout["back"]


def test_too_little_to_draw_gives_no_visual():
    assert kv.normalize({"type": "steps", "items": ["only one"]}, kv.TYPES) is None
    assert kv.normalize({"type": "chart", "labels": ["a"], "series": [{"values": [1]}]}, kv.TYPES) is None
    assert kv.normalize({"type": "chart", "labels": ["a", "b"], "series": [{"values": ["x", "y"]}]}, kv.TYPES) is None
    assert kv.normalize({"type": "unknown-thing"}, kv.TYPES) is None
    assert kv.normalize("text", kv.TYPES) is None


def test_types_switched_off_are_refused():
    assert kv.normalize(SPECS["chart"], ["steps"]) is None


def test_long_labels_wrap():
    lines = kv.wrap_label("A rather long label that will certainly need several lines to fit inside the node box", 22, 3)
    assert len(lines) == 3 and lines[-1].endswith("…") and all(kv._visual_len(line) <= 22 for line in lines)
    assert all(kv._visual_len(line) <= 22 for line in kv.wrap_label("学生注册流程需要按照以下步骤完成并提交所有材料", 22))


# ------------------------------------------------------------------ hiding the block while streaming

ANSWER = ('To register, create your account [1].\n\nSome code:\n```python\nprint("```visual")\n```\n\n'
          '```visual\n{"type":"steps","items":[{"title":"A"},{"title":"B"}]}\n```\nAfter.\n')


@pytest.mark.parametrize("size", [1, 2, 3, 5, 7, 11, 64, 10000])
def test_block_is_hidden_at_every_chunk_size(size):
    stripper = kv.FenceStripper()
    shown = ""
    for i in range(0, len(ANSWER), size):
        piece = stripper.feed(ANSWER[i:i + size])
        shown += piece
        assert '"type"' not in shown and "```visual\n" not in shown.replace('print("```visual")', "")
    shown += stripper.finish()
    assert stripper.blocks == ['{"type":"steps","items":[{"title":"A"},{"title":"B"}]}']
    assert shown == ('To register, create your account [1].\n\nSome code:\n```python\nprint("```visual")\n```\n\nAfter.\n')


def test_unclosed_block_at_the_end_still_counts():
    visible, blocks = kv.split_answer('Text\n\n```visual\n{"type":"cards"')
    assert visible == "Text\n\n" and blocks == ['{"type":"cards"']


def test_other_fences_and_backticks_pass():
    for text in ("Use `x` and ``y``.\n", "```json\n{\"a\":1}\n```\n", "```\nplain\n```\n", "  ```visualbasic\nDim x\n```\n", "~~~\nx\n~~~\n"):
        visible, blocks = kv.split_answer(text)
        assert visible == text and blocks == [], text


def test_tilde_and_alias_fences_are_caught():
    for opener in ("~~~visual", "```Visualization", "``` visual json", "````visual"):
        closer = "~~~" if opener.startswith("~") else "`" * (len(opener) - len(opener.lstrip("`")))
        visible, blocks = kv.split_answer(f"A\n{opener}\n{{}}\n{closer}\nB")
        assert visible == "A\nB" and blocks == ["{}"], opener


def test_text_without_newline_is_streamed_at_once():
    stripper = kv.FenceStripper()
    assert stripper.feed("Hello wor") == "Hello wor"
    assert stripper.feed("ld\n``") == "ld\n"
    assert stripper.feed("`vis") == ""  # could still become ```visual: held back
    assert stripper.feed("ta") == "```vista"  # cannot any more: released at once
    assert stripper.feed("\n```visual\n{}\n```\n") == "\n```visual\n{}\n```\n"  # inside that code block nothing is hidden
    assert stripper.blocks == []


# ------------------------------------------------------------------ the hooks


def test_inlet_adds_rules_once_for_legacy_models():
    f = kv.Filter()
    body = {"messages": [{"role": "system", "content": "You are EveBot."}, {"role": "user", "content": "How do I register?"}]}
    run(f.inlet(body, __metadata__=LEGACY))
    run(f.inlet(body, __metadata__=LEGACY))
    system = body["messages"][0]["content"]
    assert system.startswith("You are EveBot.") and system.count(kv.MARKER) == 1 and system.count(kv.MARKER_END) == 1
    assert "steps:" in system and "flowchart:" in system and '"lang":"en"' in system


def test_rules_stay_small():
    rules = kv.build_rules("auto", kv.TYPES, "en")
    assert len(rules) < 3400  # about 750 tokens at most


def test_inlet_creates_a_system_message_when_there_is_none():
    body = {"messages": [{"role": "user", "content": "Quels documents faut-il fournir ?"}]}
    run(kv.Filter().inlet(body, __metadata__=LEGACY))
    assert body["messages"][0]["role"] == "system" and '"lang":"fr"' in body["messages"][0]["content"]


@pytest.mark.parametrize("text", ["hello", "Bonjour !", "merci beaucoup", "ok", "", "Explain the fees, text only please", "sans visuel : les frais ?"])
def test_small_talk_and_plain_text_requests_are_left_alone(text):
    body = {"messages": [{"role": "user", "content": text}]}
    run(kv.Filter().inlet(body, __metadata__=LEGACY))
    assert body["messages"] == [{"role": "user", "content": text}]


def test_asking_for_a_visual_is_noticed():
    assert kv.classify("Can you show me a flowchart of the application?") == "requested"
    assert kv.classify("Montre-moi les étapes sous forme de schéma") == "requested"
    assert kv.classify("What is the deadline for registration?") == "auto"
    body = {"messages": [{"role": "user", "content": "Draw a timeline of the deadlines"}]}
    run(kv.Filter().inlet(body, __metadata__=LEGACY))
    assert "The user asked for a visual" in body["messages"][0]["content"]


def test_native_models_tasks_and_switches():
    def injected(metadata=None, model=None, valves=None, user=None, body_extra=None):
        f = kv.Filter()
        for k, v in (valves or {}).items():
            setattr(f.valves, k, v)
        body = {"messages": [{"role": "user", "content": "How do I register?"}], **(body_extra or {})}
        run(f.inlet(body, __metadata__=metadata if metadata is not None else LEGACY, __model__=model, __user__=user))
        return body["messages"][0]["role"] == "system"

    assert injected()
    assert not injected(metadata={"params": {"function_calling": "native"}})
    assert not injected(metadata={})  # Open WebUI's default is native
    assert injected(model={"info": {"params": {"function_calling": "legacy"}}}, metadata={})
    assert injected(metadata={"params": {"function_calling": "native"}}, valves={"legacy_only": False})
    native_vis = {"info": {"meta": {"builtinTools": {"visualizations": True}}}}
    assert not injected(metadata={"params": {"function_calling": "native"}}, model=native_vis, valves={"legacy_only": False})
    assert not injected(metadata={**LEGACY, "task": "title_generation"})
    assert not injected(valves={"enabled": False})
    assert not injected(user={"valves": {"enabled": False}})
    assert not injected(valves={"require_knowledge": True})
    assert injected(valves={"require_knowledge": True}, model={"info": {"meta": {"knowledge": [{"id": "k"}]}}})
    assert injected(valves={"require_knowledge": True}, body_extra={"files": [{"id": "f"}]})
    assert not injected(valves={"skip_phrases": "how do i register"})


def test_valves_shape_the_rules():
    f = kv.Filter()
    f.valves.types = "steps, checklist, nonsense"
    f.valves.visuals = "always"
    f.valves.extra_instructions = "Prefer checklists for documents."
    body = {"messages": [{"role": "user", "content": "How do I register?"}]}
    run(f.inlet(body, __metadata__=LEGACY))
    system = body["messages"][0]["content"]
    assert "- steps:" in system and "- checklist:" in system and "- chart:" not in system
    assert "every substantive answer" in system and "Prefer checklists for documents." in system


def test_earlier_visual_calls_become_plain_text_for_the_model():
    messages = [
        {"role": "user", "content": "How do I register?"},
        {"role": "assistant", "content": "Create your account [1].", "tool_calls": [
            {"id": "call_kv_abc", "type": "function", "function": {"name": "render_visualization", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "call_kv_abc", "content": '{"status": "accepted"}'},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_other", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "call_other", "content": "result"},
        {"role": "user", "content": "And the fees?"},
    ]
    kv.Filter._forget_own_calls(messages)
    assert messages[1] == {"role": "assistant", "content": "Create your account [1]."}
    assert [m["role"] for m in messages] == ["user", "assistant", "assistant", "tool", "user"]  # other tools are kept


def test_visual_only_assistant_turn_is_dropped():
    messages = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "Answer."},
                {"role": "assistant", "content": None, "tool_calls": [{"id": "call_kv_1", "function": {"name": "render_visualization"}}]},
                {"role": "tool", "tool_call_id": "call_kv_1", "content": "{}"}]
    kv.Filter._forget_own_calls(messages)
    assert messages == [{"role": "user", "content": "q"}, {"role": "assistant", "content": "Answer."}]


def stream_answer(f, text, size=4, emitter=None):
    shown = ""
    for i in range(0, len(text), size):
        event = {"choices": [{"index": 0, "delta": {"content": text[i:i + size]}, "finish_reason": None}]}
        event = run(f.stream(event, __metadata__=LEGACY, __event_emitter__=emitter))
        shown += event["choices"][0]["delta"].get("content") or ""
    event = run(f.stream({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}, __metadata__=LEGACY, __event_emitter__=emitter))
    shown += event["choices"][0]["delta"].get("content") or ""
    return shown


ANSWER2 = 'Create your account [1].\n\n```visual\n' + json.dumps(SPECS["steps"]) + '\n```\n'


def assistant(text):
    return {"id": "m1", "role": "assistant", "content": text,
            "output": [{"type": "message", "id": "msg_1", "status": "completed", "role": "assistant", "content": [{"type": "output_text", "text": text}]}],
            "sources": [{"source": {"id": "k"}, "document": ["d"], "metadata": [{"source": "f", "name": "guide.pdf"}]}]}


def test_whole_answer_flow():
    f = kv.Filter()
    events = []

    async def emitter(event):
        events.append(event)

    body = {"messages": [{"role": "user", "content": "How do I register?"}]}
    run(f.inlet(body, __metadata__=LEGACY))
    shown = stream_answer(f, ANSWER2, 3, emitter)
    assert shown.strip() == "Create your account [1]."
    assert events[0]["type"] == "status" and events[0]["data"]["done"] is False
    out = {"messages": [{"role": "user", "content": "How do I register?"}, assistant(shown)]}
    run(f.outlet(out, __metadata__=LEGACY, __event_emitter__=emitter))
    message = out["messages"][-1]
    output = message["output"]
    assert [i["type"] for i in output] == ["message", "function_call", "function_call_output"]
    call, result = output[1], output[2]
    assert call["name"] == "render_visualization" and call["tool_id"] == "builtin:render_visualization" and call["tool_type"] == "builtin"
    assert call["call_id"].startswith(kv.CALL_PREFIX) and result["call_id"] == call["call_id"] and result["status"] == "completed"
    assert json.loads(result["output"][0]["text"]) == {"status": "accepted"}
    args = json.loads(call["arguments"])
    assert args["title"] == "Register" and "[1] guide.pdf" in args["html"] and "libraries" not in args
    assert message["content"].strip() == "Create your account [1]."
    assert events[-2]["data"]["done"] is True and events[-2]["data"]["hidden"] is True
    assert events[-1] == {"type": "chat:completion", "data": {"output": output}}


def test_outlet_reads_a_non_streamed_answer():
    f = kv.Filter()
    body = {"messages": [{"role": "user", "content": "How do I register?"}]}
    run(f.inlet(body, __metadata__=LEGACY))
    out = {"messages": [body["messages"][-1], assistant(ANSWER2)]}
    run(f.outlet(out, __metadata__=LEGACY))
    message = out["messages"][-1]
    assert "```" not in message["content"] and "```" not in message["output"][0]["content"][0]["text"]
    assert message["output"][1]["type"] == "function_call"


def test_outlet_without_output_builds_one():
    out = {"messages": [{"role": "user", "content": "q"}, {"id": "m1", "role": "assistant", "content": ANSWER2}]}
    run(kv.Filter().outlet(out, __metadata__=LEGACY))
    output = out["messages"][-1]["output"]
    assert [i["type"] for i in output] == ["message", "function_call", "function_call_output"]


def test_placement_before_and_several_visuals():
    f = kv.Filter()
    f.valves.placement = "before"
    f.valves.max_visuals = 2
    text = ANSWER2 + "\n```visual\n" + json.dumps(SPECS["chart"]) + "\n```\n```visual\n" + json.dumps(SPECS["cards"]) + "\n```"
    out = {"messages": [{"role": "user", "content": "q"}, assistant(text)]}
    run(f.outlet(out, __metadata__=LEGACY))
    types = [i["type"] for i in out["messages"][-1]["output"]]
    assert types == ["function_call", "function_call_output", "function_call", "function_call_output", "message"]
    assert json.loads(out["messages"][-1]["output"][2]["arguments"])["libraries"] == ["chartjs"]


def test_invalid_visual_falls_back_to_the_text():
    f = kv.Filter()
    events = []

    async def emitter(event):
        events.append(event)

    run(f.inlet({"messages": [{"role": "user", "content": "How do I register?"}]}, __metadata__=LEGACY))
    shown = stream_answer(f, "Answer [1].\n```visual\nthis is not json\n```\n", 5, emitter)
    out = {"messages": [{"role": "user", "content": "q"}, assistant(shown)]}
    run(f.outlet(out, __metadata__=LEGACY, __event_emitter__=emitter))
    message = out["messages"][-1]
    assert [i["type"] for i in message["output"]] == ["message"] and message["content"].strip() == "Answer [1]."
    assert events[-1]["type"] == "status" and events[-1]["data"]["hidden"] is True


def test_answers_without_a_block_are_untouched():
    out = {"messages": [{"role": "user", "content": "q"}, assistant("Just text [1].\n```python\nx = 1\n```\n")]}
    before = copy.deepcopy(out)
    run(kv.Filter().outlet(out, __metadata__=LEGACY))
    assert out == before


def test_outlet_never_raises():
    f = kv.Filter()
    for body in ({}, {"messages": None}, {"messages": []}, {"messages": [{"role": "assistant", "content": None, "output": "x"}]},
                 {"messages": [{"role": "assistant", "content": "```visual\n{\"type\":\"steps\"", "output": [None, 3]}]}):
        assert run(f.outlet(body, __metadata__=LEGACY)) is body


def test_stream_passes_odd_events_through():
    f = kv.Filter()
    run(f.inlet({"messages": [{"role": "user", "content": "How do I register?"}]}, __metadata__=LEGACY))
    for event in ({"choices": None}, {"choices": ["x"]}, {"usage": {"tokens": 1}}, {"choices": [{"delta": None}]}):
        assert run(f.stream(copy.deepcopy(event), __metadata__=LEGACY)) == event
    # Unknown answers pass untouched
    event = {"choices": [{"delta": {"content": "```visual\n"}}]}
    assert run(f.stream(copy.deepcopy(event), __metadata__={"message_id": "other"})) == event


def test_status_can_be_switched_off():
    f = kv.Filter()
    f.valves.show_status = False
    events = []

    async def emitter(event):
        events.append(event)

    run(f.inlet({"messages": [{"role": "user", "content": "How do I register?"}]}, __metadata__=LEGACY))
    shown = stream_answer(f, ANSWER2, 6, emitter)
    run(f.outlet({"messages": [{"role": "user", "content": "q"}, assistant(shown)]}, __metadata__=LEGACY, __event_emitter__=emitter))
    assert [e["type"] for e in events] == ["chat:completion"]


def test_old_streams_are_forgotten():
    f = kv.Filter()
    for i in range(520):
        run(f.inlet({"messages": [{"role": "user", "content": "How do I register?"}]}, __metadata__={**LEGACY, "message_id": f"m{i}"}))
    assert len(f._streams) <= 501
