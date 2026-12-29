"""Single-worker Railway transport. No wallet, file writing, or desktop setup endpoints."""

import logging
import os
import re
import time
from collections import deque

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from app import fpl_client
from mcp_server import mcp


def create_app():
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").lower()
    token = os.getenv("OPENAI_APPS_CHALLENGE", "")
    if domain and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}\.up\.railway\.app", domain):
        raise ValueError("Expected a Railway-generated hostname")
    if token and not re.fullmatch(r"[!-~]{1,2048}", token):
        raise ValueError("Challenge must be one printable token")
    host = domain or "localhost"
    allowed = [domain, domain + ":443"] if domain else ["127.0.0.1:*", "localhost:*"]
    controls = TransportSecuritySettings(
        allowed_hosts=allowed, allowed_origins=["https://" + host, "https://chatgpt.com"]
    )
    api = mcp.streamable_http_app(
        host=host, transport_security=controls, stateless_http=True, json_response=True, max_request_body_size=65536
    )
    recent = deque()
    enabled = os.getenv("FPL_PUBLIC_MCP") == "1"
    active = 0

    async def health(request):
        return PlainTextResponse("ok")

    async def challenge(request):
        return PlainTextResponse(
            token if token else "Not found", status_code=200 if token else 404, headers={"Cache-Control": "no-store"}
        )

    api.add_route("/health", health, methods=["GET"])
    api.add_route("/.well-known/openai-apps-challenge", challenge, methods=["GET"])

    async def gateway(scope, receive, send):
        nonlocal active
        if scope["type"] != "http" or scope["path"] == "/health":
            return await api(scope, receive, send)
        request = Request(scope)
        if domain and request.headers.get("host", "").lower() not in allowed:
            return await PlainTextResponse("Unexpected host", 400)(scope, receive, send)
        if scope["path"] != "/mcp":
            return await api(scope, receive, send)
        if not enabled:
            return await PlainTextResponse("MCP not enabled", 503)(scope, receive, send)
        now = time.monotonic()
        while recent and recent[0] <= now - 60:
            recent.popleft()
        # Global, process-local limits keep memory bounded without recording visitor IDs.
        if len(recent) >= 120 or active >= 6:
            return await PlainTextResponse("Retry later", 429, headers={"Retry-After": "10"})(scope, receive, send)
        recent.append(now)
        active += 1
        try:
            return await api(scope, receive, send)
        finally:
            active -= 1
            if len(fpl_client._cache) > 256:
                fpl_client._cache.clear()

    return gateway


if __name__ == "__main__":
    for name in ("httpx", "httpx2", "app.fpl_client"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    uvicorn.run(
        create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "8080")), access_log=False, proxy_headers=False
    )
