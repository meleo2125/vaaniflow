import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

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
            route, lambda: FileResponse(index), methods=["GET"], include_in_schema=False
        )
    api.mount("/", StaticFiles(directory=dist), name="web")


mcp_http = McpHttp()
app = FastAPI(title="VaaniFlow API", lifespan=mcp_http.lifespan)
# Read-only MCP for the Ops agent. Off (404) unless MCP_TOKEN is set. Before the web mount at "/".
app.router.routes.append(Route("/mcp", mcp_http))
app.include_router(api_router)
app.include_router(whatsapp_router)
app.include_router(gateway_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


mount_web(app, Path(os.getenv("WEB_DIST") or Path(__file__).resolve().parents[3] / "apps/web/dist"))
