"""Stažení originálu: endpoint a klient pro UI."""
from pathlib import Path

import httpx
import pytest

from contract_search.ui.api_client import ApiError, download_contract, make_client


# ---------- GET /contracts/{id}/file ----------

def test_download_returns_original_bytes(client):
    file_path = Path(client.get("/contracts/1").json()["file_path"])

    response = client.get("/contracts/1/file")

    assert response.status_code == 200
    assert response.content == file_path.read_bytes()


def test_download_sets_filename(client):
    file_path = Path(client.get("/contracts/1").json()["file_path"])

    response = client.get("/contracts/1/file")

    assert file_path.name in response.headers["content-disposition"]


def test_download_unknown_contract_is_404(client):
    response = client.get("/contracts/999/file")

    assert response.status_code == 404
    assert "999" in response.json()["detail"]


def test_download_missing_file_is_404(client):
    created = client.post(
        "/contracts", files={"file": ("smaz_me.txt", "Klient: Eva Krátká\n".encode())}
    ).json()
    Path(created["file_path"]).unlink()  # soubor zmizel z disku, záznam v DB zůstal

    response = client.get(f"/contracts/{created['id']}/file")

    assert response.status_code == 404


# ---------- download_contract ----------

def fake_api(handler) -> httpx.Client:
    return make_client("http://test", transport=httpx.MockTransport(handler))


def test_client_returns_bytes():
    def handler(request):
        assert request.url.path == "/contracts/2/file"
        return httpx.Response(200, content=b"%PDF-1.7 ...")

    assert download_contract(fake_api(handler), 2) == b"%PDF-1.7 ..."


def test_client_404_is_none():
    def handler(request):
        return httpx.Response(404, json={"detail": "Smlouva s id 99 neexistuje"})

    assert download_contract(fake_api(handler), 99) is None


def test_client_other_error_raises():
    def handler(request):
        return httpx.Response(500, json={"detail": "DB je nedostupná"})

    with pytest.raises(ApiError) as err:
        download_contract(fake_api(handler), 2)
    assert err.value.message == "DB je nedostupná"
