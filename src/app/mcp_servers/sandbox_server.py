"""Isolated stdio MCP server for quantitative Python execution (python-sandbox-mcp)."""

import argparse
import ast
import asyncio
import json
import sys
from typing import Any

from mcp.server.fastmcp import FastMCP

from app.core.config import Settings, get_settings
from app.tools.contracts import (
    ToolErrorInfo,
    ToolResult,
    execute_with_retry_and_telemetry,
)

ALLOWED_SANDBOX_MODULES = frozenset(
    {
        "collections",
        "datetime",
        "decimal",
        "functools",
        "itertools",
        "json",
        "math",
        "re",
        "statistics",
    }
)
_BANNED_CALL_NAMES = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "dir",
        "eval",
        "exec",
        "getattr",
        "globals",
        "input",
        "locals",
        "open",
        "setattr",
        "vars",
    }
)
_BANNED_IDENTIFIERS = frozenset(
    {
        "__builtins__",
        "__class__",
        "__code__",
        "__dict__",
        "__globals__",
        "__import__",
        "__mro__",
        "__subclasses__",
    }
)
_MAX_CODE_CHARS = 16_000
_MAX_DATASET_CHARS = 250_000
_MAX_STDOUT_BYTES = 32_768

_RUNNER_BOOTSTRAP = """
import collections
import datetime
import decimal
import functools
import io
import itertools
import json
import math
import re
import resource
import statistics
import sys

payload = json.loads(sys.stdin.read())
code = payload["code"]
dataset = payload["dataset"]
mem_bytes = int(payload["mem_bytes"])
cpu_seconds = int(payload["cpu_seconds"])

for limit_const, target_val in (
    (resource.RLIMIT_AS, mem_bytes),
    (resource.RLIMIT_CPU, cpu_seconds),
    (resource.RLIMIT_NOFILE, 32),
):
    try:
        soft, hard = resource.getrlimit(limit_const)
        clamped = target_val if hard == resource.RLIM_INFINITY else min(target_val, hard)
        resource.setrlimit(limit_const, (clamped, hard))
    except (ValueError, OSError):
        pass

allowed_modules = {
    "collections": collections,
    "datetime": datetime,
    "decimal": decimal,
    "functools": functools,
    "itertools": itertools,
    "json": json,
    "math": math,
    "re": re,
    "statistics": statistics,
}

def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if root not in allowed_modules:
        raise ImportError(f"Module {name!r} is disallowed in sandbox.")
    return allowed_modules[root]

safe_builtins = {
    "__import__": safe_import,
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "float": float,
    "int": int,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "pow": pow,
    "print": print,
    "range": range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
}

stdout_buf = io.StringIO()
old_stdout = sys.stdout
sys.stdout = stdout_buf
env_globals = {
    "__builtins__": safe_builtins,
    "dataset": dataset,
    "result": None,
}
try:
    exec(compile(code, "<sandbox>", "exec"), env_globals, env_globals)
    out_text = stdout_buf.getvalue()[:32768]
    payload_ok = {"ok": True, "stdout": out_text, "result": env_globals.get("result")}
    print(json.dumps(payload_ok, default=str), file=old_stdout)
except Exception as exc:
    out_text = stdout_buf.getvalue()[:32768]
    payload_err = {"ok": False, "stdout": out_text, "error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(payload_err), file=old_stdout)
"""


def validate_sandbox_ast(code: str) -> str | None:
    """Return an error reason if AST violates sandbox import/builtin/dunder rules, else None."""
    if not code.strip():
        return "Python code snippet cannot be empty."
    if len(code) > _MAX_CODE_CHARS:
        return f"Code exceeds maximum length of {_MAX_CODE_CHARS} characters."

    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        return f"SyntaxError at line {exc.lineno}: {exc.msg}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in ALLOWED_SANDBOX_MODULES:
                    return f"Disallowed import '{alias.name}'."
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0 or not node.module:
                return "Relative or empty imports are disallowed."
            root = node.module.split(".")[0]
            if root not in ALLOWED_SANDBOX_MODULES:
                return f"Disallowed import from '{node.module}'."
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                return f"Dunder attribute access '{node.attr}' is forbidden in sandbox."
        elif isinstance(node, ast.Name):
            if node.id in _BANNED_IDENTIFIERS:
                return f"Forbidden identifier '{node.id}'."
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _BANNED_CALL_NAMES
        ):
            return f"Forbidden builtin call '{node.func.id}()'."

    return None


