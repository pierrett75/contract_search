"""Stavový automat: povolené přechody, transition() a stav v databázi."""
import sqlite3
from pathlib import Path

import pytest

from contract_search import db, review
from contract_search.db import get_contract, get_db, ingest_file
from contract_search.review import (
    ALLOWED_TRANSITIONS,
    ContractNotFound,
    ContractStatus,
    InvalidTransition,
    can_transition,
    get_status,
    transition,
)

SAMPLE = Path(__file__).parent / "sample_contracts" / "smlouva_01.txt"

UPLOADED = ContractStatus.UPLOADED
EXTRACTED = ContractStatus.EXTRACTED
NEEDS_REVIEW = ContractStatus.NEEDS_REVIEW
APPROVED = ContractStatus.APPROVED
REJECTED = ContractStatus.REJECTED

ALLOWED = {
    (UPLOADED, EXTRACTED),
    (EXTRACTED, NEEDS_REVIEW),
    (EXTRACTED, APPROVED),
    (NEEDS_REVIEW, APPROVED),
    (NEEDS_REVIEW, REJECTED),
}
ALL_PAIRS = [(a, b) for a in ContractStatus for b in ContractStatus]


@pytest.fixture
def conn():
    """Malá tabulka jen s id a status, aby šel stavový automat testovat bez schématu z db.py."""
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE contracts (id INTEGER PRIMARY KEY, status TEXT NOT NULL)")
    yield c
    c.close()


def add(conn, status: ContractStatus) -> int:
    contract_id = conn.execute(
        "INSERT INTO contracts (status) VALUES (?)", (status.value,)
    ).lastrowid
    conn.commit()
    return contract_id


# ---------- tabulka přechodů a can_transition ----------

def test_every_status_is_in_table():
    assert set(ALLOWED_TRANSITIONS) == set(ContractStatus)


@pytest.mark.parametrize(
    ("current", "new"), ALL_PAIRS, ids=[f"{a.value}-{b.value}" for a, b in ALL_PAIRS]
)
def test_can_transition(current, new):
    assert can_transition(current, new) is ((current, new) in ALLOWED)


# ---------- get_status ----------

def test_get_status_returns_enum(conn):
    status = get_status(conn, add(conn, NEEDS_REVIEW))
    assert isinstance(status, ContractStatus), "z databáze přišel text, převeď ho na enum"
    assert status is NEEDS_REVIEW


def test_get_status_unknown_id(conn):
    with pytest.raises(ContractNotFound):
        get_status(conn, 999)


# ---------- transition ----------

def test_transition_changes_only_that_contract(conn):
    first, second = add(conn, EXTRACTED), add(conn, EXTRACTED)
    transition(conn, first, APPROVED)
    assert get_status(conn, first) is APPROVED
    assert get_status(conn, second) is EXTRACTED


def test_rejected_cannot_be_approved(conn):
    """Hlavní test dne."""
    contract_id = add(conn, REJECTED)
    with pytest.raises(InvalidTransition) as err:
        transition(conn, contract_id, APPROVED)
    assert (err.value.current, err.value.new) == (REJECTED, APPROVED)
    assert get_status(conn, contract_id) is REJECTED


def test_transition_unknown_id(conn):
    with pytest.raises(ContractNotFound):
        transition(conn, 999, APPROVED)


def test_transition_does_not_commit(conn):
    contract_id = add(conn, EXTRACTED)
    transition(conn, contract_id, APPROVED)
    conn.rollback()
    assert get_status(conn, contract_id) is EXTRACTED, "commit patří volajícímu"


def test_transition_loses_race(conn, monkeypatch):
    """Kolega smlouvu zamítl těsně potom, co jsme si přečetli needs_review."""
    contract_id = add(conn, REJECTED)
    real_get_status = review.get_status
    answers = [NEEDS_REVIEW]  # první čtení vrátí zastaralý stav, další už skutečný

    def stale_once(c, cid):
        return answers.pop() if answers else real_get_status(c, cid)

    monkeypatch.setattr(review, "get_status", stale_once)

    with pytest.raises(InvalidTransition) as err:
        transition(conn, contract_id, APPROVED)
    assert err.value.current is REJECTED, "chyba má nést skutečný stav, ne ten zastaralý"
    assert real_get_status(conn, contract_id) is REJECTED


# ---------- sloupec status v db.py ----------

def test_new_row_starts_as_uploaded():
    c = get_db(":memory:")
    contract_id = c.execute("INSERT INTO contracts (file_path) VALUES ('a.txt')").lastrowid
    assert get_status(c, contract_id) is UPLOADED
    c.close()


def test_migration_marks_old_contracts_as_extracted(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE contracts (id INTEGER PRIMARY KEY, file_path TEXT UNIQUE, "
        "client_name TEXT, name_key TEXT, ico TEXT, date TEXT, full_text TEXT, "
        "content_hash TEXT)"
    )
    old.execute("INSERT INTO contracts (file_path) VALUES ('stara.txt')")
    old.commit()
    old.close()

    get_db(path).close()

    c = get_db(path)  # nové spojení: vidí jen to, co se opravdu commitlo
    assert get_status(c, 1) is EXTRACTED
    transition(c, 1, APPROVED)
    c.commit()
    c.close()

    c = get_db(path)
    assert get_status(c, 1) is APPROVED, "UPDATE smí proběhnout jen při přidání sloupce"
    c.close()


def test_ingest_works_in_migrated_database(tmp_path):
    """Migrovaná databáze se musí chovat stejně jako nově založená."""
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE contracts (id INTEGER PRIMARY KEY, file_path TEXT UNIQUE, "
        "client_name TEXT, name_key TEXT, ico TEXT, date TEXT, full_text TEXT, "
        "content_hash TEXT)"
    )
    old.commit()
    old.close()

    c = get_db(path)
    contract_id = ingest_file(SAMPLE, c)
    assert get_status(c, contract_id) is EXTRACTED
    c.close()


# ---------- ingest_file ----------

def test_ingested_contract_is_extracted():
    c = get_db(":memory:")
    contract_id = ingest_file(SAMPLE, c)
    assert get_contract(c, contract_id)["status"] == "extracted"
    assert not c.in_transaction, "na konci ingest_file chybí commit"
    c.close()


def test_failed_transition_leaves_no_contract(monkeypatch):
    """INSERT a změna stavu jsou jedna transakce."""
    c = get_db(":memory:")

    def broken(*args, **kwargs):
        raise RuntimeError("spadlo uprostřed")

    # raising=False: dokud transition v db.py neimportuješ, test selže až na dalším řádku
    monkeypatch.setattr(db, "transition", broken, raising=False)
    with pytest.raises(RuntimeError):
        ingest_file(SAMPLE, c)

    c.commit()  # přesně tohle udělá release_key v upload_contract
    assert c.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 0
    c.close()


# ---------- API ----------

def test_detail_shows_status(client):
    r = client.get("/contracts/1")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "extracted"


def test_openapi_lists_all_statuses(client):
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    assert schemas["ContractStatus"]["enum"] == [s.value for s in ContractStatus]
