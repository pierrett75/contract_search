"""Den 6 – Idempotency-Key: retry vrátí původní odpověď, zneužitý klíč 422."""
import json
import sqlite3
from pathlib import Path

import pytest

from contract_search.db import get_db
from contract_search.idempotency import (
    REPLAY_HEADER,
    StoredResponse,
    find_response,
    purge_older_than,
    replay_response,
    request_fingerprint,
    save_response,
)

DATA = b"Klient: Petr Idempotentni\nSmlouva o dilo, den 6"
OTHER_DATA = b"Klient: Eva Jina\nUplne jina smlouva"
SAMPLE = Path(__file__).parent / "sample_contracts" / "smlouva_01.txt"
KEY = "3f1c2a9e-6b1d-4f7a-9a51-0c2d7e8b4a10"  # tak vypadá uuid4 od klienta


def count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM contracts").fetchone()[0]


def upload(client, name, data, key=None):
    headers = {"Idempotency-Key": key} if key is not None else {}
    return client.post(
        "/contracts", files={"file": (name, data, "text/plain")}, headers=headers
    )


# ---------- TODO 1: tabulka ----------

def test_get_db_creates_idempotency_table():
    conn = get_db(":memory:")
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "idempotency_keys" in tables


def test_get_db_twice_does_not_fail(tmp_path):
    path = str(tmp_path / "x.db")
    get_db(path).close()
    get_db(path).close()


# ---------- TODO 2: otisk požadavku ----------

def test_fingerprint_is_stable():
    assert request_fingerprint("a.txt", DATA) == request_fingerprint("a.txt", DATA)
    assert len(request_fingerprint("a.txt", DATA)) == 64


def test_fingerprint_depends_on_content():
    assert request_fingerprint("a.txt", DATA) != request_fingerprint("a.txt", OTHER_DATA)


def test_fingerprint_depends_on_filename():
    assert request_fingerprint("a.txt", DATA) != request_fingerprint("b.txt", DATA)


def test_fingerprint_separates_name_and_data():
    # Bez oddělovače by obojí hashovalo stejné bajty b"abc".
    assert request_fingerprint("ab", b"c") != request_fingerprint("a", b"bc")


# ---------- TODO 3 + 4: čtení a zápis ----------

def test_unknown_key_is_none():
    conn = get_db(":memory:")
    assert find_response(conn, "neznamy") is None


def test_save_and_find_roundtrip():
    conn = get_db(":memory:")
    save_response(conn, KEY, "abc123", 201, '{"id": 7}')

    stored = find_response(conn, KEY)

    assert isinstance(stored, StoredResponse)
    assert stored.key == KEY
    assert stored.request_hash == "abc123"
    assert stored.status_code == 201
    assert stored.response_body == '{"id": 7}'
    assert stored.created_at.endswith("+00:00"), "čas má být v UTC s časovou zónou"


def test_saving_same_key_twice_is_rejected():
    # Původní odpověď se nesmí přepsat.
    conn = get_db(":memory:")
    save_response(conn, KEY, "abc123", 201, '{"id": 7}')
    with pytest.raises(sqlite3.IntegrityError):
        save_response(conn, KEY, "jiny", 200, '{"id": 8}')
    assert find_response(conn, KEY).response_body == '{"id": 7}'


# ---------- TODO 5: přehrání odpovědi ----------

def test_replay_response_keeps_status_body_and_marks_replay():
    stored = StoredResponse(KEY, "abc123", 201, '{"id": 7}', "2026-12-02T10:00:00+00:00")

    resp = replay_response(stored)

    assert resp.status_code == 201
    assert json.loads(resp.body) == {"id": 7}
    assert resp.headers[REPLAY_HEADER] == "true"
    assert resp.media_type == "application/json"


# ---------- TODO 6: API ----------

def test_without_key_works_as_before(client):
    r = upload(client, "smlouva.txt", DATA)
    assert r.status_code == 201, r.text
    assert REPLAY_HEADER not in r.headers


def test_retry_with_same_key_returns_original_response(client, db_conn, upload_dir):
    before = count(db_conn)

    first = upload(client, "smlouva.txt", DATA, key=KEY)
    retry = upload(client, "smlouva.txt", DATA, key=KEY)

    assert first.status_code == 201, first.text
    assert retry.status_code == 201, "retry vrací PŮVODNÍ status, ne 200 z dedupu"
    assert retry.json() == first.json()
    assert retry.headers.get(REPLAY_HEADER) == "true"
    assert REPLAY_HEADER not in first.headers
    assert count(db_conn) == before + 1
    assert len(list(upload_dir.iterdir())) == 1


def test_many_retries_still_one_contract(client, db_conn):
    before = count(db_conn)
    responses = [upload(client, "smlouva.txt", DATA, key=KEY) for _ in range(5)]
    assert {r.json()["id"] for r in responses} == {responses[0].json()["id"]}
    assert count(db_conn) == before + 1


def test_same_key_other_content_is_422(client, db_conn):
    upload(client, "smlouva.txt", DATA, key=KEY)
    before = count(db_conn)

    misuse = upload(client, "smlouva.txt", OTHER_DATA, key=KEY)

    assert misuse.status_code == 422, misuse.text
    assert count(db_conn) == before, "zneužitý klíč nesmí nic uložit"


def test_same_key_other_filename_is_422(client):
    upload(client, "smlouva.txt", DATA, key=KEY)
    r = upload(client, "jiny_nazev.txt", DATA, key=KEY)
    assert r.status_code == 422, r.text


def test_new_key_same_content_falls_back_to_content_hash(client):
    # Jiný klíč = nový záměr klienta. Duplicitu pak chytí hash obsahu z dne 5.
    first = upload(client, "smlouva.txt", DATA, key=KEY)
    second = upload(client, "smlouva.txt", DATA, key="jiny-klic")

    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert REPLAY_HEADER not in second.headers


def test_replay_of_200_response(client):
    # Smlouva už v DB je (conftest) → první odpověď 200, retry vrátí taky 200.
    sample = SAMPLE.read_bytes()
    first = upload(client, "smlouva_01.txt", sample, key=KEY)
    retry = upload(client, "smlouva_01.txt", sample, key=KEY)

    assert first.status_code == 200, first.text
    assert retry.status_code == 200
    assert retry.headers.get(REPLAY_HEADER) == "true"


def test_errors_are_not_stored(client):
    # 415 se neuloží, takže klient může poslat opravený soubor se stejným klíčem.
    bad = upload(client, "virus.exe", DATA, key=KEY)
    good = upload(client, "smlouva.txt", DATA, key=KEY)

    assert bad.status_code == 415
    assert good.status_code == 201, good.text
    assert REPLAY_HEADER not in good.headers


def test_too_long_key_is_rejected(client):
    r = upload(client, "smlouva.txt", DATA, key="x" * 256)
    assert r.status_code == 422


# ---------- BONUS ----------

def test_bonus_purge_old_keys():
    conn = get_db(":memory:")
    save_response(conn, "novy", "h", 201, "{}")
    conn.execute(
        "INSERT INTO idempotency_keys VALUES ('stary', 'h', 201, '{}', ?)",
        ("2020-01-01T00:00:00+00:00",),
    )
    try:
        deleted = purge_older_than(conn, hours=24)
    except NotImplementedError:
        pytest.skip("bonus není hotový")
    assert deleted == 1
    assert find_response(conn, "stary") is None
    assert find_response(conn, "novy") is not None
