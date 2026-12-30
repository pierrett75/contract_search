"""Audit log: kdo, kdy a co se smlouvou udělal.

Do tabulky se jen přidává, záznam se nikdy nemění ani nemaže. Sloupec status
u smlouvy říká, jaký stav platí teď; audit_log říká, jak k němu došlo.
"""
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

SYSTEM_USER = "system"  # rozhodl program, ne člověk

CREATE_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS audit_log (
        id          INTEGER PRIMARY KEY,
        contract_id INTEGER NOT NULL,
        user        TEXT NOT NULL,
        action      TEXT NOT NULL,
        changes     TEXT NOT NULL DEFAULT '{}',
        note        TEXT,
        created_at  TEXT NOT NULL
    )"""


@dataclass(frozen=True)
class AuditEntry:
    contract_id: int
    user: str
    action: str
    changes: dict  # {"client_name": {"old": "Navaková", "new": "Nováková"}}
    note: str | None
    created_at: str


def ensure_audit_table(conn: sqlite3.Connection) -> None:
    conn.execute(CREATE_TABLE_SQL)


def log_change(
    conn: sqlite3.Connection,
    contract_id: int,
    user: str,
    action: str,
    changes: dict | None = None,
    note: str | None = None,
) -> None:
    """Přidá záznam. created_at = teď v UTC jako ISO řetězec.

    NEcommituje, stejně jako transition(): záznam musí být ve stejné transakci
    jako změna, kterou popisuje.
    """

    if not changes:
        changes = {}

    
    conn.execute(
            """INSERT INTO audit_log
            (contract_id, user, action, changes, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (
                contract_id, user, action, json.dumps(obj=changes, ensure_ascii=False), note, datetime.now(timezone.utc).isoformat()
            ),
        )
    
       


def read_log(conn: sqlite3.Connection, contract_id: int) -> list[AuditEntry]:
    """Historie jedné smlouvy od nejstaršího záznamu."""
    rows = conn.execute(
        "SELECT contract_id, user, action, changes, note, created_at "
        "FROM audit_log WHERE contract_id = ? ORDER BY id",
        (contract_id,),
    )
    return [AuditEntry(cid, u, a, json.loads(ch), n, t) for cid, u, a, ch, n, t in rows]
