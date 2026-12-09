import os
from dataclasses import dataclass

import httpx

API_URL_ENV_VAR = "CONTRACTS_API_URL"
DEFAULT_API_URL = "http://localhost:8000"
TIMEOUT_SECONDS = 10.0
UPLOAD_TIMEOUT_SECONDS = 60.0  # OCR skenu trvá déle než hledání
IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAY_HEADER = "Idempotent-Replayed"  # stejná hodnota jako na serveru; UI ale server neimportuje


class ApiError(Exception):
    """API vrátilo chybu. V message je text pro uživatele (detail z odpovědi)."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def make_client(
    base_url: str | None = None, transport: httpx.BaseTransport | None = None
) -> httpx.Client:
    """Vytvoří httpx klienta. `transport` je jen pro testy (httpx.MockTransport)."""
    url = base_url or os.environ.get(API_URL_ENV_VAR, DEFAULT_API_URL)
    return httpx.Client(base_url=url, timeout=TIMEOUT_SECONDS, transport=transport)


def _raise_for_error(response: httpx.Response) -> None:
    """Když odpověď není 2xx, vyhoď ApiError se srozumitelnou zprávou."""

    if response.is_success:
        return

    try:
        detail = response.json()["detail"]
    except (ValueError, KeyError, TypeError):
        raise ApiError(response.status_code, response.text)

    if isinstance(detail, list) and detail:
        detail = detail[0].get("msg", str(detail[0]))
    raise ApiError(response.status_code, str(detail))


def search_contracts(client: httpx.Client, query: str) -> list[dict]:
    """Zavolá GET /search?q=... a vrátí seznam výsledků (pole "results")."""
    response = client.get("/search", params={"q": query})
    _raise_for_error(response)
    return response.json()["results"]


def get_contract(client: httpx.Client, contract_id: int) -> dict | None:
    """Zavolá GET /contracts/{id}. Vrátí slovník, nebo None, když smlouva neexistuje."""
    response = client.get(f"/contracts/{contract_id}")
    if response.status_code == 404:
        return None
    _raise_for_error(response)
    return response.json()



def download_contract(client: httpx.Client, contract_id: int) -> bytes | None:
    """Zavolá GET /contracts/{id}/file a vrátí obsah souboru, nebo None, když chybí."""
    response = client.get(f"/contracts/{contract_id}/file")
    if response.status_code == 404:
            return None
    _raise_for_error(response)
    return response.content


# ---------- upload ----------

@dataclass(frozen=True)
class UploadResult:
    contract: dict   # tělo odpovědi (ContractCreated: id, client_name, file_path, original_filename)
    created: bool    # True = 201, vznikla nová smlouva; False = 200, stejný obsah už v DB byl
    replayed: bool   # True = server tenhle klíč už zná a vrátil uloženou odpověď


def upload_contract(
    client: httpx.Client, filename: str, data: bytes, idempotency_key: str
) -> UploadResult:
    """Zavolá POST /contracts se souborem jako multipart a s hlavičkou Idempotency-Key."""
    response = client.post("/contracts", files= {"file" :(filename, data,"application/octet-stream")}, headers= {IDEMPOTENCY_HEADER: idempotency_key}, timeout = UPLOAD_TIMEOUT_SECONDS)
    _raise_for_error(response)

    cr = False

    if response.status_code == 201:
        cr = True

    repl = False

    if response.headers.get(REPLAY_HEADER) == "true" :
        repl = True


    return UploadResult(contract=response.json(), created= cr, replayed= repl)