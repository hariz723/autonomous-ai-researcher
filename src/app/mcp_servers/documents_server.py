"""MCP server exposing HMAC-token-gated PDF reading (research-documents-mcp)."""

import argparse
import base64
import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path
from typing import Any

import pymupdf
from mcp.server.fastmcp import FastMCP
from starlette.types import ASGIApp

from app.core.config import Settings, get_settings
from app.mcp_servers.external_server import _InternalBearerMiddleware
from app.tools.contracts import (
    ToolExecutionError,
    ToolResult,
    execute_with_retry_and_telemetry,
)
from app.tools.sanitizer import sanitize_untrusted_text, wrap_untrusted_source

_MAX_PAGES_PER_CALL = 20


def mint_document_access_token(
    *,
    document_id: uuid.UUID,
    workspace_id: uuid.UUID,
    storage_key: str,
    secret: str,
    ttl_seconds: int = 300,
) -> str:
    """Create an HMAC-SHA256 short-lived scoped document access token."""
    payload = {
        "doc_id": str(document_id),
        "ws_id": str(workspace_id),
        "storage_key": storage_key,
        "exp": int(time.time()) + ttl_seconds,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).decode("ascii").rstrip("=")
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_document_access_token(
    token: str,
    *,
    secret: str,
    expected_document_id: str | None = None,
    expected_workspace_id: str | None = None,
) -> dict[str, Any]:
    """Verify HMAC signature, expiration, and document binding."""
    if not token or "." not in token:
        raise ToolExecutionError("PERMISSION_DENIED", "Malformed or missing document access token.")
    payload_b64, provided_sig = token.split(".", 1)
    expected_sig = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise ToolExecutionError("PERMISSION_DENIED", "Invalid document access token signature.")

    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        payload: dict[str, Any] = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except Exception as exc:
        raise ToolExecutionError("PERMISSION_DENIED", "Corrupt document token payload.") from exc

    if int(payload.get("exp", 0)) < int(time.time()):
        raise ToolExecutionError("PERMISSION_DENIED", "Document access token expired.")
    if expected_document_id and str(payload.get("doc_id")) != expected_document_id:
        raise ToolExecutionError("PERMISSION_DENIED", "Token document_id mismatch.")
    if expected_workspace_id and str(payload.get("ws_id")) != expected_workspace_id:
        raise ToolExecutionError("PERMISSION_DENIED", "Token workspace_id mismatch.")
    storage_key = str(payload.get("storage_key", "")).strip()
    if not storage_key or ".." in Path(storage_key).parts:
        raise ToolExecutionError("PERMISSION_DENIED", "Invalid document storage key in token.")
    return payload


