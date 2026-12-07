"""Seed a throwaway Open WebUI 0.13.4 for the Knowledge Visuals browser test.

    python tests/fake_model.py 9995 &
    OPENAI_API_BASE_URL=http://127.0.0.1:9995/v1 OPENAI_API_KEY=x RAG_EMBEDDING_ENGINE=openai RAG_EMBEDDING_MODEL=fake-embed \
      RAG_OPENAI_API_BASE_URL=http://127.0.0.1:9995/v1 RAG_OPENAI_API_KEY=x open-webui serve --port 8085 &
    python tests/seed.py http://127.0.0.1:8085 knowledge_visuals.py > seed.json

Installs the filter (enabled, not global), creates a knowledge base from a small university guide, and makes two
models from the fake one: "Eve Legacy" (Legacy function calling, the knowledge base, the filter attached to it) and
"Eve Native" (Native function calling, the same knowledge and filter). Never point it at an instance people use.
"""

import json
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = sys.argv[1].rstrip("/")
SOURCE = open(sys.argv[2], encoding="utf-8").read()
PASSWORD = "knowledge-visuals-test"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
GUIDE = """University student guide.
Registration: create your account on the student portal, pay the CVEC (103 euros) online, upload your documents before 15 July,
then collect your student card at the registration office.
Documents: passport or ID card, ID photo 35x45 mm, CVEC certificate, scholarship notice if any.
Fees: 178 euros per bachelor year, 254 euros per master year, 397 euros per doctorate year.
Application route: holders of a French degree apply on Parcoursup; others apply via Campus France.
"""


def call(method, path, token=None, body=None, raw=None, content_type=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    if data is not None:
        headers["Content-Type"] = content_type or "application/json"
    try:
        with OPENER.open(urllib.request.Request(BASE + path, data=data, headers=headers, method=method), timeout=180) as response:
            out = response.read()
    except urllib.error.HTTPError as error:
        raise SystemExit(f"{method} {path} -> {error.code}: {error.read()[:400]!r}")
    return json.loads(out) if out else None


admin = call("POST", "/api/v1/auths/signup", body={"name": "Eve Admin", "email": "admin@example.test", "password": PASSWORD})["token"]
call("POST", "/api/v1/functions/create", admin, {"id": "knowledge_visuals", "name": "Knowledge Visuals", "content": SOURCE,
                                                 "meta": {"description": "Knowledge Visuals"}})
call("POST", "/api/v1/functions/id/knowledge_visuals/toggle", admin)

# A knowledge base, filled through Open WebUI's own upload and embedding pipeline
boundary = uuid.uuid4().hex
form = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"student-guide.txt\"\r\nContent-Type: text/plain\r\n\r\n"
        + GUIDE + f"\r\n--{boundary}--\r\n").encode()
file = call("POST", "/api/v1/files/?process=true&process_in_background=false", admin, raw=form,
            content_type=f"multipart/form-data; boundary={boundary}")
everyone = [{"principal_type": "user", "principal_id": "*", "permission": "read"}]
knowledge = call("POST", "/api/v1/knowledge/create", admin, {"name": "Student guide", "description": "University documentation",
                                                             "access_grants": everyone})
for _ in range(30):
    try:
        call("POST", f"/api/v1/knowledge/{knowledge['id']}/file/add", admin, {"file_id": file["id"]})
        break
    except SystemExit:
        time.sleep(1)
item = {"id": knowledge["id"], "name": knowledge["name"], "type": "collection", "description": knowledge["description"]}
# The connection's model itself, readable by users, so models built on it can run for them
call("POST", "/api/v1/models/create", admin, {"id": "fake-eve", "base_model_id": None, "name": "Fake Eve", "params": {}, "meta": {},
                                             "access_grants": everyone, "is_active": True})

for model_id, name, calling in (("eve-legacy", "Eve Legacy", "legacy"), ("eve-native", "Eve Native", "native")):
    call("POST", "/api/v1/models/create", admin, {
        "id": model_id, "base_model_id": "fake-eve", "name": name, "params": {"function_calling": calling},
        "meta": {"knowledge": [item], "filterIds": ["knowledge_visuals"], "capabilities": {"citations": True}},
        "access_grants": everyone, "is_active": True})
call("POST", "/api/v1/auths/add", admin, {"name": "Eve Student", "email": "user@example.test", "password": PASSWORD, "role": "user"})
user = call("POST", "/api/v1/auths/signin", body={"email": "user@example.test", "password": PASSWORD})["token"]
print(json.dumps({"base": BASE, "admin": admin, "user": user, "knowledge": knowledge["id"]}))
