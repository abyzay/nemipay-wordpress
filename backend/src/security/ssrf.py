"""SSRF prevention for tenant WordPress site URLs and outgoing callbacks."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse


class SsrfBlockedError(Exception):
    """Raised when a destination URL fails anti-SSRF validation."""


DnsResolver = Callable[[str, int], list[Any]]


def _is_forbidden_ip(ip_str: str) -> bool:
    ip_obj = ipaddress.ip_address(ip_str)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped

    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_callback_url(
    url: str,
    allow_insecure_local: bool = False,
    resolver: DnsResolver | None = None,
) -> str:
    """Validate that a WordPress site/callback URL is safe from SSRF."""
    trimmed = (url or "").strip()
    parsed = urlparse(trimmed)

    allowed_schemes = ("https", "http") if allow_insecure_local else ("https",)
    if parsed.scheme.lower() not in allowed_schemes:
        raise SsrfBlockedError("Site URL must use HTTPS.")

    if parsed.username or parsed.password:
        raise SsrfBlockedError("Site URL cannot contain embedded credentials.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise SsrfBlockedError("Site URL hostname is missing.")

    if parsed.port is not None and not allow_insecure_local and parsed.port != 443:
        raise SsrfBlockedError("Only standard HTTPS port 443 is permitted.")

    if not allow_insecure_local:
        if hostname == "localhost" or hostname.endswith(".local") or hostname.endswith(".internal"):
            raise SsrfBlockedError("Localhost and internal hostnames are not allowed.")

        # Direct IP literal check before DNS resolution
        try:
            if _is_forbidden_ip(hostname):
                raise SsrfBlockedError("Private or reserved IP addresses are not allowed.")
        except ValueError:
            # Hostname is a domain name; resolve and inspect all returned IPs
            resolve_fn = resolver or (lambda h, p: socket.getaddrinfo(h, p, type=socket.SOCK_STREAM))
            try:
                addr_infos = resolve_fn(hostname, parsed.port or 443)
            except OSError as exc:
                raise SsrfBlockedError(f"Unable to resolve hostname {hostname!r}.") from exc

            if not addr_infos:
                raise SsrfBlockedError(f"Hostname {hostname!r} resolved to no addresses.")

            for info in addr_infos:
                sockaddr = info[4]
                resolved_ip = str(sockaddr[0]).split("%", 1)[0]
                if _is_forbidden_ip(resolved_ip):
                    raise SsrfBlockedError("Resolved destination IP is private or reserved.")

    normalized_path = parsed.path.rstrip("/")
    port_suffix = f":{parsed.port}" if parsed.port is not None else ""
    return f"{parsed.scheme.lower()}://{hostname}{port_suffix}{normalized_path}"
