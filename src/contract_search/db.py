import sqlite3
from pathlib import Path

from contract_search.idempotency import ensure_table
from contract_search.loaders import IMAGE_EXT, load_document
from contract_search.metadata import extract_metadata
from contract_search.normalize import name_key
from contract_search.storage import content_hash
from contract_search.review import ContractStatus, transition
from contract_search.review_rules import evaluate, reasons_from_json, reasons_to_json

DB_PATH = "contracts.db"
COLUMNS = (
    "id", "file_path", "client_name", "ico", "date", "full_text", "content_hash", "status", "review_reasons"
)


def get_db(path: str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS contracts (
            id          INTEGER PRIMARY KEY,
            file_path   TEXT UNIQUE,
            client_name TEXT,
            name_key    TEXT,
            ico         TEXT,
            date        TEXT,
            full_text   TEXT,
            content_hash TEXT,
            status TEXT NOT NULL DEFAULT 'uploaded',
            review_reasons TEXT NOT NULL DEFAULT '[]'
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_name_key ON contracts(name_key)")
    _migrate(conn)
    # Unikátní index = pojistka v databázi: i kdyby se kód spletl,
    # dva řádky se stejným hashem SQLite neuloží (IntegrityError).
    # Víc NULL hodnot unikátní index v SQLite povoluje.
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_content_hash ON contracts(content_hash)"
    )
    ensure_table(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Doplní sloupce, které ve starší databázi chybí."""
    rows = conn.execute("PRAGMA table_info(contracts)")
    names = set()
    for row in rows:
        names.add(row[1])

    if "content_hash" not in names:
         conn.execute("ALTER TABLE contracts ADD COLUMN content_hash TEXT")

    if "status" not in names:
        conn.execute(
            "ALTER TABLE contracts ADD COLUMN status TEXT NOT NULL DEFAULT 'uploaded'"
        )
        # Staré smlouvy už extrakcí prošly, 'uploaded' by o nich nebyla pravda.
        conn.execute("UPDATE contracts SET status = 'extracted'")
        conn.commit()

    if "review_reasons" not in names:
        conn.execute(
            "ALTER TABLE contracts ADD COLUMN review_reasons TEXT NOT NULL DEFAULT '[]'"
        )
        conn.commit()


def ingest_folder(folder: str, conn: sqlite3.Connection) -> None:
    for path in sorted(Path(folder).iterdir()):
        if path.suffix.lower() not in {".txt", ".pdf"} | IMAGE_EXT:
            continue
        contract_id = ingest_file(path, conn)
        print(f"  {path.name:30} -> {contract_id}")


def find_by_hash(conn: sqlite3.Connection, content_hash: str) -> int | None:
    """Vrátí id smlouvy s tímto hashem obsahu, nebo None."""

    row = conn.execute(
            "SELECT id FROM contracts WHERE content_hash = ?",
            (content_hash,),
        ).fetchone()
    if row is None:
        return None
    return row[0]


def known_clients(conn: sqlite3.Connection) -> dict[str, str]:
    """Vrátí {name_key: client_name} jen ze smluv, jejichž jméno nečeká na kontrolu."""
    rows = conn.execute(
        "SELECT name_key, client_name FROM contracts "
        "WHERE client_name IS NOT NULL AND name_key IS NOT NULL "
        "AND status IN (?, ?)",
        (ContractStatus.EXTRACTED.value, ContractStatus.APPROVED.value),
    ).fetchall()
    return {key: name for key, name in rows}


def ingest_file(path: Path, conn: sqlite3.Connection) -> int:
    """Načte jeden soubor, uloží ho do DB a vrátí id smlouvy.

    Když už smlouva se stejným obsahem v DB je, nic nového nevytvoří
    a vrátí id té existující.
    """

    existing_hash = content_hash(path.read_bytes())
    existing_id = find_by_hash(conn=conn, content_hash=existing_hash)
    if existing_id is not None:
        return existing_id
    loaded_document = load_document(path)
    meta = extract_metadata(loaded_document.text)
    key = name_key(meta["client_name"]) if meta["client_name"] else None
    # Pravidla PŘED INSERTem: jinak by se smlouva našla mezi známými klienty sama.
    reasons = evaluate(
        meta["client_name"], loaded_document.ocr_confidence, known_clients(conn)
    )
    # INSERT i změna stavu jsou jedna transakce: `with conn:` na konci bloku
    # commitne, při výjimce udělá rollback (podobně jako @Transactional).
    with conn:
        cursor = conn.execute(
            """INSERT INTO contracts
            (file_path, client_name, name_key, ico, date, full_text, content_hash, review_reasons)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(path), meta["client_name"], key, meta["ico"], meta["date"],
                loaded_document.text, existing_hash, reasons_to_json(reasons),
            ),
        )
        contract_id = cursor.lastrowid
        transition(conn, contract_id, ContractStatus.EXTRACTED)
        if reasons:
            transition(conn, contract_id, ContractStatus.NEEDS_REVIEW)

    return contract_id


def get_contract(conn: sqlite3.Connection, contract_id: int) -> dict | None:
    row = conn.execute(
        f"SELECT {', '.join(COLUMNS)} FROM contracts WHERE id = ?",
        (contract_id,),
    ).fetchone()
    if row is None:
        return None
    contract = dict(zip(COLUMNS, row))
    contract["review_reasons"] = reasons_from_json(contract["review_reasons"])
    return contract


def _fetch_dicts(cursor: sqlite3.Cursor) -> list[dict]:
    """Převede řádky z kurzoru na slovníky {název sloupce: hodnota}."""
    names = [col[0] for col in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def find_by_name_key(conn: sqlite3.Connection, key: str) -> list[dict]:
    """Smlouvy s přesně tímto klíčem jména (využije index idx_name_key)."""
    return _fetch_dicts(conn.execute(
        "SELECT id, file_path, client_name, full_text FROM contracts WHERE name_key = ?",
        (key,),
    ))


def find_fuzzy_candidates(conn: sqlite3.Connection, exclude_key: str) -> list[dict]:
    """Všechny ostatní smlouvy se známým klientem, i s jejich name_key pro porovnání."""
    return _fetch_dicts(conn.execute(
        "SELECT id, file_path, client_name, name_key, full_text FROM contracts "
        "WHERE name_key IS NOT NULL AND name_key != ?",
        (exclude_key,),
    ))
