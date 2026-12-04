"""Official Pey CoDi OpenAPI 3.1.1 HTTP client (version 2026-10-20)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from models.pey import (
    PeyBankAccountResponse,
    PeyCreateQrRequest,
    PeyCreateQrResponse,
    PeyRegisterBankAccountRequest,
    PeyRegisterBankAccountResponse,
    PeyTransactionItem,
    PeyTransactionPage,
)


class PeyApiError(Exception):
    """Structured error returned by Pey CoDi API or transport layer."""

    def __init__(
        self,
        status_code: int,
        error_type: str,
        message: str,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_type = error_type
        self.message = message
        self.request_id = request_id

    @property
    def is_retryable(self) -> bool:
        return self.status_code >= 500 or self.status_code in (408, 429)


class PeyClient:
    """Async/sync-safe HTTP client for https://api.pey.mx."""

    def __init__(
        self,
        base_url: str = "https://api.pey.mx",
        timeout_seconds: float = 12.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._client = http_client

    def create_codi_qr(self, api_key: str, req: PeyCreateQrRequest) -> PeyCreateQrResponse:
        data = self._request(
            method="POST",
            path="/codi/qr",
            api_key=api_key,
            json_body=req.model_dump(exclude_none=True),
        )
        return PeyCreateQrResponse.model_validate(data)

    def get_codi_qr_transactions(
        self,
        api_key: str,
        codi_qr_id: str,
        next_token: str | None = None,
    ) -> PeyTransactionPage:
        params = {"nextToken": next_token} if next_token else None
        data = self._request(
            method="GET",
            path=f"/transaction/codi/qr/{quote(codi_qr_id, safe='')}",
            api_key=api_key,
            params=params,
        )
        return PeyTransactionPage.model_validate(data)

    def get_transaction(self, api_key: str, transaction_id: str) -> PeyTransactionItem:
        data = self._request(
            method="GET",
            path=f"/transaction/{quote(transaction_id, safe='')}",
            api_key=api_key,
        )
        return PeyTransactionItem.model_validate(data)

    def get_api_key_transactions(
        self,
        api_key: str,
        next_token: str | None = None,
    ) -> PeyTransactionPage:
        params = {"nextToken": next_token} if next_token else None
        data = self._request(
            method="GET",
            path="/transaction/api-key",
            api_key=api_key,
            params=params,
        )
        return PeyTransactionPage.model_validate(data)

    def register_bank_account(
        self,
        api_key: str,
        req: PeyRegisterBankAccountRequest,
    ) -> PeyRegisterBankAccountResponse:
        data = self._request(
            method="POST",
            path="/bank-account",
            api_key=api_key,
            json_body=req.model_dump(exclude_none=True),
        )
        return PeyRegisterBankAccountResponse.model_validate(data)

    def get_bank_account(self, api_key: str, bank_account_id: str) -> PeyBankAccountResponse:
        data = self._request(
            method="GET",
            path=f"/bank-account/{quote(bank_account_id, safe='')}",
            api_key=api_key,
        )
        return PeyBankAccountResponse.model_validate(data)

    def get_bank_account_transactions(
        self,
        api_key: str,
        bank_account_id: str,
        next_token: str | None = None,
    ) -> PeyTransactionPage:
        params = {"nextToken": next_token} if next_token else None
        data = self._request(
            method="GET",
            path=f"/transaction/bank-account/{quote(bank_account_id, safe='')}",
            api_key=api_key,
            params=params,
        )
        return PeyTransactionPage.model_validate(data)

    def _request(
        self,
        method: str,
        path: str,
        api_key: str,
        json_body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if not api_key or not api_key.strip():
            raise PeyApiError(401, "MISSING_API_KEY", "Pey API Key is missing.")

        url = f"{self._base_url}{path}"
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

        try:
            if self._client is not None:
                resp = self._client.request(
                    method=method,
                    url=url,
                    headers=headers,
                    json=json_body,
                    params=params,
                    timeout=self._timeout,
                )
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    resp = client.request(
                        method=method,
                        url=url,
                        headers=headers,
                        json=json_body,
                        params=params,
                    )
        except httpx.TimeoutException as exc:
            raise PeyApiError(504, "TIMEOUT", "Pey API request timed out.") from exc
        except httpx.HTTPError as exc:
            raise PeyApiError(502, "TRANSPORT_ERROR", f"Network error calling Pey API: {exc}") from exc

        if not resp.is_success:
            err_type = f"HTTP_{resp.status_code}"
            err_msg = f"Pey API returned HTTP {resp.status_code}."
            req_id: str | None = None
            try:
                body = resp.json()
                if isinstance(body, dict) and isinstance(body.get("error"), dict):
                    err_obj = body["error"]
                    err_type = str(err_obj.get("type") or err_type)
                    err_msg = str(err_obj.get("message") or err_msg)
                    req_id = err_obj.get("requestId")
            except ValueError:
                pass
            raise PeyApiError(resp.status_code, err_type, err_msg, request_id=req_id)

        try:
            parsed = resp.json()
        except ValueError as exc:
            raise PeyApiError(502, "INVALID_JSON", "Pey API returned invalid JSON.") from exc

        if not isinstance(parsed, dict):
            raise PeyApiError(502, "INVALID_RESPONSE", "Pey API returned an unexpected payload.")
        return parsed
