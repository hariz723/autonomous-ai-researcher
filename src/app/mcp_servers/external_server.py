"""MCP server exposing SSRF-safe web search and URL extraction (research-external-mcp)."""

import argparse
import json
import re
import xml.etree.ElementTree as ET
from html import unescape
from typing import Any, Literal
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup
from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.core.config import Settings, get_settings
from app.tools.contracts import (
    ToolErrorInfo,
    ToolResult,
    execute_with_retry_and_telemetry,
)
from app.tools.safe_http import SafeHTTPClient
from app.tools.sanitizer import sanitize_untrusted_text, wrap_untrusted_source

SearchProvider = Literal["auto", "arxiv", "wikipedia", "duckduckgo", "searxng", "tavily", "serper"]

_WHITESPACE_RE = re.compile(r"\s+")


def _clean_snippet(raw: str, *, origin: str, max_chars: int = 800) -> str:
    stripped = sanitize_untrusted_text(
        raw,
        is_html=False,
        max_chars=max_chars,
        origin=origin,
    ).text
    return _WHITESPACE_RE.sub(" ", unescape(stripped)).strip()


class BearerAuthASGIWrapper:
    """Enforces Authorization: Bearer <token> for internal Streamable HTTP MCP endpoints."""

    def __init__(self, app: ASGIApp, expected_token: str) -> None:
        self._app = app
        self._expected_token = expected_token

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        auth_val = headers.get(b"authorization", b"").decode("latin-1")
        if auth_val != f"Bearer {self._expected_token}":
            resp = JSONResponse(
                {"error": "Unauthorized MCP client call"},
                status_code=401,
            )
            await resp(scope, receive, send)
            return
        await self._app(scope, receive, send)


class _InternalBearerMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, expected_token: str) -> None:
        super().__init__(app)
        self._expected_token = expected_token

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        if request.headers.get("authorization") != f"Bearer {self._expected_token}":
            return JSONResponse({"error": "Unauthorized MCP client call"}, status_code=401)
        return await call_next(request)


