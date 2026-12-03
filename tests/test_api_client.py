"""Den 7b – klient pro UI, testovaný bez běžícího serveru (httpx.MockTransport)."""
import httpx
import pytest

from contract_search.ui.api_client import (
    ApiError,
    get_contract,
    make_client,
    search_contracts,
)

HIT = {"id": 2, "client_name": "Petr Dvořák", "file_path": "x.txt", "score": 1.0}
DETAIL = {
    "id": 2, "file_path": "x.txt", "client_name": "Petr Dvořák",
    "ico": None, "date": None, "full_text": "Klient: Petr Dvořák ...",
}


def fake_api(handler) -> httpx.Client:
    """Klient, jehož požadavky místo do sítě jdou do funkce handler(request)."""
    return make_client("http://test", transport=httpx.MockTransport(handler))


# ---------- TODO 9: hledání ----------

def test_search_sends_query_and_returns_results():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["q"] = request.url.params["q"]
        return httpx.Response(200, json={"query": "Dvorak", "count": 1, "results": [HIT]})

    results = search_contracts(fake_api(handler), "Dvorak")

    assert seen == {"path": "/search", "q": "Dvorak"}
    assert results == [HIT]


def test_search_keeps_diacritics_and_spaces():
    def handler(request):
        assert request.url.params["q"] == "Jana Nováková"
        return httpx.Response(200, json={"query": "", "count": 0, "results": []})

    assert search_contracts(fake_api(handler), "Jana Nováková") == []


# ---------- TODO 8: chyby ----------

def test_validation_error_becomes_readable_message():
    def handler(request):
        return httpx.Response(422, json={"detail": [
            {"type": "string_too_short", "loc": ["query", "q"],
             "msg": "String should have at least 2 characters"}
        ]})

    with pytest.raises(ApiError) as err:
        search_contracts(fake_api(handler), "x")

    assert err.value.status_code == 422
    assert "at least 2 characters" in err.value.message


def test_server_error_without_json():
    def handler(request):
        return httpx.Response(500, text="Internal Server Error")

    with pytest.raises(ApiError) as err:
        search_contracts(fake_api(handler), "Dvorak")

    assert err.value.status_code == 500
    assert "Internal Server Error" in err.value.message


# ---------- TODO 10: detail ----------

def test_get_contract_returns_detail():
    def handler(request):
        assert request.url.path == "/contracts/2"
        return httpx.Response(200, json=DETAIL)

    assert get_contract(fake_api(handler), 2) == DETAIL


def test_get_contract_404_is_none():
    def handler(request):
        return httpx.Response(404, json={"detail": "Smlouva s id 99 neexistuje"})

    assert get_contract(fake_api(handler), 99) is None


def test_get_contract_other_error_raises():
    def handler(request):
        return httpx.Response(500, json={"detail": "DB je nedostupná"})

    with pytest.raises(ApiError) as err:
        get_contract(fake_api(handler), 2)
    assert err.value.message == "DB je nedostupná"


# ---------- konfigurace (hotové, jen ať víš, že to funguje) ----------

def test_api_url_from_env(monkeypatch):
    monkeypatch.setenv("CONTRACTS_API_URL", "http://api.example:9000")
    url = make_client().base_url
    assert (url.host, url.port) == ("api.example", 9000)
