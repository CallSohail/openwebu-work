"""An OpenAI-compatible model for testing Knowledge Visuals against a real Open WebUI 0.13.4.

    python tests/fake_model.py 9995

It serves chat completions and embeddings, so Open WebUI's own RAG pipeline (retrieval, <source> context, citations)
runs for real. When the Knowledge Visuals rules reached it, it answers like a Legacy-mode model would: the written
answer with a citation, then a ```visual block, streamed in small, uneven pieces so the fence is cut at awkward places.
Without the rules it answers in text only. GET /log returns, for each chat request, what reached the model.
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

VISUALS = {
    "register": ("To register, create your account, pay the CVEC, then upload your documents [1].",
                 {"type": "steps", "title": "Administrative registration", "lang": "en", "items": [
                     {"title": "Create your account", "text": "On the student portal [1]"},
                     {"title": "Pay the CVEC", "text": "103 € online [1]", "tip": "Keep the certificate"},
                     {"title": "Upload your documents", "warning": "Before 15 July"},
                     {"title": "Collect your student card", "text": "At the registration office"}],
                  "followups": ["Which documents do I need?"]}),
    "inscription": ("Pour vous inscrire : créez votre compte, payez la CVEC puis déposez vos pièces [1].",
                    {"type": "steps", "title": "Inscription administrative", "lang": "fr", "items": [
                        {"title": "Créer votre compte", "text": "Sur le portail étudiant [1]"},
                        {"title": "Payer la CVEC", "text": "103 € en ligne [1]"},
                        {"title": "Déposer vos pièces", "warning": "Avant le 15 juillet"}]}),
    "documents": ("You need your passport, a photo and the CVEC certificate [1].",
                  {"type": "checklist", "title": "Documents to bring", "items": [
                      {"text": "Passport or ID card", "required": True}, {"text": "ID photo", "detail": "35 × 45 mm"},
                      {"text": "CVEC certificate [1]", "required": True}, {"text": "Scholarship notice", "required": False}]}),
    "decide": ("It depends on where your previous degree comes from [1].",
               {"type": "flowchart", "title": "Which application route?", "nodes": [
                   {"id": "s", "label": "Start", "kind": "start"}, {"id": "q", "label": "Is your degree French?", "kind": "decision"},
                   {"id": "a", "label": "Apply on Parcoursup"}, {"id": "b", "label": "Apply via Campus France"},
                   {"id": "e", "label": "Enrolled", "kind": "end"}],
                "edges": [{"from": "s", "to": "q"}, {"from": "q", "to": "a", "label": "Yes"}, {"from": "q", "to": "b", "label": "No"},
                          {"from": "a", "to": "e"}, {"from": "b", "to": "e"}]}),
    "fees": ("Fees are 178 € for a bachelor's year and 254 € for a master's year [1].",
             {"type": "chart", "title": "Annual fees", "chart": "bar", "labels": ["Bachelor", "Master", "Doctorate"],
              "series": [{"name": "Fee", "values": [178, 254, 397]}], "unit": "€"}),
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
        LOG.append({"question": question[-300:], "rules": "<knowledge_visuals>" in system, "tools": bool(body.get("tools")),
                    "tool_messages": sum(1 for m in messages if m.get("role") == "tool"),
                    "tool_calls": sum(len(m.get("tool_calls") or []) for m in messages if m.get("role") == "assistant"),
                    "sources": "<source" in everything, "task": is_task, "stream": bool(body.get("stream"))})
        if is_task:
            reply = '{"title": "University question", "tags": ["General"], "follow_ups": []}'
        else:
            reply = "Hello! How can I help you with the university today?"
            folded = question.lower()
            for key, (text, visual) in VISUALS.items():
                if key in folded:
                    reply = text
                    if "<knowledge_visuals>" in system:
                        reply += "\n\n```visual\n" + json.dumps(visual, ensure_ascii=False, indent=1) + "\n```\n"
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