async def execute_python_in_sandbox(
    code: str,
    dataset_json: str = "{}",
    *,
    timeout_seconds: int = 15,
    memory_mb: int = 512,
    cpu_seconds: int = 10,
) -> ToolResult:
    """Run AST-verified Python analysis in an ephemeral env={} resource-limited subprocess."""

    async def _op() -> ToolResult:
        if len(dataset_json) > _MAX_DATASET_CHARS:
            return ToolResult(
                ok=False,
                tool_name="run_python_analysis",
                error=ToolErrorInfo(
                    code="VALIDATION_ERROR",
                    message=f"dataset_json exceeds {_MAX_DATASET_CHARS} characters.",
                ),
            )
        try:
            dataset_obj = json.loads(dataset_json)
        except json.JSONDecodeError as exc:
            return ToolResult(
                ok=False,
                tool_name="run_python_analysis",
                error=ToolErrorInfo(
                    code="VALIDATION_ERROR",
                    message=f"Invalid dataset_json: {exc}",
                ),
            )

        violation = validate_sandbox_ast(code)
        if violation is not None:
            return ToolResult(
                ok=False,
                tool_name="run_python_analysis",
                error=ToolErrorInfo(code="SANDBOX_VIOLATION", message=violation),
            )

        stdin_payload = json.dumps(
            {
                "code": code,
                "dataset": dataset_obj,
                "mem_bytes": memory_mb * 1024 * 1024,
                "cpu_seconds": cpu_seconds,
            }
        ).encode("utf-8")

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-c",
            _RUNNER_BOOTSTRAP,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={},
            start_new_session=True,
        )
        try:
            stdout_raw, stderr_raw = await asyncio.wait_for(
                proc.communicate(stdin_payload),
                timeout=float(timeout_seconds),
            )
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return ToolResult(
                ok=False,
                tool_name="run_python_analysis",
                error=ToolErrorInfo(
                    code="TIMEOUT",
                    message=f"Sandbox execution exceeded {timeout_seconds}s timeout.",
                    retryable=False,
                ),
            )

        stdout_text = stdout_raw[:_MAX_STDOUT_BYTES].decode("utf-8", errors="replace").strip()
        stderr_text = stderr_raw[:4096].decode("utf-8", errors="replace").strip()
        if not stdout_text:
            return ToolResult(
                ok=False,
                tool_name="run_python_analysis",
                error=ToolErrorInfo(
                    code="SANDBOX_VIOLATION",
                    message=stderr_text or f"Sandbox exited with code {proc.returncode}.",
                ),
            )

        try:
            parsed = json.loads(stdout_text.splitlines()[-1])
        except json.JSONDecodeError:
            return ToolResult(
                ok=False,
                tool_name="run_python_analysis",
                error=ToolErrorInfo(
                    code="SANDBOX_VIOLATION",
                    message=f"Malformed sandbox output: {stdout_text[:300]}",
                ),
            )

        if not parsed.get("ok"):
            return ToolResult(
                ok=False,
                tool_name="run_python_analysis",
                error=ToolErrorInfo(
                    code="SANDBOX_VIOLATION",
                    message=str(parsed.get("error", "Sandbox execution failed")),
                ),
                data={"stdout": str(parsed.get("stdout", ""))},
            )

        return ToolResult(
            ok=True,
            tool_name="run_python_analysis",
            data={
                "stdout": str(parsed.get("stdout", "")),
                "result": parsed.get("result"),
            },
        )

    return await execute_with_retry_and_telemetry(
        tool_name="run_python_analysis",
        transport="mcp_stdio",
        timeout_seconds=float(timeout_seconds + 2),
        max_retries=0,
        args={"code_chars": len(code), "dataset_chars": len(dataset_json)},
        operation=_op,
    )


def create_sandbox_mcp_server(settings: Settings | None = None) -> FastMCP:
    """Create the python-sandbox-mcp FastMCP server instance."""
    resolved = settings or get_settings()
    mcp = FastMCP("python-sandbox-mcp")

    @mcp.tool()
    async def run_python_analysis(code: str, dataset_json: str = "{}") -> dict[str, Any]:
        """Run isolated quantitative Python computations on JSON data in an ephemeral sandbox."""
        res = await execute_python_in_sandbox(
            code,
            dataset_json,
            timeout_seconds=resolved.python_sandbox_timeout_seconds,
            memory_mb=resolved.python_sandbox_memory_mb,
        )
        return res.model_dump(mode="json")

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Run python-sandbox-mcp server over stdio.")
    parser.add_argument("--transport", choices=["stdio"], default="stdio")
    _ = parser.parse_args()
    settings = get_settings()
    mcp = create_sandbox_mcp_server(settings)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
