import pytest
from starlette.testclient import TestClient

import railway_server

HOST = "demo.up.railway.app"
CHALLENGE = "/.well-known/openai-apps-challenge"
HEADERS = {"accept": "application/json, text/event-stream"}
BODY = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", HOST)
    monkeypatch.delenv("FPL_PUBLIC_MCP", raising=False)
    monkeypatch.delenv("OPENAI_APPS_CHALLENGE", raising=False)
    return monkeypatch


def test_default_closed(env):
    with TestClient(railway_server.create_app(), base_url="https://" + HOST) as c:
        assert c.get("/health", headers={"host": "healthcheck.railway.app"}).text == "ok"
        assert c.get(CHALLENGE).status_code == 404
        assert c.post("/mcp").status_code == 503
        assert c.get("/docs").status_code == 404


def test_token_and_protocol(env):
    env.setenv("OPENAI_APPS_CHALLENGE", "sample456-test")
    env.setenv("FPL_PUBLIC_MCP", "1")
    with TestClient(railway_server.create_app(), base_url="https://" + HOST) as c:
        r = c.get(CHALLENGE)
        assert r.content == b"sample456-test" and r.headers["content-type"].startswith("text/plain")
        assert c.get(CHALLENGE, headers={"host": "other.test"}).status_code == 400
        assert c.post("/mcp", json=BODY, headers={**HEADERS, "origin": "https://other.test"}).status_code == 403
        r = c.post("/mcp", json=BODY, headers=HEADERS)
        tools = r.json()["result"]["tools"]
        assert len(tools) == 19 and all(t["annotations"]["readOnlyHint"] for t in tools)
        assert (
            c.post("/mcp", content="x" * 70000, headers={**HEADERS, "content-type": "application/json"}).status_code
            == 413
        )


def test_bad_host(env):
    env.setenv("RAILWAY_PUBLIC_DOMAIN", "other.test")
    with pytest.raises(ValueError):
        railway_server.create_app()
