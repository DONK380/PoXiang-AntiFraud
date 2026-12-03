"""FastMCP 客户端桥接层（同步接口，供 Streamlit 调用）。

优先走真正的 MCP 协议：``fastmcp.Client`` 通过内存传输连接 ``mcp_server.mcp``，
完成 tools/list 与 tools/call；任何异常都降级为本地函数直连，并如实标注 transport，
保证「协议调用」与「可用性」两不误。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

try:
    from fastmcp import Client

    _CLIENT_AVAILABLE = True
    _CLIENT_ERROR = ""
except Exception as exc:  # pragma: no cover
    Client = None  # type: ignore[assignment]
    _CLIENT_AVAILABLE = False
    _CLIENT_ERROR = "{}: {}".format(type(exc).__name__, exc)

from modules.mcp import mcp_server

_TOOL_CACHE: Optional[List[Dict]] = None


def _run(coro):
    """在同步上下文里跑协程；若已有事件循环则退回独立线程。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


async def _alist_tools():
    async with Client(mcp_server.mcp) as client:
        return await client.list_tools()


async def _acall(name: str, arguments: Dict[str, Any]):
    async with Client(mcp_server.mcp) as client:
        return await client.call_tool(name, arguments)


def _normalize_result(raw: Any) -> Any:
    """把 CallToolResult 归一化成 Python 结构。"""
    data = getattr(raw, "data", None)
    if data is not None:
        return data
    content = getattr(raw, "content", None)
    if content:
        try:
            import json

            texts = [getattr(block, "text", "") for block in content]
            merged = "".join(t for t in texts if t)
            return json.loads(merged) if merged.strip().startswith(("{", "[")) else merged
        except Exception:
            return str(content)
    return None


def list_tools() -> List[Dict]:
    """tools/list：返回 MCP 服务端暴露的工具清单。"""
    global _TOOL_CACHE
    if _TOOL_CACHE is not None:
        return _TOOL_CACHE

    if _CLIENT_AVAILABLE:
        try:
            tools = _run(_alist_tools())
            catalog = []
            for tool in tools:
                schema = getattr(tool, "input_schema", None)
                if schema is None:
                    schema = getattr(tool, "inputSchema", None)
                catalog.append(
                    {
                        "name": getattr(tool, "name", ""),
                        "description": (getattr(tool, "description", "") or "")[:120],
                        "schema": schema,
                    }
                )
            if catalog:
                _TOOL_CACHE = catalog
                return catalog
        except Exception:
            pass

    _TOOL_CACHE = mcp_server.tool_catalog()
    return _TOOL_CACHE


def call_tool(name: str, arguments: Dict[str, Any]) -> Dict:
    """tools/call：返回 {ok, status, result, error, elapsed_ms, transport}。"""
    started = time.time()

    if _CLIENT_AVAILABLE:
        try:
            raw = _run(_acall(name, arguments))
            result = _normalize_result(raw)
            is_error = bool(getattr(raw, "is_error", False))
            elapsed = int((time.time() - started) * 1000)
            return {
                "ok": not is_error,
                "status": 500 if is_error else 200,
                "result": result,
                "error": "" if not is_error else "工具返回 is_error=True",
                "elapsed_ms": elapsed,
                "transport": "mcp",
                "tool": name,
            }
        except Exception as exc:
            error = "{}: {}".format(type(exc).__name__, exc)
    else:
        error = "fastmcp 客户端不可用：" + _CLIENT_ERROR

    # 降级：本地直连
    func = mcp_server.TOOL_FUNCS.get(name)
    if func is None:
        return {
            "ok": False,
            "status": 404,
            "result": None,
            "error": "未知工具：{}".format(name),
            "elapsed_ms": int((time.time() - started) * 1000),
            "transport": "direct",
            "tool": name,
        }
    try:
        result = func(**arguments)
        ok = bool(result.get("ok", True)) if isinstance(result, dict) else True
        return {
            "ok": ok,
            "status": 200 if ok else 500,
            "result": result,
            "error": "" if ok else str((result or {}).get("error", "")),
            "elapsed_ms": int((time.time() - started) * 1000),
            "transport": "direct",
            "tool": name,
            "degraded_reason": error,
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": 500,
            "result": None,
            "error": "{}: {}".format(type(exc).__name__, exc),
            "elapsed_ms": int((time.time() - started) * 1000),
            "transport": "direct",
            "tool": name,
        }
