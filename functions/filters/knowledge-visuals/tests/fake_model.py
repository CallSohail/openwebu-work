"""An OpenAI-compatible model for testing Knowledge Visuals against a real Open WebUI 0.13.4.

    python tests/fake_model.py 9995

It serves chat completions and embeddings, so Open WebUI's own RAG pipeline (retrieval, <source> context, citations)
runs for real. When it is offered the render_visualization tool, it answers like a tool-calling model: some text with
a citation, then a native render_visualization tool call whose arguments stream in uneven pieces; after the tool result
it adds a closing sentence. GET /log returns, for each chat request, what reached the model.
"""

import hashlib
import json
import math
import random
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9995
MODELS = [{"id": "fake-eve", "object": "model", "owned_by": "test"}, {"id": "fake-embed", "object": "model", "owned_by": "test"}]
LOG: list = []

TEXT = {
    "register": "To register, create your account, pay the CVEC, then upload your documents [1].",
    "fees": "Fees are 178 € for a bachelor's year and 254 € for a master's year [1].",
}


def text_of(message):
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def embed(text):
    vec = []
    for i in range(64):
        h = hashlib.sha256(f"{i}:{text.lower()}".encode()).digest()
        vec.append((h[0] - 128) / 128)
    words = set(text.lower().split())
    for w in words:
        vec[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 2
    norm = math.sqrt(sum(v * v for v in vec)) or 1
    return [v / norm for v in vec]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self.json(200, {"object": "list", "data": MODELS})
        if self.path.startswith("/log"):
            return self.json(200, LOG)
        self.json(404, {})

    def chunk(self, delta, finish=None):
        body = {"id": "c1", "object": "chat.completion.chunk", "created": int(time.time()), "model": "fake-eve",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        data = f"data: {json.dumps(body)}\n\n".encode()
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path.rstrip("/").endswith("/embeddings"):
            inputs = body.get("input")
            inputs = inputs if isinstance(inputs, list) else [inputs]
            return self.json(200, {"object": "list", "model": "fake-embed",
                                   "data": [{"object": "embedding", "index": i, "embedding": embed(str(t))} for i, t in enumerate(inputs)]})
        messages = body.get("messages") or []
        system = "\n".join(text_of(m) for m in messages if m.get("role") == "system")
        everything = "\n".join(text_of(m) for m in messages)
        last = next((text_of(m) for m in reversed(messages) if m.get("role") == "user"), "")
        question = last.split("</context>")[-1] if "</context>" in last else last
        # Background tasks (title, tags, follow-ups) are not streamed; the RAG template itself also says "### Task"
        is_task = not body.get("stream") and ("### Task" in everything or "### Guidelines" in everything)
        LOG.append({"question": question[-300:], "tools": bool(body.get("tools")), "tool_names": [((t or {}).get("function") or {}).get("name") for t in (body.get("tools") or [])], "viz_desc": any("Render an interactive chart" in (((t or {}).get("function") or {}).get("description") or "") for t in (body.get("tools") or [])),
                    "tool_messages": sum(1 for m in messages if m.get("role") == "tool"),
                    "tool_calls": sum(len(m.get("tool_calls") or []) for m in messages if m.get("role") == "assistant"),
                    "sources": "<source" in everything, "task": is_task, "stream": bool(body.get("stream"))})
        has_viz = any(((t or {}).get("function") or {}).get("name") == "render_visualization" for t in (body.get("tools") or []))
        after_tool = bool(messages) and messages[-1].get("role") == "tool"
        if not is_task and has_viz and body.get("stream"):
            folded = question.lower()
            call = None
            if after_tool:
                text = "The visual above sums it up."
            elif "register" in folded:
                text = "To register, create your account, pay the CVEC, then upload your documents [1]."
                call = {"title": "Registration steps", "html": '<ol id="steps"><li>Create your account [1]</li><li>Pay the CVEC: 103 €</li><li>Upload your documents</li><li>Collect your card</li></ol><p id="state"></p><script>document.getElementById("state").textContent = document.querySelectorAll("#steps li").length + " steps";</script>'}
            elif "fees" in folded:
                text = "Fees are 178 € for a bachelor's year and 254 € for a master's year [1]."
                call = {"title": "Annual fees", "libraries": ["chartjs"], "html": "<div class=\"chart-container\" style=\"height:14rem\"><canvas id=\"c\"></canvas></div><script>new Chart(document.getElementById('c'),{type:'bar',data:{labels:['Bachelor','Master','Doctorate'],datasets:[{label:'Fee',data:[178,254,397]}]},options:{responsive:true,maintainAspectRatio:false}});</script>"}
            else:
                text = "Hello! How can I help you with the university today?" if "bonjour" in folded or "hello" in folded else "Sure, the CVEC costs 103 € [1]."
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            rng = random.Random(len(text))
            i = 0
            while i < len(text):
                n = rng.randint(1, 7)
                self.chunk({"content": text[i:i + n]})
                i += n
                time.sleep(0.004)
            if call:
                args = json.dumps(call, ensure_ascii=False)
                self.chunk({"tool_calls": [{"index": 0, "id": "call_fake1", "type": "function", "function": {"name": "render_visualization", "arguments": ""}}]})
                i = 0
                while i < len(args):
                    n = rng.randint(3, 20)
                    self.chunk({"tool_calls": [{"index": 0, "function": {"arguments": args[i:i + n]}}]})
                    i += n
                    time.sleep(0.004)
                self.chunk({}, "tool_calls")
            else:
                self.chunk({}, "stop")
            data = b"data: [DONE]\n\n"
            self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n0\r\n\r\n")
            self.wfile.flush()
            return
        if is_task:
            reply = '{"title": "University question", "tags": ["General"], "follow_ups": []}'
        else:
            reply = "Hello! How can I help you with the university today?"
            folded = question.lower()
            for key, text in TEXT.items():
                if key in folded:
                    reply = text
                    break
            else:
                if "follow" in folded:
                    reply = "Sure, as said before, the CVEC costs 103 € [1]."
        if not body.get("stream"):
            return self.json(200, {"id": "c1", "object": "chat.completion", "created": int(time.time()), "model": "fake-eve",
                                   "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        rng = random.Random(len(reply))
        i = 0
        while i < len(reply):
            n = rng.randint(1, 7)
            self.chunk({"content": reply[i:i + n]})
            i += n
            time.sleep(0.004)
        self.chunk({}, "stop")
        data = b"data: [DONE]\n\n"
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n0\r\n\r\n")
        self.wfile.flush()


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
