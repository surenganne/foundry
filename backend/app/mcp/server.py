"""Stateless MCP JSON-RPC dispatch (what the SDK's McpServer + Streamable HTTP transport do for legacy).

`handle_message(ctx, message)` returns the JSON-RPC response object, or None for a notification. Supported methods:
initialize, ping, tools/list, tools/call. Anything else is -32601. Tool errors are results with `isError: true`
(`MCP error <code>: <text>` for protocol-level problems, as the SDK words them).
"""

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext
from app.core.errors import ApiError
from app.mcp.access import McpToolError, authorize
from app.mcp.permissions import is_registered
from app.mcp.presence import emit_for_call, log_call
from app.mcp.validate import normalize_arguments, validate_arguments

SERVER_INFO = {"name": "foundry", "version": "1.0.0"}
SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05", "2024-10-07")
CATALOG: list[dict[str, Any]] = json.loads((Path(__file__).parent / "catalog.json").read_text())
_BY_NAME = {t["name"]: t for t in CATALOG}


@dataclass
class McpContext:
    session: AsyncSession
    auth: AgentAuthContext
    project_uuids: list[str] | None = None


Handler = Callable[[McpContext, dict[str, Any]], Awaitable[Any]]
HANDLERS: dict[str, Handler] = {}


def tool(name: str) -> Callable[[Handler], Handler]:
    """Register the implementation of a catalog tool (the schema and description come from catalog.json)."""

    def register(fn: Handler) -> Handler:
        if name not in _BY_NAME:
            raise KeyError(f"{name} is not in the MCP catalog")
        HANDLERS[name] = fn
        return fn

    return register


def list_tools(permissions: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in CATALOG:
        if not is_registered(t["name"], permissions):
            continue
        entry: dict[str, Any] = {"name": t["name"], "description": t["description"], "inputSchema": t["inputSchema"]}
        if t.get("annotations"):
            entry["annotations"] = t["annotations"]
        if t.get("_meta"):
            entry["_meta"] = t["_meta"]
        entry["execution"] = {"taskSupport": "forbidden"}
        out.append(entry)
    return out


def text_result(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, indent=2, ensure_ascii=False)
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if is_error:
        result["isError"] = True
    return result


def _protocol_error_result(message: str) -> dict[str, Any]:
    return text_result(f"MCP error -32602: {message}", is_error=True)


async def _call_tool(ctx: McpContext, params: dict[str, Any]) -> dict[str, Any]:
    started = time.monotonic()
    result = await _dispatch_tool(ctx, params)
    name = params.get("name")
    if isinstance(name, str) and name in _BY_NAME and isinstance(params.get("arguments"), dict | None):
        log_call(name, params.get("arguments") or {}, ctx.auth, started, result)
    return result


async def _dispatch_tool(ctx: McpContext, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or name not in _BY_NAME or not is_registered(name, ctx.auth.permissions):
        return _protocol_error_result(f"Tool {name} not found")
    arguments = params.get("arguments")
    issues = validate_arguments(_BY_NAME[name]["inputSchema"], arguments)
    if issues:
        return _protocol_error_result(
            f"Input validation error: Invalid arguments for tool {name}: " + "\n".join(issues)
        )
    handler = HANDLERS.get(name)
    args = normalize_arguments(_BY_NAME[name]["inputSchema"], arguments if arguments is not None else {})
    try:
        authorized = await authorize(ctx.session, name, args, ctx.auth)
    except (McpToolError, ApiError) as exc:
        return text_result(exc.message if isinstance(exc, ApiError) else str(exc), is_error=True)
    emit_for_call(name, args, authorized, ctx.auth)
    if handler is None:
        return text_result({"error": f"Tool {name} is not available on this backend yet"}, is_error=True)
    try:
        result = await handler(ctx, args)
    except McpToolError as exc:
        return text_result(str(exc), is_error=True)
    except ApiError as exc:
        return text_result(exc.message, is_error=True)
    except Exception as exc:  # legacy tools surface failures as an error result, never as a transport failure
        return text_result({"error": str(exc) or exc.__class__.__name__}, is_error=True)
    if isinstance(result, dict) and isinstance(result.get("content"), list):
        return result
    return text_result(result)


async def handle_message(ctx: McpContext, message: dict[str, Any]) -> dict[str, Any] | None:
    mid = message.get("id")
    method = message.get("method")
    params = message.get("params") or {}
    if mid is None:  # notification
        return None

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return ok(
            {"protocolVersion": version, "capabilities": {"tools": {"listChanged": True}}, "serverInfo": SERVER_INFO}
        )
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": list_tools(ctx.auth.permissions)})
    if method == "tools/call":
        return ok(await _call_tool(ctx, params))
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}
