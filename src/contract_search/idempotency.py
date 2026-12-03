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
        status_code    INTEGER,
        response_body  TEXT,
        created_at     TEXT NOT NULL
    )"""

@dataclass(frozen=True)
class StoredResponse:
    """Jeden řádek z tabulky idempotency_keys (něco jako Java record)."""

    key: str
    request_hash: str
    status_code: int | None
    response_body: str | None # JSON jako text, přesně to, co šlo klientovi
    created_at: str

    @property
    def in_progress(self) -> bool:
        return self.response_body is None

def ensure_table(conn: sqlite3.Connection) -> None:
    """Vytvoří tabulku idempotency_keys, pokud ještě není.

    Starou tabulku s NOT NULL u status_code smaže – je to jen 24h cache odpovědí.
    """
    cur = conn.cursor()

    cur.execute("PRAGMA table_info(idempotency_keys)")
    rows = cur.fetchall()
    for row in rows:
        if row[1] == "status_code" and row[3] == 1:
            conn.execute("DROP TABLE idempotency_keys")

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

def reserve_key(conn: sqlite3.Connection, key: str, request_hash: str) -> StoredResponse | None:
    """Pokusí se klíč zarezervovat.
    """
    try:
         conn.execute("""INSERT INTO idempotency_keys (key, request_hash, status_code, response_body, created_at) 
                            VALUES (?, ?, ?, ?, ?)""",
                            (key, request_hash, None, None, datetime.now(timezone.utc).isoformat()))    
         conn.commit()
         return None
    except sqlite3.IntegrityError:
         return find_response(conn, key)



def complete_key(conn: sqlite3.Connection, key: str, status_code: int, response_body: str) -> None:
    """Doplní k rezervaci hotovou odpověď."""
    conn.execute("""UPDATE idempotency_keys SET status_code = ?, response_body = ? WHERE key = ?
    AND status_code IS NULL""", (status_code, response_body, key))
    conn.commit()


def release_key(conn: sqlite3.Connection, key: str) -> None:
    """Zruší rezervaci, když zpracování selhalo – klient pak smí poslat
    opravený požadavek se stejným klíčem. Hotovou odpověď nemaže.
    """
    conn.execute("""DELETE from idempotency_keys WHERE key = ? AND status_code IS NULL""",(key,))
    conn.commit()

