"""Stavový automat smlouvy.

    uploaded ──> extracted ──> needs_review ──> approved
                     │              └─────────> rejected
                     └────────────────────────> approved

Stav se nikdy nemění přímým UPDATE odjinud, vždycky jen přes transition().
Díky tomu jsou pravidla na jednom místě a nejde je obejít omylem.

Analogie z Javy: ContractStatus je enum, ALLOWED_TRANSITIONS je
Map<ContractStatus, Set<ContractStatus>>.

Modul schválně neimportuje nic z db.py: db.py importuje jeho, opačně by vznikl
kruhový import.
"""
import sqlite3
from enum import Enum


class ContractStatus(str, Enum):
    """`str` navíc = hodnota jde rovnou uložit do SQLite i vrátit jako JSON."""

    UPLOADED = "uploaded"
    EXTRACTED = "extracted"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    REJECTED = "rejected"


class ContractNotFound(LookupError):
    """Smlouva s tímto id neexistuje."""


class InvalidTransition(ValueError):
    """Pokus o nepovolený přechod. Oba stavy si nese s sebou (API z nich složí 409)."""

    def __init__(self, current: ContractStatus, new: ContractStatus):
        super().__init__(f"Přechod {current.value} → {new.value} není povolený")
        self.current = current
        self.new = new


ALLOWED_TRANSITIONS: dict[ContractStatus, set[ContractStatus]] = {
    ContractStatus.UPLOADED: {ContractStatus.EXTRACTED},
    ContractStatus.EXTRACTED: {ContractStatus.NEEDS_REVIEW, ContractStatus.APPROVED},
    ContractStatus.NEEDS_REVIEW: {ContractStatus.APPROVED, ContractStatus.REJECTED},
    ContractStatus.APPROVED: set(),
    ContractStatus.REJECTED: set(),
}


def can_transition(current: ContractStatus, new: ContractStatus) -> bool:
    """Smí se z `current` do `new`? Jen čte tabulku, do databáze nesahá."""
    return new in ALLOWED_TRANSITIONS[current]


def get_status(conn: sqlite3.Connection, contract_id: int) -> ContractStatus:
    """Vrátí současný stav smlouvy. Neexistující id → ContractNotFound."""
    row = conn.execute(
        "SELECT status FROM contracts WHERE id = ?", (contract_id,)
    ).fetchone()
    if row is None:
        raise ContractNotFound(f"Smlouva {contract_id} neexistuje")
    return ContractStatus(row[0])


def transition(
    conn: sqlite3.Connection, contract_id: int, new_status: ContractStatus
) -> None:
    """Přepne smlouvu do nového stavu, nebo vyhodí InvalidTransition.

    NEcommituje. Commit dělá volající, aby změna stavu a věci okolo ní
    (INSERT smlouvy, později zápis do audit_log) platily buď všechny,
    nebo žádná.
    """
    current = get_status(conn, contract_id)
    if not can_transition(current, new_status):
        raise InvalidTransition(current, new_status)

    # Optimistic locking (v JPA @Version): UPDATE projde, jen pokud stav
    # pořád odpovídá tomu, co jsme přečetli.
    cursor = conn.execute(
        "UPDATE contracts SET status = ? WHERE id = ? AND status = ?",
        (new_status.value, contract_id, current.value),
    )
    if cursor.rowcount == 0:
        # Stav mezitím změnil někdo jiný.
        raise InvalidTransition(get_status(conn, contract_id), new_status)