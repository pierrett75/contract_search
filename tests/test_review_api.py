"""Fronta ke kontrole, schválení, zamítnutí a audit log."""
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from contract_search import review_actions
from contract_search.audit import SYSTEM_USER, log_change, read_log
from contract_search.db import get_contract, get_db, ingest_file
from contract_search.review import ContractNotFound, ContractStatus, InvalidTransition
from contract_search.review_actions import (
    MissingClientName,
    approve,
    reject,
    review_queue,
)
from contract_search.review_rules import ReviewCode
from contract_search.search import search

SAMPLE = Path(__file__).parent / "sample_contracts" / "smlouva_01.txt"  # Jana Nováková
USER = "pierrett"


@pytest.fixture
def conn():
    c = get_db(":memory:")
    yield c
    c.close()


@pytest.fixture
def add(conn, tmp_path):
    """add("text smlouvy") → id nově nahrané smlouvy."""
    def _add(text: str) -> int:
        path = tmp_path / f"{len(list(tmp_path.iterdir()))}.txt"
        path.write_text(text, encoding="utf-8")
        return ingest_file(path, conn)
    return _add


def status(conn, contract_id: int) -> str:
    return get_contract(conn, contract_id)["status"]


def test_log_change(conn):
    changes = {"client_name": {"old": None, "new": "Jana Nováková"}}
    log_change(conn, 7, USER, "approved", changes, note="ze skenu")
    log_change(conn, 7, USER, "rejected")
    log_change(conn, 8, USER, "approved")

    first, second = read_log(conn, 7)
    assert (first.user, first.action, first.changes, first.note) == (
        USER, "approved", changes, "ze skenu")
    assert datetime.fromisoformat(first.created_at).tzinfo is not None, "čas ulož v UTC"
    assert (second.changes, second.note) == ({}, None)


def test_log_change_does_not_commit(conn):
    log_change(conn, 7, USER, "approved")
    conn.rollback()
    assert read_log(conn, 7) == []


def test_queue_is_oldest_first_with_reasons(conn, add):
    first = add("Smlouva bez jmena")
    second = add("Jina smlouva bez jmena")
    ingest_file(SAMPLE, conn)  # v pořádku, do fronty nepatří

    queue = review_queue(conn)
    assert [item["id"] for item in queue] == [first, second]
    assert set(queue[0]) == {"id", "client_name", "review_reasons"}
    assert [r.code for r in queue[0]["review_reasons"]] == [ReviewCode.MISSING_NAME]



def test_approve_with_correction(conn, add):
    contract_id = add("Smlouva bez jmena")
    result = approve(conn, contract_id, USER, {"client_name": "Karel Vomáčka"})

    assert (result["status"], result["client_name"]) == ("approved", "Karel Vomáčka")
    assert contract_id in [r["id"] for r in search("Vomacka", conn)], "chybí nový name_key?"
    entry = read_log(conn, contract_id)[-1]
    assert (entry.user, entry.action) == (USER, "approved")
    assert entry.changes == {"client_name": {"old": None, "new": "Karel Vomáčka"}}
    assert not conn.in_transaction, "chybí commit"


def test_approve_logs_only_real_changes(conn, add):
    contract_id = add("Smlouva bez jmena")
    approve(conn, contract_id, USER, {"client_name": "Karel Vomáčka", "ico": None})
    assert set(read_log(conn, contract_id)[-1].changes) == {"client_name"}


def test_approve_keeps_fields_that_were_not_sent(conn, add):
    contract_id = add("Klient: , IČO: 12345678\nDatum uzavření: 5. 3. 2024")
    result = approve(conn, contract_id, USER, {"client_name": "Karel Vomáčka"})
    assert (result["ico"], result["date"]) == ("12345678", "2024-03-05")


@pytest.mark.parametrize("corrections", [None, {}, {"client_name": "  "}])
def test_approve_without_name_changes_nothing(conn, add, corrections):
    contract_id = add("Smlouva bez jmena")
    before = read_log(conn, contract_id)
    with pytest.raises(MissingClientName):
        approve(conn, contract_id, USER, corrections)
    assert status(conn, contract_id) == "needs_review"
    assert read_log(conn, contract_id) == before


def test_approve_twice(conn, add):
    contract_id = add("Smlouva bez jmena")
    approve(conn, contract_id, USER, {"client_name": "Karel Vomáčka"})
    with pytest.raises(InvalidTransition):
        approve(conn, contract_id, "kolega", {"client_name": "Někdo Jiný"})
    assert get_contract(conn, contract_id)["client_name"] == "Karel Vomáčka"


def test_approve_unknown_id(conn):
    with pytest.raises(ContractNotFound):
        approve(conn, 999, USER)


def test_no_change_without_audit(conn, add, monkeypatch):
    """Když se nepodaří zapsat audit, nesmí platit ani schválení."""
    contract_id = add("Smlouva bez jmena")

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(review_actions, "log_change", broken)
    with pytest.raises(sqlite3.OperationalError):
        approve(conn, contract_id, USER, {"client_name": "Karel Vomáčka"})

    conn.commit()
    contract = get_contract(conn, contract_id)
    assert (contract["status"], contract["client_name"]) == ("needs_review", None)



def test_reject(conn, add):
    contract_id = add("Smlouva bez jmena")
    assert reject(conn, contract_id, USER, "není to smlouva")["status"] == "rejected"
    entry = read_log(conn, contract_id)[-1]
    assert (entry.user, entry.action, entry.note) == (USER, "rejected", "není to smlouva")
    assert review_queue(conn) == []
    assert not conn.in_transaction


def test_rejected_cannot_be_approved(conn, add):
    contract_id = add("Smlouva bez jmena")
    reject(conn, contract_id, USER, "není to smlouva")
    with pytest.raises(InvalidTransition):
        approve(conn, contract_id, USER, {"client_name": "Karel Vomáčka"})


