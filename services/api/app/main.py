import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

from app.agent.approval_bridge import rearm_pending
from app.api import router as api_router
from app.connectors.whatsapp import router as whatsapp_router
from app.gateway import router as gateway_router
from app.mcp.http import McpHttp

WEB_ROUTES = ("/", "/rep", "/trace", "/erp")


def mount_web(api: FastAPI, dist: Path) -> None:
    """Serve the built web app (apps/web/dist) from the API so one Cloud Run URL has both."""
    index = dist / "index.html"
    if not index.is_file():
        return
    for route in WEB_ROUTES:
        api.add_api_route(
            route,
            # Revalidate every visit: asset names change with each build, so a stale page
            # would point at files that no longer match what was deployed.
            lambda: FileResponse(index, headers={"Cache-Control": "no-cache"}),
            methods=["GET"],
            include_in_schema=False,
        )
    api.mount("/", StaticFiles(directory=dist), name="web")


mcp_http = McpHttp()
ops_http = McpHttp(
    tools_pack="ops_agent_text",
    token_env="OPS_MCP_TOKEN",
    session="mcp-ops",
    not_same_as="MCP_TOKEN",
)


@asynccontextmanager
async def lifespan(api: FastAPI) -> AsyncIterator[None]:
    async with mcp_http.lifespan(api), ops_http.lifespan(api):
        # Approvals outlive sessions and their timers live in this process: pick them up again.
        await rearm_pending(asyncio.get_running_loop())
        yield


app = FastAPI(title="VaaniFlow API", lifespan=lifespan)
# Read-only MCP: /mcp (catalog reads, MCP_TOKEN) and /mcp/ops (the owner's reads for the Ops
# agent, OPS_MCP_TOKEN). Each is off (404) unless its token is set. Before the web mount at "/".
app.router.routes.append(Route("/mcp", mcp_http))
app.router.routes.append(Route("/mcp/ops", ops_http))
app.include_router(api_router)
app.include_router(whatsapp_router)
app.include_router(gateway_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


mount_web(app, Path(os.getenv("WEB_DIST") or Path(__file__).resolve().parents[3] / "apps/web/dist"))