class ExternalResearchService:
    """Multi-provider search and SSRF-safe HTTP content extraction service."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        allow_private_test_urls: bool = False,
    ) -> None:
        self._settings = settings or get_settings()
        self._transport = transport
        _ = allow_private_test_urls
        self._safe_http = SafeHTTPClient(
            timeout_seconds=self._settings.web_fetch_timeout_seconds,
            max_bytes=self._settings.web_fetch_max_bytes,
            domain_allowlist=self._settings.external_domain_allowlist,
            domain_blocklist=self._settings.external_domain_blocklist,
            transport=transport,
        )

    def configured_providers(self) -> dict[str, bool]:
        """Return availability status of optional and zero-key search providers."""
        return {
            "tavily": self._settings.tavily_api_key is not None,
            "serper": self._settings.serper_api_key is not None,
            "searxng": bool(self._settings.searxng_url.strip()),
            "arxiv": True,
            "wikipedia": True,
            "duckduckgo": True,
        }

    async def web_search(
        self,
        *,
        query: str,
        max_results: int = 8,
        provider: SearchProvider = "auto",
    ) -> ToolResult:
        """Execute sanitized web search across configured or zero-key open providers."""
        cleaned_query = query.strip()
        if not cleaned_query or len(cleaned_query) > 500:
            return ToolResult(
                ok=False,
                tool_name="web_search",
                error=ToolErrorInfo(
                    code="VALIDATION_ERROR",
                    message="Query length must be between 1 and 500 characters.",
                ),
            )
        bounded_max = max(1, min(max_results, 20))

        async def _op() -> ToolResult:
            providers_to_try = self._resolve_provider_order(provider)
            collected: list[dict[str, Any]] = []
            seen_urls: set[str] = set()
            providers_used: list[str] = []

            async with httpx.AsyncClient(
                timeout=12.0,
                transport=self._transport,
                headers={"User-Agent": "AutonomousResearcher-MCP/0.1"},
            ) as client:
                for prov in providers_to_try:
                    if len(collected) >= bounded_max:
                        break
                    batch = await self._query_provider(
                        client,
                        provider=prov,
                        query=cleaned_query,
                        max_results=bounded_max - len(collected),
                    )
                    if batch:
                        providers_used.append(prov)
                    for item in batch:
                        url = item["url"]
                        if url in seen_urls:
                            continue
                        seen_urls.add(url)
                        collected.append(item)
                        if len(collected) >= bounded_max:
                            break

            citations = [
                {
                    "citation_id": f"WEB-{idx}",
                    "source_type": "web",
                    "source_ref": row["url"],
                    "title": row["title"],
                    "excerpt": row["snippet"],
                }
                for idx, row in enumerate(collected, start=1)
            ]
            return ToolResult(
                ok=True,
                tool_name="web_search",
                data={
                    "query": cleaned_query,
                    "providers_used": providers_used,
                    "results": collected,
                },
                untrusted_content=True,
                citations=citations,
            )

        return await execute_with_retry_and_telemetry(
            tool_name="web_search",
            transport="mcp_streamable_http",
            timeout_seconds=15.0,
            max_retries=2,
            args={"query": cleaned_query, "max_results": bounded_max, "provider": provider},
            operation=_op,
        )

    async def extract_url_content(
        self,
        *,
        url: str,
        max_chars: int = 12000,
    ) -> ToolResult:
        """Fetch an external URL through SSRF firewall and fence sanitized text."""
        bounded_chars = max(500, min(max_chars, 50000))

        async def _op() -> ToolResult:
            resp = await self._safe_http.get_text(url)
            is_html = "html" in resp.content_type
            sanitized = sanitize_untrusted_text(
                resp.text,
                is_html=is_html,
                max_chars=bounded_chars,
                origin=resp.final_url,
            )
            fenced = wrap_untrusted_source(
                sanitized.text,
                citation_id="WEB-EXTRACT",
                origin=resp.final_url,
            )
            return ToolResult(
                ok=True,
                tool_name="extract_url_content",
                data={
                    "url": resp.final_url,
                    "title": sanitized.title or resp.final_url,
                    "content_type": resp.content_type,
                    "content_hash": resp.content_hash,
                    "truncated": sanitized.truncated,
                    "injection_signals_detected": sanitized.injection_signals_detected,
                    "content": sanitized.text,
                    "fenced_content": fenced,
                },
                untrusted_content=True,
                citations=[
                    {
                        "citation_id": "WEB-EXTRACT",
                        "source_type": "web",
                        "source_ref": resp.final_url,
                        "title": sanitized.title or resp.final_url,
                        "excerpt": sanitized.text[:500],
                    }
                ],
            )

        return await execute_with_retry_and_telemetry(
            tool_name="extract_url_content",
            transport="mcp_streamable_http",
            timeout_seconds=self._settings.web_fetch_timeout_seconds,
            max_retries=1,
            args={"url": url, "max_chars": bounded_chars},
            operation=_op,
        )

    def _resolve_provider_order(self, provider: SearchProvider) -> list[str]:
        if provider != "auto":
            return [provider]
        order: list[str] = []
        if self._settings.tavily_api_key is not None:
            order.append("tavily")
        if self._settings.searxng_url.strip():
            order.append("searxng")
        if self._settings.serper_api_key is not None:
            order.append("serper")
        order.extend(["duckduckgo", "wikipedia", "arxiv"])
        return order

    async def _query_provider(
        self,
        client: httpx.AsyncClient,
        *,
        provider: str,
        query: str,
        max_results: int,
    ) -> list[dict[str, str]]:
        try:
            if provider == "arxiv":
                return await self._search_arxiv(client, query=query, max_results=max_results)
            if provider == "wikipedia":
                return await self._search_wikipedia(client, query=query, max_results=max_results)
            if provider == "duckduckgo":
                return await self._search_duckduckgo(client, query=query, max_results=max_results)
            if provider == "searxng" and self._settings.searxng_url.strip():
                return await self._search_searxng(client, query=query, max_results=max_results)
            if provider == "tavily" and self._settings.tavily_api_key is not None:
                return await self._search_tavily(client, query=query, max_results=max_results)
            if provider == "serper" and self._settings.serper_api_key is not None:
                return await self._search_serper(client, query=query, max_results=max_results)
        except httpx.HTTPError:
            return []
        return []

    async def _search_arxiv(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        max_results: int,
    ) -> list[dict[str, str]]:
        url = (
            "https://export.arxiv.org/api/query"
            f"?search_query=all:{quote_plus(query)}&start=0&max_results={max_results}"
        )
        resp = await client.get(url)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        results: list[dict[str, str]] = []
        for entry in root.findall("atom:entry", ns)[:max_results]:
            title_el = entry.find("atom:title", ns)
            summary_el = entry.find("atom:summary", ns)
            id_el = entry.find("atom:id", ns)
            entry_url = (id_el.text or "").strip() if id_el is not None else ""
            if not entry_url:
                continue
            results.append(
                {
                    "provider": "arxiv",
                    "title": _clean_snippet(
                        title_el.text or "arXiv Paper" if title_el is not None else "arXiv Paper",
                        origin=entry_url,
                        max_chars=240,
                    ),
                    "url": entry_url,
                    "snippet": _clean_snippet(
                        summary_el.text or "" if summary_el is not None else "",
                        origin=entry_url,
                    ),
                }
            )
        return results

    async def _search_wikipedia(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        max_results: int,
    ) -> list[dict[str, str]]:
        resp = await client.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "format": "json",
                "srlimit": str(max_results),
            },
        )
        resp.raise_for_status()
        payload = resp.json()
        hits = payload.get("query", {}).get("search", [])
        results: list[dict[str, str]] = []
        for hit in hits[:max_results]:
            title = str(hit.get("title", "")).strip()
            if not title:
                continue
            page_url = f"https://en.wikipedia.org/wiki/{quote_plus(title.replace(' ', '_'))}"
            snippet_html = str(hit.get("snippet", ""))
            clean_snip = BeautifulSoup(snippet_html, "lxml").get_text(" ", strip=True)
            results.append(
                {
                    "provider": "wikipedia",
                    "title": _clean_snippet(title, origin=page_url, max_chars=240),
                    "url": page_url,
                    "snippet": _clean_snippet(clean_snip, origin=page_url),
                }
            )
        return results

    async def _search_duckduckgo(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        max_results: int,
    ) -> list[dict[str, str]]:
        resp = await client.get(
            "https://html.duckduckgo.com/html/",
            params={"q": query},
        )
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
        results: list[dict[str, str]] = []
        for anchor in soup.select("a.result__a")[:max_results]:
            href = str(anchor.get("href") or "").strip()
            if not href:
                continue
            container = anchor.find_parent(class_="result")
            snip_el = container.select_one("a.result__snippet") if container else None
            results.append(
                {
                    "provider": "duckduckgo",
                    "title": _clean_snippet(anchor.get_text(" ", strip=True), origin=href),
                    "url": href,
                    "snippet": _clean_snippet(
                        snip_el.get_text(" ", strip=True) if snip_el else "",
                        origin=href,
                    ),
                }
            )
        return results

    async def _search_searxng(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        max_results: int,
    ) -> list[dict[str, str]]:
        base = self._settings.searxng_url.rstrip("/")
        resp = await client.get(f"{base}/search", params={"q": query, "format": "json"})
        resp.raise_for_status()
        results: list[dict[str, str]] = []
        for row in resp.json().get("results", [])[:max_results]:
            url = str(row.get("url", "")).strip()
            if not url:
                continue
            results.append(
                {
                    "provider": "searxng",
                    "title": _clean_snippet(str(row.get("title", url)), origin=url, max_chars=240),
                    "url": url,
                    "snippet": _clean_snippet(str(row.get("content", "")), origin=url),
                }
            )
        return results

    async def _search_tavily(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        max_results: int,
    ) -> list[dict[str, str]]:
        assert self._settings.tavily_api_key is not None
        resp = await client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": self._settings.tavily_api_key.get_secret_value(),
                "query": query,
                "max_results": max_results,
            },
        )
        resp.raise_for_status()
        results: list[dict[str, str]] = []
        for row in resp.json().get("results", [])[:max_results]:
            url = str(row.get("url", "")).strip()
            if not url:
                continue
            results.append(
                {
                    "provider": "tavily",
                    "title": _clean_snippet(str(row.get("title", url)), origin=url, max_chars=240),
                    "url": url,
                    "snippet": _clean_snippet(str(row.get("content", "")), origin=url),
                }
            )
        return results

    async def _search_serper(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        max_results: int,
    ) -> list[dict[str, str]]:
        assert self._settings.serper_api_key is not None
        resp = await client.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": self._settings.serper_api_key.get_secret_value()},
            json={"q": query, "num": max_results},
        )
        resp.raise_for_status()
        results: list[dict[str, str]] = []
        for row in resp.json().get("organic", [])[:max_results]:
            url = str(row.get("link", "")).strip()
            if not url:
                continue
            results.append(
                {
                    "provider": "serper",
                    "title": _clean_snippet(str(row.get("title", url)), origin=url, max_chars=240),
                    "url": url,
                    "snippet": _clean_snippet(str(row.get("snippet", "")), origin=url),
                }
            )
        return results


def create_external_mcp_server(
    settings: Settings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    allow_private_test_urls: bool = False,
) -> FastMCP:
    """Create the research-external-mcp FastMCP server instance."""
    resolved_settings = settings or get_settings()
    service = ExternalResearchService(
        resolved_settings,
        transport=transport,
        allow_private_test_urls=allow_private_test_urls,
    )
    mcp = FastMCP(
        "research-external-mcp",
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
    )

    @mcp.tool()
    async def web_search(
        query: str,
        max_results: int = 8,
        provider: SearchProvider = "auto",
    ) -> dict[str, Any]:
        """Search external web, Wikipedia, or arXiv sources for research evidence."""
        result = await service.web_search(query=query, max_results=max_results, provider=provider)
        return result.model_dump(mode="json")

    @mcp.tool()
    async def extract_url_content(url: str, max_chars: int = 12000) -> dict[str, Any]:
        """Fetch an external URL through SSRF validation and return sanitized fenced text."""
        result = await service.extract_url_content(url=url, max_chars=max_chars)
        return result.model_dump(mode="json")

    @mcp.resource("search-providers://status")
    def provider_status() -> str:
        """Inspect configured search providers on research-external-mcp."""
        return json.dumps(service.configured_providers())

    return mcp


def create_authenticated_external_asgi(
    settings: Settings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    allow_private_test_urls: bool = False,
) -> ASGIApp:
    """Build Starlette Streamable HTTP ASGI app protected by internal Bearer auth."""
    resolved = settings or get_settings()
    mcp = create_external_mcp_server(
        resolved,
        transport=transport,
        allow_private_test_urls=allow_private_test_urls,
    )
    starlette_app = mcp.streamable_http_app()
    starlette_app.add_middleware(
        _InternalBearerMiddleware,
        expected_token=resolved.mcp_internal_token.get_secret_value(),
    )
    return starlette_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run research-external-mcp server.")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="streamable-http",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8101)
    args = parser.parse_args()
    settings = get_settings()
    mcp = create_external_mcp_server(settings)
    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