# ---------- automatické rozhodnutí ----------

def test_clean_contract_is_approved_by_system(conn):
    contract_id = ingest_file(SAMPLE, conn)
    assert status(conn, contract_id) == "approved"
    assert [(e.user, e.action) for e in read_log(conn, contract_id)] == [
        (SYSTEM_USER, "approved")]


def test_doubtful_contract_is_logged_too(conn, add):
    contract_id = add("Smlouva bez jmena")
    assert [(e.user, e.action) for e in read_log(conn, contract_id)] == [
        (SYSTEM_USER, "needs_review")]


def test_old_extracted_contracts_are_decided(tmp_path):
    """Smlouvy z doby před pravidly by jinak zůstaly v extracted a hledání by je nenašlo."""
    path = str(tmp_path / "old.db")
    old = get_db(path)
    old.executemany(
        "INSERT INTO contracts (file_path, client_name, name_key, status) "
        "VALUES (?, ?, ?, 'extracted')",
        [("1.txt", "Jana Nováková", "novak"),
         ("2.txt", "Jana Navaková", "navak"),
         ("3.txt", None, None)],
    )
    old.commit()
    old.close()

    get_db(path).close()
    c = get_db(path)  # nové spojení: vidí jen to, co se commitlo; podruhé se nic nemění
    assert [status(c, i) for i in (1, 2, 3)] == ["approved", "needs_review", "needs_review"]
    assert [r.code for r in get_contract(c, 2)["review_reasons"]] == [ReviewCode.SIMILAR_CLIENT]
    assert [len(read_log(c, i)) for i in (1, 2, 3)] == [1, 1, 1]
    c.close()



@pytest.mark.parametrize("query", ["Nováková", "Novvak"], ids=["presna", "fuzzy"])
@pytest.mark.parametrize("state", list(ContractStatus))
def test_search_returns_only_approved(conn, query, state):
    conn.execute(
        "INSERT INTO contracts (file_path, client_name, name_key, full_text, status) "
        "VALUES ('x.txt', 'Jana Nováková', 'novak', '', ?)", (state.value,)
    )
    assert bool(search(query, conn)) is (state is ContractStatus.APPROVED)



HEADERS = {"X-User-Id": USER}


@pytest.fixture
def waiting(client) -> int:
    """Smlouva bez jména nahraná přes API, čeká na kontrolu."""
    files = {"file": ("bez.txt", b"Smlouva bez klienta", "text/plain")}
    return client.post("/contracts", files=files).json()["id"]


def test_api_fix_name_and_find_it(client, db_conn, waiting):
    """Oprava se promítne do hledání a je v auditu."""
    assert [item["id"] for item in client.get("/review/queue").json()] == [waiting]

    r = client.post(f"/contracts/{waiting}/approve", headers=HEADERS,
                    json={"client_name": "Karel Vomáčka", "date": "2024-03-05"})
    assert r.status_code == 200, r.text
    assert r.json() == {"id": waiting, "status": "approved", "client_name": "Karel Vomáčka",
                        "ico": None, "date": "2024-03-05"}

    assert client.get("/review/queue").json() == []
    hits = client.get("/search", params={"q": "Vomacka"}).json()["results"]
    assert [h["id"] for h in hits] == [waiting]
    entry = read_log(db_conn, waiting)[-1]
    assert (entry.user, entry.changes["client_name"]["new"]) == (USER, "Karel Vomáčka")


def test_api_reject(client, waiting):
    r = client.post(f"/contracts/{waiting}/reject", headers=HEADERS, json={"note": "omyl, faktura"})
    assert (r.status_code, r.json()["status"]) == (200, "rejected")


def test_api_reject_needs_note(client, waiting):
    r = client.post(f"/contracts/{waiting}/reject", headers=HEADERS, json={})
    assert r.status_code == 422


def test_api_requires_user(client, waiting):
    r = client.post(f"/contracts/{waiting}/approve", json={"client_name": "Karel Vomáčka"})
    assert r.status_code == 422, "bez X-User-Id nevíme, kdo rozhodl"


def test_api_unknown_contract_is_404(client):
    r = client.post("/contracts/999/approve", headers=HEADERS)
    assert (r.status_code, r.json()["detail"]) == (404, "Smlouva 999 neexistuje")


def test_api_already_decided_is_409(client):
    r = client.post("/contracts/1/approve", headers=HEADERS)
    assert r.status_code == 409
    assert "approved" in r.json()["detail"]


def test_api_approve_without_name_is_422(client, waiting):
    r = client.post(f"/contracts/{waiting}/approve", headers=HEADERS)
    assert r.status_code == 422
    assert "jména" in r.json()["detail"]


@pytest.mark.parametrize(
    "body", [{"status": "approved"}, {"ico": "123"}, {"date": "31. 2. 2024"}],
    ids=["cizi-pole", "kratke-ico", "spatne-datum"],
)
def test_api_invalid_corrections_are_422(client, waiting, body):
    r = client.post(f"/contracts/{waiting}/approve", headers=HEADERS, json=body)
    assert r.status_code == 422


# ---------- historie smlouvy ----------

def test_api_history(client, waiting):
    r = client.get(f"/contracts/{waiting}/history")
    assert r.status_code == 200, r.text
    assert [(e["user"], e["action"]) for e in r.json()] == [(SYSTEM_USER, "needs_review")]


def test_api_history_of_unknown_contract_is_404(client):
    """Prázdný seznam by tvrdil, že smlouva existuje a nic se s ní nestalo."""
    r = client.get("/contracts/999/history")
    assert (r.status_code, r.json()["detail"]) == (404, "Smlouva 999 neexistuje")
