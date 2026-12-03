"""Souběžné požadavky se stejným Idempotency-Key: 409 místo 500."""
import sqlite3
import threading

from contract_search import api
from contract_search.db import get_db
from contract_search.idempotency import (
    REPLAY_HEADER,
    complete_key,
    find_response,
    release_key,
    reserve_key,
)

DATA = b"Klient: Petr Soubezny\nSmlouva o dilo, den 7"
KEY = "9b7e5c1a-2d4f-4e6a-8c3b-1f0a9d8e7c62"


def count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM contracts").fetchone()[0]


def upload(client, name, data, key):
    return client.post(
        "/contracts",
        files={"file": (name, data, "text/plain")},
        headers={"Idempotency-Key": key},
    )


def test_old_table_with_not_null_is_recreated(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE idempotency_keys (key TEXT PRIMARY KEY, request_hash TEXT NOT NULL, "
        "status_code INTEGER NOT NULL, response_body TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    old.commit()
    old.close()

    conn = get_db(path)
    assert reserve_key(conn, KEY, "h") is None, "po migraci musí jít uložit rezervaci s NULL"
    complete_key(conn, KEY, 201, '{"id": 1}')
    conn.close()
    new_conn = get_db(path)
    response = find_response(new_conn, KEY)
    assert response.status_code == 201
    new_conn.close()


def test_first_reservation_wins():
    conn = get_db(":memory:")
    assert reserve_key(conn, KEY, "h") is None


def test_second_reservation_sees_in_progress():
    conn = get_db(":memory:")
    reserve_key(conn, KEY, "h")

    existing = reserve_key(conn, KEY, "h")

    assert existing is not None
    assert existing.in_progress
    assert existing.status_code is None


def test_completed_key_is_no_longer_in_progress():
    conn = get_db(":memory:")
    reserve_key(conn, KEY, "h")
    complete_key(conn, KEY, 201, '{"id": 1}')

    stored = find_response(conn, KEY)

    assert not stored.in_progress
    assert stored.status_code == 201
    assert stored.response_body == '{"id": 1}'


def test_release_frees_the_key():
    conn = get_db(":memory:")
    reserve_key(conn, KEY, "h")
    release_key(conn, KEY)
    assert find_response(conn, KEY) is None
    assert reserve_key(conn, KEY, "h") is None


def test_release_does_not_delete_finished_response():
    conn = get_db(":memory:")
    reserve_key(conn, KEY, "h")
    complete_key(conn, KEY, 201, '{"id": 1}')
    release_key(conn, KEY)
    assert find_response(conn, KEY) is not None


def test_key_in_progress_returns_409(client, db_conn):
    # Simulace: jiný požadavek se stejným klíčem právě běží.
    from contract_search.idempotency import request_fingerprint

    reserve_key(db_conn, KEY, request_fingerprint("smlouva.txt", DATA))
    before = count(db_conn)

    r = upload(client, "smlouva.txt", DATA, KEY)

    assert r.status_code == 409, r.text
    assert count(db_conn) == before


def test_misuse_is_422_even_while_in_progress(client, db_conn):
    reserve_key(db_conn, KEY, "uplne-jiny-otisk")
    r = upload(client, "smlouva.txt", DATA, KEY)
    assert r.status_code == 422, r.text


def test_failure_releases_reservation(client, db_conn):
    r = upload(client, "virus.exe", DATA, KEY)
    assert r.status_code == 415
    assert find_response(db_conn, KEY) is None, "po chybě musí rezervace zmizet"


def test_two_parallel_requests_one_201_one_409(client, db_conn, monkeypatch):
    """Opravdový souběh: první požadavek zastavíme uprostřed zpracování
    a mezitím pošleme druhý se stejným klíčem."""
    started = threading.Event()   # první požadavek je uvnitř zpracování
    proceed = threading.Event()   # pusť první požadavek dál
    real_ingest = api.ingest_file

    def slow_ingest(path, conn):
        started.set()
        proceed.wait(timeout=5)
        return real_ingest(path, conn)

    monkeypatch.setattr(api, "ingest_file", slow_ingest)
    before = count(db_conn)
    results = {}

    def first_request():
        results["first"] = upload(client, "smlouva.txt", DATA, KEY)

    t = threading.Thread(target=first_request)
    t.start()
    assert started.wait(timeout=5), "první požadavek se nedostal do ingest_file"

    second = upload(client, "smlouva.txt", DATA, KEY)
    proceed.set()
    t.join(timeout=5)
    first = results["first"]

    assert second.status_code == 409, second.text
    assert first.status_code == 201, first.text
    assert count(db_conn) == before + 1

    # Po dokončení už klíč není „zpracovává se“ → retry dostane uloženou odpověď.
    retry = upload(client, "smlouva.txt", DATA, KEY)
    assert retry.status_code == 201
    assert retry.headers.get(REPLAY_HEADER) == "true"
    assert retry.json() == first.json()
