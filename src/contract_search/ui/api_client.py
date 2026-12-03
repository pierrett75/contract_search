import os

import httpx

API_URL_ENV_VAR = "CONTRACTS_API_URL"
DEFAULT_API_URL = "http://localhost:8000"
TIMEOUT_SECONDS = 10.0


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
    """Když odpověď není 2xx, vyhoď ApiError se srozumitelnou zprávou.

    "detail" je u HTTPException řetězec, u validační chyby FastAPI (422)
    seznam slovníků – pak se vezme "msg" prvního. Bez JSONu se použije text.
    """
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
