"""Signed WordPress REST callback client with strict anti-SSRF validation."""

from __future__ import annotations

import json
from typing import Any

import httpx

from security.hmac_auth import sign_request
from security.ssrf import SsrfBlockedError, validate_callback_url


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
        self._client = http_client or httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5, keepalive_expiry=30.0),
        )

    def send_callback(
        self,
        site_url: str,
        tenant_id: str,
        callback_secret: str,
        payload: dict[str, Any],
    ) -> None:
        try:
            normalized_base = validate_callback_url(
                site_url,
                allow_insecure_local=self._allow_insecure_local,
            )
        except SsrfBlockedError as exc:
            raise WpCallbackError(400, f"SSRF_BLOCKED: {exc}", is_retryable=False) from exc

        callback_path = "/wp-json/nemipay/v1/webhook/callback"
        target_url = f"{normalized_base}{callback_path}"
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
            raise WpCallbackError(502, f"WordPress callback network error: {exc}", is_retryable=True) from exc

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
