"""Signed WordPress REST callback client with strict anti-SSRF validation."""

from __future__ import annotations

import contextvars
import json
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlparse

import httpcore
import httpx

from security.hmac_auth import sign_request
from security.ssrf import SsrfBlockedError, resolve_and_validate_callback_url

_PINNED_TARGET_IP: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar(
    "nemipay_pinned_target_ip",
    default=None,
)


class _PinnedDnsBackend(httpcore.SyncBackend):
    """Connects directly to the SSRF-validated IP to prevent DNS rebinding TOCTOU."""

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        pinned = _PINNED_TARGET_IP.get()
        target_host = pinned[1] if pinned and pinned[0] == host.lower() else host
        return super().connect_tcp(
            target_host,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


def _build_pinned_client(timeout_seconds: float) -> httpx.Client:
    transport = httpx.HTTPTransport(
        limits=httpx.Limits(max_connections=10, max_keepalive_connections=5, keepalive_expiry=30.0),
    )
    if isinstance(transport._pool, httpcore.ConnectionPool):
        transport._pool._network_backend = _PinnedDnsBackend()
    return httpx.Client(
        timeout=timeout_seconds,
        follow_redirects=False,
        transport=transport,
    )


class WpCallbackError(Exception):
    """Raised when delivering a signed callback to a WordPress store fails."""

    def __init__(self, status_code: int, message: str, is_retryable: bool) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.is_retryable = is_retryable


class WpCallbackClient:
    """Delivers HMAC-signed payment confirmation callbacks to WooCommerce REST endpoints."""

    def __init__(
        self,
        allow_insecure_local: bool = False,
        timeout_seconds: float = 8.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._allow_insecure_local = allow_insecure_local
        self._timeout = timeout_seconds
        self._client = http_client or _build_pinned_client(timeout_seconds)

    def send_callback(
        self,
        site_url: str,
        tenant_id: str,
        callback_secret: str,
        payload: dict[str, Any],
    ) -> None:
        try:
            normalized_base, pinned_ip = resolve_and_validate_callback_url(
                site_url,
                allow_insecure_local=self._allow_insecure_local,
            )
        except SsrfBlockedError as exc:
            raise WpCallbackError(400, f"SSRF_BLOCKED: {exc}", is_retryable=False) from exc

        callback_path = "/wp-json/nemipay/v1/webhook/callback"
        target_url = f"{normalized_base}{callback_path}"
        hostname = (urlparse(normalized_base).hostname or "").lower()
        raw_body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        signed_headers = sign_request(
            secret=callback_secret,
            tenant_id=tenant_id,
            method="POST",
            path_with_query=callback_path,
            raw_body=raw_body,
        )
        headers = {
            **signed_headers,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "NemiPay-AWS-Callback/1.0",
        }

        token = _PINNED_TARGET_IP.set((hostname, pinned_ip) if pinned_ip and hostname else None)
        try:
            with self._client.stream(
                "POST",
                target_url,
                content=raw_body.encode("utf-8"),
                headers=headers,
                timeout=self._timeout,
                follow_redirects=False,
            ) as resp:
                status_code = resp.status_code
                is_success = resp.is_success
        except httpx.TimeoutException as exc:
            raise WpCallbackError(504, "WordPress callback timed out.", is_retryable=True) from exc
        except httpx.HTTPError as exc:
            raise WpCallbackError(502, "WordPress callback network error.", is_retryable=True) from exc
        finally:
            _PINNED_TARGET_IP.reset(token)

        if 300 <= status_code < 400:
            raise WpCallbackError(
                status_code,
                "WordPress callback attempted redirect (blocked).",
                is_retryable=False,
            )

        if not is_success:
            retryable = status_code >= 500 or status_code in (408, 429)
            raise WpCallbackError(
                status_code,
                f"WordPress callback rejected with HTTP {status_code}.",
                is_retryable=retryable,
            )
