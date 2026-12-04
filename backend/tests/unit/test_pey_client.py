"""Unit tests for PeyClient OpenAPI 3.1.1 contracts and error mapping."""

from __future__ import annotations

import httpx
import pytest
import respx

from integrations.pey_client import PeyApiError, PeyClient
from models.common import BankAccountCodiStatus, BankAccountEntity
from models.pey import PeyCreateQrRequest, PeyRegisterBankAccountRequest


@respx.mock
def test_create_codi_qr_and_get_transactions_contract() -> None:
    route_qr = respx.post("https://api.pey.mx/codi/qr").mock(
        return_value=httpx.Response(
            201,
            json={"id": "35f8361d2b", "qrString": '{"TYP":20,"ic":{"IDC":"35f8361d2b"}}', "qrImage": None},
        )
    )
    route_txs = respx.get("https://api.pey.mx/transaction/codi/qr/35f8361d2b").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "01HXYZTXN1234567890ABCDE00",
                        "status": "PAID",
                        "amount": 150.0,
                        "currency": "MXN",
                        "paymentMethod": "CODI",
                        "datePaid": 1790724818,
                    }
                ],
                "nextToken": None,
            },
        )
    )

    client = PeyClient(base_url="https://api.pey.mx")
    qr_resp = client.create_codi_qr(
        "pey_test_key",
        PeyCreateQrRequest(
            amount=150.0,
            concept="Pedido #1042",
            expiration=600,
            numRef="1042",
            generateImage=False,
        ),
    )
    assert route_qr.called
    assert qr_resp.id == "35f8361d2b"
    assert "35f8361d2b" in qr_resp.qrString

    tx_page = client.get_codi_qr_transactions("pey_test_key", "35f8361d2b")
    assert route_txs.called
    assert len(tx_page.items) == 1
    assert tx_page.items[0].status == "PAID"


@respx.mock
def test_bank_account_and_rate_limit_errors() -> None:
    respx.post("https://api.pey.mx/bank-account").mock(
        return_value=httpx.Response(200, json={"id": "01JBAVWE4NS5TGXHWGMX3KH23Q", "codiStatus": "PENDING"})
    )
    respx.get("https://api.pey.mx/bank-account/01JBAVWE4NS5TGXHWGMX3KH23Q").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "01JBAVWE4NS5TGXHWGMX3KH23Q",
                "codiStatus": "ACTIVE",
                "clabe": "012180015826225713",
            },
        )
    )
    respx.get("https://api.pey.mx/transaction/api-key").mock(
        return_value=httpx.Response(
            429,
            json={"error": {"type": "CALL_LIMIT_REACHED", "message": "API call limit reached", "requestId": "req-1"}},
        )
    )

    client = PeyClient(base_url="https://api.pey.mx")
    created = client.register_bank_account(
        "pey_test_key",
        PeyRegisterBankAccountRequest(
            alias="Cuenta Pruebas",
            name="Comercio Demo SA",
            clabe="012180015826225713",
            entity=BankAccountEntity.BUSINESS,
        ),
    )
    assert created.codiStatus == BankAccountCodiStatus.PENDING

    fetched = client.get_bank_account("pey_test_key", created.id)
    assert fetched.codiStatus == BankAccountCodiStatus.ACTIVE

    with pytest.raises(PeyApiError) as err:
        client.get_api_key_transactions("pey_test_key")
    assert err.value.status_code == 429
    assert err.value.error_type == "CALL_LIMIT_REACHED"
    assert err.value.is_retryable is True
