"""Read-only MCP over HTTP for a client with no rep present (the Ops agent, Claude Desktop).

Off unless MCP_TOKEN is set. The bearer token is its own credential: the rep's DEMO_TOKEN and the
owner's OWNER_TOKEN do not open it. It serves `pack.http_tools` and nothing else, from an engine
that has no Firestore client, so nothing reachable here can write."""

import logging
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from hmac import compare_digest

from fastapi import FastAPI
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import PlainTextResponse
from starlette.types import Receive, Scope, Send

from app.connectors.firestore import FirestoreConnector
from app.engine.drafts import OrderEngine
from app.engine.trace import TraceWriter
from app.mcp.server import build_read_server
from app.packs import load_pack
from app.tokens import env_token

logger = logging.getLogger(__name__)
PACK = "distributor_orders"
ROUTE = 4
SESSION = "mcp-http"


def default_engine(traces: TraceWriter | None = None, session: str = SESSION) -> OrderEngine:
    """An engine for reads: the ERP connector and the pack, no Firestore client, no rep."""
    project = os.getenv("GCP_PROJECT_ID") or "demo-no-project"
    return OrderEngine(
        FirestoreConnector(project),
        load_pack(PACK),
        session_id=session,
        draft_id=f"DR-{session}",
        route=ROUTE,
        emit_trace=(traces or TraceWriter()).emit,
    )


def _token_ok(scope: Scope, expected: str) -> bool:
    for name, value in scope["headers"]:
        if name == b"authorization":
            scheme, _, token = value.decode("latin-1").partition(" ")
            return scheme.lower() == "bearer" and compare_digest(token.encode(), expected.encode())
    return False


class McpHttp:
    """ASGI app for POST /mcp. Stateless JSON responses: each call stands alone."""

    def __init__(
        self,
        make_engine: Callable[[TraceWriter], OrderEngine] | None = None,
        *,
        tools_pack: str = PACK,
        token_env: str = "MCP_TOKEN",
        session: str = SESSION,
        not_same_as: str | None = None,
    ) -> None:
        """`tools_pack` names the pack whose `http_tools` are served; the engine always reads the
        distributor's records. `token_env` names the variable holding this route's bearer token."""
        self._make_engine = make_engine or (lambda traces: default_engine(traces, session))
        self._not_same_as = not_same_as
        self._tools_pack = tools_pack
        self._token_env = token_env
        self._manager: StreamableHTTPSessionManager | None = None

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        if not env_token(self._token_env):
            yield
            return
        if self._not_same_as and env_token(self._not_same_as) == env_token(self._token_env):
            # One credential must not open both routes.
            logger.error(
                "%s equals %s: the route stays closed (404)", self._token_env, self._not_same_as
            )
            yield
            return
        traces = TraceWriter()
        try:
            engine = self._make_engine(traces)
            manager = StreamableHTTPSessionManager(
                build_read_server(engine, load_pack(self._tools_pack)),
                json_response=True,
                stateless=True,
                # The bearer token is the protection; a public host name is expected here.
                security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
            )
        except Exception:
            # A broken read endpoint must not stop the rep's app from booting. It stays closed.
            logger.exception("The MCP endpoint could not start and stays closed (404)")
            traces.close()
            yield
            return
        self._manager = manager
        try:
            async with manager.run():
                yield
        finally:
            self._manager = None
            traces.close()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        expected = env_token(self._token_env)
        manager = self._manager
        if scope["type"] != "http" or not expected or manager is None:
            await PlainTextResponse("Not found", status_code=404)(scope, receive, send)
        elif not _token_ok(scope, expected):
            await PlainTextResponse(
                "Unauthorized", status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )(scope, receive, send)
        elif scope["method"] != "POST":
            # Stateless JSON mode needs only POST; a GET would hold an event stream open.
            await PlainTextResponse(
                "Method not allowed", status_code=405, headers={"Allow": "POST"}
            )(scope, receive, send)
        else:
            await manager.handle_request(scope, receive, send)
