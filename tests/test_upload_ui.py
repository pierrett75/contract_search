"""Stránka Nahrát: klient pro upload a klíč v session_state."""
import uuid

import httpx
import pytest

from contract_search.ui.api_client import (
    ApiError,
    UploadResult,
    make_client,
    upload_contract,
)
from contract_search.ui.upload_intent import (
    INTENT_FIELD,
    KEY_FIELD,
    forget_key,
    key_for_upload,
)

NEW_CONTRACT = (
    "SMLOUVA O DÍLO\nč. 2024/207\n\n"
    "Zhotovitel: Stavby Brno s.r.o., IČO: 11223344\n"
    "Klient: Tomáš Malý\n\nČlánek 1 – Předmět\nRekonstrukce koupelny.\n"
).encode()

CREATED = {"id": 4, "client_name": "Tomáš Malý", "file_path": "x.txt",
           "original_filename": "smlouva.txt"}


def fake_api(handler) -> httpx.Client:
    return make_client("http://test", transport=httpx.MockTransport(handler))


# ---------- upload_contract (bez serveru) ----------

def test_upload_sends_file_and_key():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["key"] = request.headers.get("Idempotency-Key")
        seen["field_and_name"] = b'name="file"; filename="smlouva.txt"' in body
        seen["data"] = NEW_CONTRACT in body
        return httpx.Response(201, json=CREATED)

    upload_contract(fake_api(handler), "smlouva.txt", NEW_CONTRACT, "klic-1")

    assert seen == {"method": "POST", "path": "/contracts", "key": "klic-1",
                    "field_and_name": True, "data": True}


def test_upload_uses_longer_timeout():
    def handler(request):
        assert request.extensions["timeout"]["read"] == 60.0
        return httpx.Response(201, json=CREATED)

    upload_contract(fake_api(handler), "smlouva.txt", NEW_CONTRACT, "k")


@pytest.mark.parametrize(
    ("status", "headers", "expected"),
    [
        (201, {}, UploadResult(CREATED, created=True, replayed=False)),
        (200, {}, UploadResult(CREATED, created=False, replayed=False)),
        (201, {"Idempotent-Replayed": "true"}, UploadResult(CREATED, created=True, replayed=True)),
    ],
    ids=["nova", "stejny-obsah", "replay"],
)
def test_upload_result(status, headers, expected):
    def handler(request):
        return httpx.Response(status, json=CREATED, headers=headers)

    assert upload_contract(fake_api(handler), "smlouva.txt", NEW_CONTRACT, "k") == expected


@pytest.mark.parametrize(
    ("status", "detail"),
    [
        (409, "Požadavek s tímto klíčem se právě zpracovává"),
        (415, "Povolené soubory jsou: .pdf, .txt"),
        (413, "Soubor je větší než 10 MB"),
    ],
)
def test_upload_errors_raise_api_error(status, detail):
    def handler(request):
        return httpx.Response(status, json={"detail": detail})

    with pytest.raises(ApiError) as err:
        upload_contract(fake_api(handler), "smlouva.txt", NEW_CONTRACT, "k")
    assert (err.value.status_code, err.value.message) == (status, detail)


# ---------- klíč v session_state ----------

def test_same_file_keeps_key():
    state = {}
    first = key_for_upload(state, "smlouva.txt", NEW_CONTRACT)
    second = key_for_upload(state, "smlouva.txt", NEW_CONTRACT)  # dvojklik = rerun
    assert first == second


def test_key_is_uuid4():
    key = key_for_upload({}, "smlouva.txt", NEW_CONTRACT)
    assert uuid.UUID(key).version == 4


@pytest.mark.parametrize(
    ("filename", "data"),
    [("smlouva.txt", b"jiny obsah"), ("jina.txt", NEW_CONTRACT)],
    ids=["jiny-obsah", "jiny-nazev"],
)
def test_different_file_gets_new_key(filename, data):
    state = {}
    first = key_for_upload(state, "smlouva.txt", NEW_CONTRACT)
    assert key_for_upload(state, filename, data) != first


def test_forget_then_same_file_gets_new_key():
    state = {}
    first = key_for_upload(state, "smlouva.txt", NEW_CONTRACT)
    forget_key(state)
    assert INTENT_FIELD not in state and KEY_FIELD not in state
    assert key_for_upload(state, "smlouva.txt", NEW_CONTRACT) != first


def test_forget_on_empty_state_is_ok():
    forget_key({})


def test_other_state_is_untouched():
    state = {"query": "Dvorak"}
    key_for_upload(state, "smlouva.txt", NEW_CONTRACT)
    forget_key(state)
    assert state == {"query": "Dvorak"}


# ---------- dvojklik proti skutečnému API ----------
# TestClient je potomek httpx.Client, takže ho jde předat přímo do upload_contract.

def count_contracts(db_conn) -> int:
    return db_conn.execute("SELECT COUNT(*) FROM contracts").fetchone()[0]


def test_double_click_creates_one_contract(client, db_conn):
    state = {}
    before = count_contracts(db_conn)

    results = [
        upload_contract(client, "smlouva.txt", NEW_CONTRACT,
                        key_for_upload(state, "smlouva.txt", NEW_CONTRACT))
        for _ in range(2)
    ]

    assert count_contracts(db_conn) == before + 1
    assert results[0].contract["id"] == results[1].contract["id"]
    assert [r.replayed for r in results] == [False, True]


def test_reselected_file_is_caught_by_content_hash(client, db_conn):
    """Odebrat a znovu vybrat stejný soubor = nový klíč. Duplicitu pak chytí hash obsahu."""
    state = {}
    first = upload_contract(client, "smlouva.txt", NEW_CONTRACT,
                            key_for_upload(state, "smlouva.txt", NEW_CONTRACT))
    forget_key(state)
    second = upload_contract(client, "smlouva.txt", NEW_CONTRACT,
                             key_for_upload(state, "smlouva.txt", NEW_CONTRACT))

    assert (first.created, second.created, second.replayed) == (True, False, False)
    assert first.contract["id"] == second.contract["id"]
