"""
Den 6 – Idempotency-Key: opakovaný POZADAVEK nevytvoří nic nového.

Rozdíl proti dni 5:
- content_hash (den 5) chrání před duplicitním SOUBOREM – i když přijde
  jindy, od jiného klienta, s jiným názvem.
- Idempotency-Key (dnes) chrání před duplicitním POŽADAVKEM – klient
  nedostal odpověď (timeout, výpadek sítě), tak stejný požadavek pošle znovu
  se stejným klíčem. Server pozná opakování a vrátí PŮVODNÍ odpověď
  (stejný status, stejné tělo), místo aby operaci prováděl znovu.

Klíč generuje klient (typicky uuid4) – jen klient ví, že jde o opakovaný
pokus téhož záměru, a ne o nový upload.

Tři situace (IETF draft „The Idempotency-Key HTTP Header Field“):
    nový klíč                    → zpracuj normálně a odpověď ulož
    známý klíč + stejný požadavek → vrať uloženou odpověď (+ hlavička Idempotent-Replayed: true)
    známý klíč + jiný požadavek   → 422, klient klíč použil pro něco jiného

Analogie z Javy: je to cache výsledku metody podle klíče, ale perzistentní
(přežije restart) a s kontrolou, že se klíč nepoužil pro jiné argumenty.

------------------------------------------------------------------------
TODO 6 – napojení v api.py (dělej až po TODO 1–5, testy ti řeknou kdy):

    1. Do signatury upload_contract přidej hlavičku:
           idempotency_key: Annotated[
               str | None, Header(alias="Idempotency-Key", min_length=1, max_length=255)
           ] = None
       (import Header z fastapi). Bez hlavičky se vše chová jako v den 5.

    2. Hned po přečtení dat (data = file.file.read()), PŘED validací souboru:
           - když klíč přišel, spočítej request_fingerprint(...)
           - najdi uloženou odpověď přes find_response(...)
           - jiný fingerprint → HTTPException 422 s rozumnou zprávou
           - stejný fingerprint → vrať replay_response(stored)

       Proč před validací? Když už je odpověď uložená, nic dalšího se dělat
       nemá. (Validace ale stejně proběhla při prvním pokusu.)

    3. Na konci obou úspěšných větví (200 i 201) – když klíč přišel – odpověď
       ulož přes save_response(...), a teprve pak ji vrať.
       Tip: tělo jako JSON text získáš z Pydantic modelu: model.model_dump_json()
       a status 200/201 znáš (201 je výchozí, 200 jsi nastavila přes response).

    Chyby (400, 413, 415) se NEUKLÁDAJÍ: klient může soubor opravit a poslat
    ho znovu se stejným klíčem. (Stripe to dělá stejně u chyb validace.)
------------------------------------------------------------------------
"""
import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Response

REPLAY_HEADER = "Idempotent-Replayed"

CREATE_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS idempotency_keys (
        key            TEXT PRIMARY KEY,
        request_hash   TEXT NOT NULL,
        status_code    INTEGER NOT NULL,
        response_body  TEXT NOT NULL,
        created_at     TEXT NOT NULL
    )"""


@dataclass(frozen=True)
class StoredResponse:
    """Jeden řádek z tabulky idempotency_keys (něco jako Java record)."""

    key: str
    request_hash: str
    status_code: int
    response_body: str  # JSON jako text, přesně to, co šlo klientovi
    created_at: str


def ensure_table(conn: sqlite3.Connection) -> None:
    """Vytvoří tabulku idempotency_keys, pokud ještě není. """
    conn.execute(CREATE_TABLE_SQL)
    

def request_fingerprint(filename: str, data: bytes) -> str:
    """Otisk požadavku: SHA-256 z názvu souboru A obsahu.
    """
  
    h = hashlib.sha256()
    h.update(filename.encode())
    h.update(b"\0")
    h.update(data)
    return h.hexdigest() 



def find_response(conn: sqlite3.Connection, key: str) -> StoredResponse | None:
    """Vrátí uloženou odpověď pro klíč, nebo None."""
    row = conn.execute(
                "SELECT key, request_hash, status_code, response_body, created_at FROM idempotency_keys WHERE key = ?",
                (key,),
            ).fetchone()
    if row is None:
        return None

    return StoredResponse(*row)


def save_response(
    conn: sqlite3.Connection,
    key: str,
    request_hash: str,
    status_code: int,
    response_body: str,
) -> None:
    """Uloží odpověď ke klíči. created_at = teď v UTC jako ISO řetězec.
    """
    conn.execute("""INSERT INTO idempotency_keys (key, request_hash, status_code, response_body, created_at) 
                    VALUES (?, ?, ?, ?, ?)""",
                    (key, request_hash, status_code, response_body,datetime.now(timezone.utc).isoformat()))

    conn.commit()



def replay_response(stored: StoredResponse) -> Response:
    """Postaví HTTP odpověď z uloženého záznamu."""
    return Response(content= stored.response_body, status_code= stored.status_code, media_type="application/json", 
                    headers={REPLAY_HEADER: "true"})



def purge_older_than(conn: sqlite3.Connection, hours: int = 24) -> int:
    """Smaže klíče starší než `hours` hodin a vrátí počet smazaných.
    """
    mazani = datetime.now(timezone.utc) - timedelta(hours=hours)
    cursor = conn.execute("DELETE FROM idempotency_keys WHERE created_at < ?", (mazani.isoformat(),))
    conn.commit()
    return cursor.rowcount