class DocumentReaderService:
    """Safely extracts bounded sanitized PDF page ranges using HMAC token authorization."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._storage_root = Path(self._settings.local_storage_dir).resolve()

    async def read_pdf_content(
        self,
        *,
        document_id: str,
        start_page: int = 1,
        end_page: int = 5,
        access_token: str = "",
    ) -> ToolResult:
        """Read bounded 1-indexed PDF pages resolved solely from signed access_token."""

        async def _op() -> ToolResult:
            if start_page < 1 or end_page < start_page:
                raise ToolExecutionError(
                    "VALIDATION_ERROR",
                    "Invalid page range: require 1 <= start_page <= end_page.",
                )
            if (end_page - start_page + 1) > _MAX_PAGES_PER_CALL:
                raise ToolExecutionError(
                    "VALIDATION_ERROR",
                    f"Maximum {_MAX_PAGES_PER_CALL} pages allowed per call.",
                )

            claims = verify_document_access_token(
                access_token,
                secret=self._settings.mcp_doc_token_secret.get_secret_value(),
                expected_document_id=document_id,
            )
            storage_key = str(claims["storage_key"])
            target = (self._storage_root / storage_key).resolve()
            if not target.is_relative_to(self._storage_root):
                raise ToolExecutionError("PERMISSION_DENIED", "Document path outside storage root.")
            if not target.is_file():
                raise ToolExecutionError("NOT_FOUND", f"Document artifact {document_id} not found.")

            pages_out: list[dict[str, Any]] = []
            citations: list[dict[str, Any]] = []
            with pymupdf.open(str(target)) as doc:  # type: ignore[no-untyped-call]
                total_pages = len(doc)
                if start_page > total_pages:
                    raise ToolExecutionError(
                        "VALIDATION_ERROR",
                        f"start_page={start_page} exceeds document page_count={total_pages}.",
                    )
                actual_end = min(end_page, total_pages)
                for p_num in range(start_page, actual_end + 1):
                    raw_text = str(doc[p_num - 1].get_text("text"))
                    cleaned = sanitize_untrusted_text(
                        raw_text,
                        is_html=False,
                        max_chars=12000,
                        origin=f"document:{document_id}:page:{p_num}",
                    )
                    cit_id = f"DOC-{document_id[:8]}-P{p_num}"
                    fenced = wrap_untrusted_source(
                        cleaned.text,
                        citation_id=cit_id,
                        origin=f"document:{document_id}:page:{p_num}",
                    )
                    pages_out.append(
                        {
                            "page_number": p_num,
                            "text": cleaned.text,
                            "fenced_text": fenced,
                            "injection_signals_detected": cleaned.injection_signals_detected,
                        }
                    )
                    citations.append(
                        {
                            "citation_id": cit_id,
                            "source_type": "document",
                            "source_ref": document_id,
                            "title": target.name,
                            "excerpt": cleaned.text[:500],
                            "location": f"page {p_num}",
                        }
                    )

            return ToolResult(
                ok=True,
                tool_name="read_pdf_content",
                data={
                    "document_id": document_id,
                    "total_pages": total_pages,
                    "start_page": start_page,
                    "end_page": actual_end,
                    "pages": pages_out,
                },
                untrusted_content=True,
                citations=citations,
            )

        return await execute_with_retry_and_telemetry(
            tool_name="read_pdf_content",
            transport="mcp_streamable_http",
            timeout_seconds=20.0,
            max_retries=0,
            args={
                "document_id": document_id,
                "start_page": start_page,
                "end_page": end_page,
                "access_token": "[REDACTED]",
            },
            operation=_op,
        )


def create_documents_mcp_server(settings: Settings | None = None) -> FastMCP:
    """Create the research-documents-mcp FastMCP server instance."""
    resolved = settings or get_settings()
    service = DocumentReaderService(resolved)
    mcp = FastMCP(
        "research-documents-mcp",
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
    )

    @mcp.tool()
    async def read_pdf_content(
        document_id: str,
        start_page: int = 1,
        end_page: int = 5,
        access_token: str = "",
    ) -> dict[str, Any]:
        """Read bounded page range from an authorized PDF artifact via signed token."""
        result = await service.read_pdf_content(
            document_id=document_id,
            start_page=start_page,
            end_page=end_page,
            access_token=access_token,
        )
        return result.model_dump(mode="json")

    @mcp.resource("document://{document_id}/summary")
    def document_resource_info(document_id: str) -> str:
        """Return safe usage metadata for accessing a document resource."""
        return json.dumps(
            {
                "document_id": document_id,
                "max_pages_per_call": _MAX_PAGES_PER_CALL,
                "requires_hmac_token": True,
            }
        )

    return mcp


def create_authenticated_documents_asgi(settings: Settings | None = None) -> ASGIApp:
    """Build Starlette Streamable HTTP ASGI app protected by internal Bearer auth."""
    resolved = settings or get_settings()
    mcp = create_documents_mcp_server(resolved)
    starlette_app = mcp.streamable_http_app()
    starlette_app.add_middleware(
        _InternalBearerMiddleware,
        expected_token=resolved.mcp_internal_token.get_secret_value(),
    )
    return starlette_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run research-documents-mcp server.")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="streamable-http",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8102)
    args = parser.parse_args()
    settings = get_settings()
    mcp = create_documents_mcp_server(settings)
    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
