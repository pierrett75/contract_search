"""Den 5 – hash obsahu: stejný soubor podruhé nevytvoří novou smlouvu."""
import hashlib
import sqlite3
from pathlib import Path

from contract_search.db import find_by_hash, get_db, ingest_file
from contract_search.storage import content_hash

SAMPLES = Path(__file__).parent / "sample_contracts"
SAMPLE = SAMPLES / "smlouva_01.txt"  # Klient: Jana Nováková


def count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM contracts").fetchone()[0]


def upload(client, name, data):
    return client.post("/contracts", files={"file": (name, data, "text/plain")})


# ---------- TODO 1: content_hash ----------

def test_hash_is_sha256_hex():
    h = content_hash(b"abc")
    assert h == hashlib.sha256(b"abc").hexdigest()
    assert len(h) == 64


def test_hash_differs_for_different_content():
    assert content_hash(b"smlouva A") != content_hash(b"smlouva B")


# ---------- TODO 2: migrace staré databáze ----------

def test_get_db_adds_column_to_old_database(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE contracts (id INTEGER PRIMARY KEY, file_path TEXT UNIQUE, "
        "client_name TEXT, name_key TEXT, ico TEXT, date TEXT, full_text TEXT)"
    )
    old.execute("INSERT INTO contracts (file_path) VALUES ('stara.txt')")
    old.commit()
    old.close()

    conn = get_db(str(path))
    columns = [row[1] for row in conn.execute("PRAGMA table_info(contracts)")]
    assert "content_hash" in columns
    assert count(conn) == 1, "migrace nesmí smazat existující data"
    conn.close()

    get_db(str(path)).close()  # podruhé už sloupec existuje a nesmí to spadnout


# ---------- TODO 3 + 4: find_by_hash a ingest_file ----------

def test_find_by_hash_unknown_is_none():
    conn = get_db(":memory:")
    assert find_by_hash(conn, content_hash(b"nic takoveho")) is None


def test_ingest_stores_hash():
    conn = get_db(":memory:")
    contract_id = ingest_file(SAMPLE, conn)
    assert find_by_hash(conn, content_hash(SAMPLE.read_bytes())) == contract_id


def test_same_content_other_path_is_one_record(tmp_path):
    conn = get_db(":memory:")
    copy = tmp_path / "kopie_jine_jmeno.txt"
    copy.write_bytes(SAMPLE.read_bytes())

    first = ingest_file(SAMPLE, conn)
    second = ingest_file(copy, conn)

    assert second == first
    assert count(conn) == 1


def test_unique_index_is_a_safety_net():
    # I kdyby kód duplicitu nepohlídal, databáze ji nepustí.
    conn = get_db(":memory:")
    ingest_file(SAMPLE, conn)
    h = content_hash(SAMPLE.read_bytes())
    try:
        conn.execute(
            "INSERT INTO contracts (file_path, content_hash) VALUES ('jiny.txt', ?)", (h,)
        )
    except sqlite3.IntegrityError:
        return
    raise AssertionError("chybí UNIQUE index na content_hash")


# ---------- TODO 5: API ----------

def test_upload_same_file_twice_returns_existing(client, db_conn):
    before = count(db_conn)

    first = upload(client, "smlouva.txt", b"Klient: Petr Testovaci\nNova smlouva")
    second = upload(client, "uplne_jiny_nazev.txt", b"Klient: Petr Testovaci\nNova smlouva")

    assert first.status_code == 201, first.text
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert count(db_conn) == before + 1


def test_duplicate_is_not_saved_to_disk(client, upload_dir):
    data = b"Klient: Petr Testovaci\nNova smlouva"
    upload(client, "a.txt", data)
    upload(client, "b.txt", data)
    assert len(list(upload_dir.iterdir())) == 1


def test_sample_already_in_db_returns_200(client):
    # conftest naplní DB vzorovými smlouvami, takže tahle tam už je
    r = upload(client, "smlouva_01.txt", SAMPLE.read_bytes())
    assert r.status_code == 200, r.text
    assert r.json()["client_name"] == "Jana Nováková"


def test_validation_runs_before_hash_lookup(client):
    # Stejné bajty jako uložená smlouva, ale nepovolená přípona → pořád 415.
    r = upload(client, "virus.exe", SAMPLE.read_bytes())
    assert r.status_code == 415
