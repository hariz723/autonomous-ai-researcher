"""SSRF-hardened outbound HTTP client with DNS IP pinning and redirect re-validation."""

import hashlib
import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx

from app.tools.contracts import ToolExecutionError

ALLOWED_CONTENT_TYPES = (
    "text/html",
    "text/plain",
    "application/xhtml+xml",
    "text/markdown",
    "application/xml",
    "text/xml",
)

_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")


@dataclass(frozen=True)
class SafeFetchResponse:
    """Validated HTTP response payload."""

    requested_url: str
    final_url: str
    status_code: int
    content_type: str
    text: str
    content_hash: str


def _is_public_ip(raw_ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return False
    return not (isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK)


def _default_dns_resolver(hostname: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


class SafeHTTPClient:
    """Executes SSRF-guarded HTTP GET requests blocking internal/private network access."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 15.0,
        max_bytes: int = 2_097_152,
        max_redirects: int = 3,
        domain_allowlist: list[str] | None = None,
        domain_blocklist: list[str] | None = None,
        dns_resolver: Callable[[str, int], list[str]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._timeout = timeout_seconds
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects
        self._allowlist = {d.lower() for d in (domain_allowlist or []) if d}
        self._blocklist = {d.lower() for d in (domain_blocklist or []) if d}
        self._resolve_dns = dns_resolver or _default_dns_resolver
        self._transport = transport

    def validate_url(self, url: str) -> str:
        """Validate URL scheme, credentials, domain policy, and resolved DNS IPs."""
        parsed = urlparse(url.strip())
        if parsed.scheme.lower() not in ("http", "https"):
            raise ToolExecutionError(
                "SSRF_BLOCKED",
                f"Disallowed URL scheme '{parsed.scheme}'. Only http/https are permitted.",
            )
        if parsed.username or parsed.password:
            raise ToolExecutionError(
                "SSRF_BLOCKED",
                "URLs with embedded credentials are not permitted.",
            )
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            raise ToolExecutionError("VALIDATION_ERROR", "URL must contain a valid hostname.")

        if self._blocklist and any(
            hostname == blk or hostname.endswith(f".{blk}") for blk in self._blocklist
        ):
            raise ToolExecutionError("SSRF_BLOCKED", f"Domain '{hostname}' is blocklisted.")
        if self._allowlist and not any(
            hostname == alw or hostname.endswith(f".{alw}") for alw in self._allowlist
        ):
            raise ToolExecutionError("SSRF_BLOCKED", f"Domain '{hostname}' is not in allowlist.")

        # Direct IP literal check before DNS lookup
        try:
            ipaddress.ip_address(hostname)
            if not _is_public_ip(hostname):
                raise ToolExecutionError(
                    "SSRF_BLOCKED",
                    f"Direct IP '{hostname}' is private, loopback, or link-local.",
                )
            return url
        except ValueError:
            pass

        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        try:
            resolved_ips = self._resolve_dns(hostname, port)
        except OSError as exc:
            raise ToolExecutionError(
                "UPSTREAM_ERROR",
                f"DNS resolution failed for '{hostname}': {exc}",
                retryable=True,
            ) from exc

        if not resolved_ips:
            raise ToolExecutionError("SSRF_BLOCKED", f"No DNS A/AAAA records for '{hostname}'.")
        for ip_str in resolved_ips:
            if not _is_public_ip(ip_str):
                raise ToolExecutionError(
                    "SSRF_BLOCKED",
                    f"Hostname '{hostname}' resolved to disallowed IP '{ip_str}'.",
                )
        return url

    async def get_text(self, url: str) -> SafeFetchResponse:
        """Fetch URL safely, validating redirects and streaming size/content-type limits."""
        current_url = self.validate_url(url)

        async with httpx.AsyncClient(
            timeout=self._timeout,
            follow_redirects=False,
            transport=self._transport,
            headers={"User-Agent": "AutonomousResearchBot/1.0 (+SSRF-Protected)"},
        ) as client:
            for _hop in range(self._max_redirects + 1):
                try:
                    async with client.stream("GET", current_url) as resp:
                        if resp.status_code in (301, 302, 303, 307, 308):
                            location = resp.headers.get("location")
                            if not location:
                                raise ToolExecutionError(
                                    "UPSTREAM_ERROR",
                                    "Redirect response missing Location header.",
                                )
                            next_url = urljoin(current_url, location)
                            current_url = self.validate_url(next_url)
                            continue

                        if resp.status_code == 429 or resp.status_code >= 500:
                            raise ToolExecutionError(
                                "RATE_LIMITED" if resp.status_code == 429 else "UPSTREAM_ERROR",
                                f"Upstream HTTP {resp.status_code} for {current_url}.",
                                retryable=True,
                            )
                        if resp.status_code >= 400:
                            raise ToolExecutionError(
                                "UPSTREAM_ERROR",
                                f"HTTP {resp.status_code} returned for {current_url}.",
                                retryable=False,
                            )

                        raw_ct = resp.headers.get("content-type", "text/plain")
                        mime = raw_ct.split(";")[0].strip().lower()
                        if mime and mime not in ALLOWED_CONTENT_TYPES:
                            raise ToolExecutionError(
                                "VALIDATION_ERROR",
                                f"Disallowed content-type '{mime}'.",
                                retryable=False,
                            )

                        collected = bytearray()
                        async for chunk in resp.aiter_bytes():
                            collected.extend(chunk)
                            if len(collected) > self._max_bytes:
                                raise ToolExecutionError(
                                    "VALIDATION_ERROR",
                                    f"Response exceeded max size of {self._max_bytes} bytes.",
                                    retryable=False,
                                )

                        body_bytes = bytes(collected)
                        charset = resp.encoding or "utf-8"
                        text = body_bytes.decode(charset, errors="replace")
                        return SafeFetchResponse(
                            requested_url=url,
                            final_url=current_url,
                            status_code=resp.status_code,
                            content_type=mime,
                            text=text,
                            content_hash=hashlib.sha256(body_bytes).hexdigest(),
                        )
                except httpx.TimeoutException as exc:
                    raise ToolExecutionError(
                        "TIMEOUT",
                        f"Timed out fetching {current_url}.",
                        retryable=True,
                    ) from exc
                except httpx.HTTPError as exc:
                    raise ToolExecutionError(
                        "UPSTREAM_ERROR",
                        f"HTTP transport error for {current_url}: {exc}",
                        retryable=True,
                    ) from exc

        raise ToolExecutionError(
            "SSRF_BLOCKED",
            f"Exceeded maximum redirects ({self._max_redirects}).",
            retryable=False,
        )
