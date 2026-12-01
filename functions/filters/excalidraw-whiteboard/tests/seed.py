"""Seed a throwaway Open WebUI for the whiteboard's browser tests.

    python tests/fake_model.py 9998 &
    python tests/seed.py http://127.0.0.1:8081 excalidraw_whiteboard.py > seed.json
    node tests/e2e.mjs seed.json [screenshot-folder]

Start Open WebUI with ENABLE_OPENAI_API=true and OPENAI_API_BASE_URL pointing at the fake model,
against an instance with no users yet. Never point it at an instance people use.
"""

import json
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/")
SOURCE = sys.argv[2]
PASSWORD = "whiteboard-test-password"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
PUBLIC = [{"principal_type": "user", "principal_id": "*", "permission": "read"}]


def call(method, path, token=None, body=None, ok_missing=False):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    if data:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with OPENER.open(request, timeout=60) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        if ok_missing and error.code in (400, 404):
            return None
        raise SystemExit(f"{method} {path}: HTTP {error.code} {error.read()[:300]!r}")


admin = call("POST", "/api/v1/auths/signup", body={"name": "Test Admin", "email": "admin@example.test", "password": PASSWORD})
token = admin["token"]
call("POST", "/api/v1/functions/create", token, {"id": "excalidraw_whiteboard", "name": "Excalidraw Whiteboard",
                                                  "content": open(SOURCE, encoding="utf-8").read(), "meta": {"description": "Whiteboard"}})
call("POST", "/api/v1/functions/id/excalidraw_whiteboard/toggle", token)
call("POST", "/api/v1/functions/id/excalidraw_whiteboard/toggle/global", token)

for _ in range(60):  # the function installs its tool in the background
    if call("GET", "/api/v1/tools/id/excalidraw_whiteboard", token, ok_missing=True):
        break
    time.sleep(0.5)
else:
    raise SystemExit("the companion tool was not installed")

call("POST", "/api/v1/models/create", token, {"id": "fake-draw", "base_model_id": None, "name": "fake-draw", "meta": {},
                                              "params": {}, "access_grants": PUBLIC, "is_active": True})
call("POST", "/api/v1/models/create", token, {
    "id": "fake-draw-agent", "base_model_id": "fake-draw", "name": "Draw agent",
    "meta": {"toolIds": ["excalidraw_whiteboard"], "capabilities": {"builtin_tools": False}},
    "params": {"function_calling": "native"}, "access_grants": PUBLIC, "is_active": True,
})

users = {}
for key, name, email in (("owner", "Owner User", "owner@example.test"), ("outsider", "Other User", "outsider@example.test")):
    call("POST", "/api/v1/auths/add", token, {"name": name, "email": email, "password": PASSWORD, "role": "user"})
    signed = call("POST", "/api/v1/auths/signin", body={"email": email, "password": PASSWORD})
    users[key] = {"token": signed["token"], "id": signed["id"]}

json.dump({"base": BASE, "admin": {"token": token, "id": admin["id"]}, **users}, sys.stdout)
