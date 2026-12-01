"""One rep session's in-process MCP connection: the gateway is the MCP client."""

from collections.abc import Callable
from contextlib import AsyncExitStack

from google.genai import types
from mcp import Client
from mcp.shared.exceptions import MCPError

from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.mcp.server import Gate, build_server, failure


class McpToolHost:
    """Runs the model's tool calls through the pack's MCP server for one session.

    The gateway supplies the trusted context: `evidence()` is the rep's current turn and `gate`
    decides each gated call. Neither can be reached by anything the model sends.
    """

    def __init__(
        self,
        engine: OrderEngine,
        *,
        gate: Gate,
        evidence: Callable[[], SpeechEvidence],
    ) -> None:
        self._server = build_server(engine, engine.pack, gate=gate, evidence=evidence)
        self._stack: AsyncExitStack | None = None
        self._client: Client | None = None

    async def start(self) -> None:
        """Open the connection. Call `stop` from the same task."""
        stack = AsyncExitStack()
        self._client = await stack.enter_async_context(Client(self._server))
        self._stack = stack

    async def stop(self) -> None:
        if self._stack is not None:
            stack, self._stack, self._client = self._stack, None, None
            await stack.aclose()

    async def call(self, call: types.FunctionCall) -> dict[str, object]:
        """The tool's result in the shape every gateway already handles."""
        unavailable = failure("INVALID_STATE", "This tool or its arguments are unavailable.")
        if self._client is None:
            return unavailable
        try:
            result = await self._client.call_tool(call.name or "", dict(call.args or {}))
        except MCPError:
            return unavailable
        if result.is_error or result.structured_content is None:
            return unavailable
        return dict(result.structured_content)
