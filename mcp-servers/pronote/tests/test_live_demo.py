"""Every tool, for every role, against Index Éducation's public demo Pronote.

Opt-in, it needs the network:  PRONOTE_LIVE=1 pytest tests/test_live_demo.py
The demo does not issue mobile tokens, so this covers password login and the tools; the QR-code
path is covered offline in test_oauth_flow.py.
"""

import os

import pytest

from oauth_client import authorize, call_tool, discover_and_register, exchange, login, rpc

pytestmark = [pytest.mark.anyio,
              pytest.mark.skipif(not os.environ.get("PRONOTE_LIVE"), reason="set PRONOTE_LIVE=1")]
EXPECTED = {"eleve": 12, "parent": 12, "professeur": 4, "viescolaire": 5}  # read tools per role


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.parametrize("space", list(EXPECTED))
async def test_every_tool_on_the_demo(http, space):
    ctx = await discover_and_register(http)
    url, verifier, state = await authorize(http, ctx)
    r = await login(http, url, {"method": "password", "space": space,
                                "username": "demonstration", "password": "pronotevs"})
    assert r.status_code == 303, r.text
    token = (await exchange(http, ctx, r.headers["location"], verifier, state))["access_token"]
    names = [t["name"] for t in (await rpc(http, token, "tools/list")).json()["result"]["tools"]]
    names = [n for n in names if n != "pronote_disconnect"]
    assert len(names) == EXPECTED[space], names
    discussion = None
    for name in names:
        args = {"pronote_class_students": {"class_name": "3A"}}.get(name, {})
        if name == "pronote_read_discussion":
            if not discussion:
                continue
            args = {"discussion_id": discussion}
        out = await call_tool(http, token, name, args)
        assert "error" not in out, (name, out)
        if name == "pronote_discussions" and out["discussions"]:
            discussion = out["discussions"][0]["id"]
