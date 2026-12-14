"""MCPClientGateway bridging CrewAI agents and FastMCP servers over stdio/Streamable HTTP."""

import json
import os
import sys
from typing import Any, Literal

from crewai_tools import MCPServerAdapter
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

from app.core.config import Settings, get_settings
from app.tools.contracts import ToolErrorInfo, ToolResult


def _parse_mcp_call_result(tool_name: str, call_result: Any) -> ToolResult:
    """Decode FastMCP CallToolResult JSON/structured content into ToolResult."""
    structured = getattr(call_result, "structuredContent", None)
    if isinstance(structured, dict):
        if "ok" in structured and "tool_name" in structured:
            return ToolResult.model_validate(structured)
        return ToolResult(ok=True, tool_name=tool_name, data=structured)

    content_blocks = getattr(call_result, "content", None) or []
    for block in content_blocks:
        raw_text = getattr(block, "text", None)
        if not raw_text:
            continue
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            return ToolResult(
                ok=not bool(getattr(call_result, "isError", False)),
                tool_name=tool_name,
                data={"text": raw_text},
            )
        if isinstance(payload, dict) and "ok" in payload and "tool_name" in payload:
            return ToolResult.model_validate(payload)
        if isinstance(payload, (dict, list)):
            return ToolResult(
                ok=not bool(getattr(call_result, "isError", False)),
                tool_name=tool_name,
                data=payload,
            )

    if getattr(call_result, "isError", False):
        return ToolResult(
            ok=False,
            tool_name=tool_name,
            error=ToolErrorInfo(code="UPSTREAM_ERROR", message="MCP tool returned an error."),
        )
    return ToolResult(ok=True, tool_name=tool_name, data={})


class MCPClientGateway:
    """Manages authenticated Streamable HTTP and isolated stdio connections to MCP servers."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def stdio_params(self, module_name: str) -> StdioServerParameters:
        """Build StdioServerParameters launching a dedicated MCP server module."""
        env: dict[str, str] = {}
        for key in ("PATH", "PYTHONPATH", "VIRTUAL_ENV", "HOME"):
            val = os.environ.get(key)
            if val:
                env[key] = val
        return StdioServerParameters(
            command=sys.executable,
            args=["-m", module_name, "--transport", "stdio"],
            env=env,
        )

    def streamable_http_params(self, url: str) -> dict[str, Any]:
        """Build Streamable HTTP server parameters with internal Bearer auth header."""
        token = self._settings.mcp_internal_token.get_secret_value()
        return {
            "url": url,
            "transport": "streamable-http",
            "headers": {"Authorization": f"Bearer {token}"},
        }

    def open_crewai_tools(
        self,
        server_kind: Literal["external", "documents", "sandbox"],
        *tool_names: str,
    ) -> MCPServerAdapter:
        """Return a CrewAI MCPServerAdapter context manager filtered to allowed tools."""
        timeout_sec = max(5, int(self._settings.mcp_tool_timeout_seconds))
        if server_kind == "sandbox":
            params: StdioServerParameters | dict[str, Any] = self.stdio_params(
                "app.mcp_servers.sandbox_server"
            )
        elif server_kind == "external":
            params = self.streamable_http_params(self._settings.mcp_external_url)
        else:
            params = self.streamable_http_params(self._settings.mcp_documents_url)
        return MCPServerAdapter(params, *tool_names, connect_timeout=timeout_sec)

    async def call_stdio_tool(
        self,
        module_name: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> ToolResult:
        """Invoke an MCP tool over an ephemeral isolated stdio ClientSession."""
        params = self.stdio_params(module_name)
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
                await session.initialize()
                raw_res = await session.call_tool(tool_name, arguments=arguments)
                return _parse_mcp_call_result(tool_name, raw_res)

    async def call_http_tool(
        self,
        url: str,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        httpx_client_factory: Any | None = None,
    ) -> ToolResult:
        """Invoke an MCP tool over authenticated Streamable HTTP ClientSession."""
        token = self._settings.mcp_internal_token.get_secret_value()
        headers = {"Authorization": f"Bearer {token}"}
        kwargs: dict[str, Any] = {
            "url": url,
            "headers": headers,
            "timeout": self._settings.mcp_tool_timeout_seconds,
        }
        if httpx_client_factory is not None:
            kwargs["httpx_client_factory"] = httpx_client_factory

        async with (
            streamablehttp_client(**kwargs) as (read_stream, write_stream, _),
            ClientSession(read_stream, write_stream) as session,
        ):
                await session.initialize()
                raw_res = await session.call_tool(tool_name, arguments=arguments)
                return _parse_mcp_call_result(tool_name, raw_res)


__all__ = ["MCPClientGateway", "_parse_mcp_call_result"]
