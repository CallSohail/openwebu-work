"""An OpenAI-compatible fake model for the whiteboard's browser tests.

    python tests/fake_model.py 9998

Each line of the user's message of the form

    CALL <tool name> <JSON arguments>

becomes a tool call with exactly those arguments (several lines, several calls). Once the tool
results are back, the model answers "Done." and quotes the first result, so a test can read it.
Anything else gets a short streamed answer.
"""

import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9998
MODELS = [{"id": "fake-draw", "object": "model", "owned_by": "test"}]
CALL = re.compile(r"^CALL (\w+) ?(.*)$", re.M)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self.send(200, {"object": "list", "data": MODELS})
        self.send(404, {"error": "not found"})

    def chunk(self, model, delta, finish=None):
        body = {"id": "x", "object": "chat.completion.chunk", "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        self.wfile.write(b"data: " + json.dumps(body).encode() + b"\n\n")
        self.wfile.flush()

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def done(self, model, finish):
        self.chunk(model, {}, finish)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        model, messages = body.get("model"), body.get("messages") or []
        user = next((m for m in reversed(messages) if m.get("role") == "user"), {})
        text = user.get("content") if isinstance(user.get("content"), str) else json.dumps(user.get("content"))
        text = text or ""
        if not body.get("stream") or "### Task" in text:
            reply = '{"title": "Whiteboard test", "tags": [], "follow_ups": []}' if "### Task" in text else "Short reply."
            return self.send(200, {"id": "x", "object": "chat.completion", "model": model,
                                   "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}]})
        offered = {t.get("function", {}).get("name") for t in body.get("tools") or [] if isinstance(t, dict)}
        last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
        results = [m for m in messages[last_user + 1:] if m.get("role") == "tool"]
        calls = [(name, args or "{}") for name, args in CALL.findall(text) if name in offered]
        self.stream()
        if calls and not results:
            self.chunk(model, {"role": "assistant", "tool_calls": [
                {"index": i, "id": f"call_{i}_{name}", "type": "function", "function": {"name": name, "arguments": args}}
                for i, (name, args) in enumerate(calls)
            ]})
            time.sleep(0.3)
            return self.done(model, "tool_calls")
        if results:
            first = results[0].get("content")
            first = first if isinstance(first, str) else json.dumps(first)
            answer = "Done. RESULT " + first[:1500]
        elif CALL.search(text):
            answer = "No such tool offered: " + ", ".join(sorted(n for n in offered if n))
        else:
            answer = "A short answer."
        for word in answer.split(" "):
            self.chunk(model, {"content": word + " "})
        self.done(model, "stop")


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
