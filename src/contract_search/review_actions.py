import sqlite3

from contract_search.audit import log_change
from contract_search.db import get_contract
from contract_search.normalize import name_key
from contract_search.review import ContractStatus, transition
from contract_search.review_rules import reasons_from_json

CORRECTABLE_FIELDS = ("client_name", "ico", "date")


class MissingClientName(ValueError):
    """Schválená smlouva bez jména by nešla nikdy najít."""

    def __init__(self):
        super().__init__("Smlouvu bez jména klienta nejde schválit, doplň ho")


def review_queue(conn: sqlite3.Connection) -> list[dict]:
    """Smlouvy ve stavu needs_review, nejstarší první.

    Vrací [{"id": 4, "client_name": None, "review_reasons": [ReviewReason, ...]}, ...]
    """
    rows = conn.execute(
        "SELECT id, client_name, review_reasons FROM contracts "
        "WHERE status = ? ORDER BY id",
        (ContractStatus.NEEDS_REVIEW.value,),
    )
    return [
        {"id": cid, "client_name": name, "review_reasons": reasons_from_json(reasons)}
        for cid, name, reasons in rows
    ]


def approve(
    conn: sqlite3.Connection, contract_id: int, user: str, corrections: dict | None = None
) -> dict:
    """Schválí smlouvu, případně s opravou údajů, a vrátí ji (jako get_contract).

    corrections obsahuje jen pole, která člověk poslal, např. {"client_name": "Jana Nováková"}.
    Pole, které v corrections není, zůstane beze změny.
    """
    corrections = corrections or {}
    with conn:
        # Přechod jako první: ohlídá id i stav a zamkne databázi pro zápis, takže
        # smlouvu načtenou pod ním už nikdo jiný nezmění.
        transition(conn, contract_id, ContractStatus.APPROVED)
        contract = get_contract(conn, contract_id)

        changes = {}
        for field in CORRECTABLE_FIELDS:
            if field in corrections and corrections[field] != contract[field]:
                changes[field] = {"old": contract[field], "new": corrections[field]}
                contract[field] = corrections[field]

        name = contract["client_name"]
        if not name or not name.strip():
            raise MissingClientName()  # rollback vrátí i přechod

        conn.execute(
            "UPDATE contracts SET client_name = ?, name_key = ?, ico = ?, date = ? "
            "WHERE id = ?",
            (name, name_key(name), contract["ico"], contract["date"], contract_id),
        )
        log_change(conn, contract_id, user, ContractStatus.APPROVED.value, changes)
    return contract


def reject(conn: sqlite3.Connection, contract_id: int, user: str, note: str) -> dict:
    """Zamítne smlouvu s poznámkou proč a vrátí ji."""

    with conn:
        transition(conn, contract_id, ContractStatus.REJECTED)
        log_change(conn=conn, contract_id=contract_id, user= user, note=note, action="rejected" )
        contract = get_contract(conn=conn, contract_id=contract_id)

    return contract
