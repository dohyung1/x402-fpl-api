"""Native HTTP entry point for the private MCPize Cloud Run service only."""

import logging
import os

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from mcp_server import mcp


async def ping(request):
    return PlainTextResponse("ok")


def create_app():
    # MCPize authenticates to the private origin via Cloud Run IAM. Its host
    # varies by revision. TrustedHostMiddleware handles the managed hostnames.
    app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        json_cancel_on_disconnect=True,
        transport_security=TransportSecuritySettings(
            validate_host=False,
            allowed_origins=["https://mcpize.com", "https://www.mcpize.com", "https://x402-fpl-api.mcpize.run"],
        ),
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["*.run.app", "x402-fpl-api.mcpize.run", "localhost", "127.0.0.1"],
    )
    app.routes.append(Route("/ping", ping, methods=["GET"]))
    return app


if __name__ == "__main__":
    # Keep local development loopback-only. Disable access logs and routine HTTP request logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    host = "0.0.0.0" if os.getenv("K_SERVICE") else "127.0.0.1"
    uvicorn.run(create_app(), host=host, port=int(os.environ.get("PORT", "8080")), access_log=False)
