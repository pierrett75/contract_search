"""Den 10 – jistota OCR, pravidla pro kontrolu a jejich uložení ke smlouvě."""
import sqlite3
from pathlib import Path

import pytesseract
import pytest
from PIL import Image

from contract_search import db, loaders
from contract_search.db import get_contract, get_db, ingest_file
from contract_search.loaders import load_document
from contract_search.ocr import LoadedDocument, mean_confidence
from contract_search.review import ContractStatus, transition
from contract_search.review_rules import (
    MIN_OCR_CONFIDENCE,
    ReviewCode,
    ReviewReason,
    check_missing_name,
    check_ocr_confidence,
    check_similar_client,
    evaluate,
)

SAMPLES = Path(__file__).parent / "sample_contracts"
SAMPLE = SAMPLES / "smlouva_01.txt"  # Klient: Jana Nováková

KNOWN = {"novak": "Jana Nováková", "dvorak": "Petr Dvořák"}


def page(*words: tuple[str, int]) -> dict[str, list]:
    """Falešný výstup image_to_data: obálka řádku (conf -1) a pak slova jednoho řádku."""
    rows = [("", -1), *words]
    n = len(rows)
    return {
        "block_num": [1] * n, "par_num": [1] * n, "line_num": [1] * n,
        "text": [w for w, _ in rows], "conf": [c for _, c in rows],
    }


# ---------- mean_confidence ----------

def test_mean_ignores_rows_that_are_not_words():
    assert mean_confidence([page(("Jana", 90), (" ", 95), ("Nováková", 70))]) == 80


def test_mean_is_over_words_not_pages():
    title = page(("SMLOUVA", 100))
    body = page(("a", 40), ("b", 40), ("c", 40))
    assert mean_confidence([title, body]) == 55, "průměr průměrů stránek by dal 70"


def test_mean_of_nothing_is_zero():
    assert mean_confidence([page()]) == 0.0
    assert mean_confidence([]) == 0.0


# ---------- load_document ----------

@pytest.fixture
def fake_ocr(monkeypatch):
    """Místo Tesseractu vrací připravené stránky. Vrací seznam, do kterého je dáš."""
    pages: list[dict] = []

    def forbidden(*args, **kwargs):
        raise AssertionError("image_to_string už nevolej, stačí jedno volání image_to_data")

    monkeypatch.setattr(pytesseract, "image_to_data", lambda *a, **k: pages.pop(0))
    monkeypatch.setattr(pytesseract, "image_to_string", forbidden)
    return pages


def test_txt_has_no_confidence():
    doc = load_document(SAMPLE)
    assert isinstance(doc, LoadedDocument)
    assert "Jana Nováková" in doc.text
    assert doc.ocr_confidence is None


def test_image_has_text_and_confidence(fake_ocr, tmp_path):
    fake_ocr.append(page(("Klient:", 80), ("Jana", 90), ("Nováková", 70)))
    path = tmp_path / "sken.png"
    Image.new("RGB", (20, 20), "white").save(path)
    assert load_document(path) == LoadedDocument("Klient: Jana Nováková", 80)


def test_scanned_pdf_joins_pages(fake_ocr, tmp_path):
    fake_ocr += [page(("prvni", 100)), page(("druha", 40), ("strana", 40))]
    path = tmp_path / "sken.pdf"
    blank = Image.new("RGB", (200, 200), "white")
    blank.save(path, save_all=True, append_images=[blank])
    assert load_document(path) == LoadedDocument("prvni\ndruha strana", 60)


# ---------- stránky po jedné ----------

def test_scanned_pdf_is_processed_page_by_page(monkeypatch, tmp_path):
    events: list[str] = []

    class FakePixmap:
        width = height = 1
        samples = b"\xff\xff\xff"

    class FakePage:
        def get_pixmap(self, dpi):
            assert "close" not in events, "dokument je už zavřený"
            events.append("render")
            return FakePixmap()

    class FakeDoc:
        def __enter__(self):
            return iter([FakePage(), FakePage()])

        def __exit__(self, *args):
            events.append("close")

    def fake_ocr_page(img):
        events.append("ocr")
        return page(("slovo", 90))

    monkeypatch.setattr(loaders, "read_pdf_text", lambda path: "")
    monkeypatch.setattr(loaders.pymupdf, "open", lambda path: FakeDoc())
    monkeypatch.setattr(loaders, "ocr_page", fake_ocr_page)

    assert load_document(tmp_path / "sken.pdf") == LoadedDocument("slovo\nslovo", 90)
    assert events == ["render", "ocr", "render", "ocr", "close"]


# ---------- chybějící jméno ----------

@pytest.mark.parametrize("name", [None, "", "   "])
def test_missing_name(name):
    assert check_missing_name(name).code is ReviewCode.MISSING_NAME


def test_present_name_is_ok():
    assert check_missing_name("Jana Nováková") is None


# ---------- jistota OCR ----------

@pytest.mark.parametrize("confidence", [None, MIN_OCR_CONFIDENCE, 96.0])
def test_ocr_ok(confidence):
    assert check_ocr_confidence(confidence) is None


@pytest.mark.parametrize("confidence", [MIN_OCR_CONFIDENCE - 0.1, 0.0])
def test_ocr_low(confidence):
    assert check_ocr_confidence(confidence).code is ReviewCode.LOW_OCR_CONFIDENCE


def test_ocr_message_contains_value():
    assert "62" in check_ocr_confidence(62.0).message


# ---------- podobný klient ----------

def test_typo_is_similar_and_names_the_client():
    reason = check_similar_client("Jana Navaková", KNOWN)
    assert reason.code is ReviewCode.SIMILAR_CLIENT
    assert "Jana Nováková" in reason.message


@pytest.mark.parametrize(
    "name",
    ["Jana Nováková", "Petr Novák", "Marie Svobodová", None],
    ids=["stejny", "stejne-prijmeni", "uplne-jiny", "bez-jmena"],
)
def test_not_similar(name):
    assert check_similar_client(name, KNOWN) is None


def test_known_client_wins_over_similar_one():
    """Novák i Navák jsou skuteční klienti: přesná shoda, není co kontrolovat."""
    known = {"navak": "Petr Navák", "novak": "Jana Nováková"}
    assert check_similar_client("Jana Nováková", known) is None


def test_most_similar_client_is_reported():
    known = {"novacek": "Ivan Nováček", "novak": "Jana Nováková"}
    assert "Jana Nováková" in check_similar_client("Jana Novakk", known).message


def test_no_known_clients():
    assert check_similar_client("Jana Nováková", {}) is None


# ---------- evaluate ----------

def test_evaluate_ok():
    assert evaluate("Jana Nováková", 95.0, KNOWN) == []


def test_evaluate_returns_all_reasons():
    codes = {r.code for r in evaluate("Jana Navaková", 40.0, KNOWN)}
    assert codes == {ReviewCode.LOW_OCR_CONFIDENCE, ReviewCode.SIMILAR_CLIENT}


# ---------- sloupec review_reasons ----------

@pytest.fixture
def conn():
    c = get_db(":memory:")
    yield c
    c.close()


def test_clean_contract_has_no_reasons(conn):
    contract = get_contract(conn, ingest_file(SAMPLE, conn))
    assert contract["review_reasons"] == [], "get_contract má vracet seznam, ne JSON text"
    assert contract["status"] == "extracted"


def test_migration_adds_review_reasons(tmp_path):
    """Databáze ze dne 9: má status, ale review_reasons ještě ne."""
    path = str(tmp_path / "den9.db")
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE contracts (id INTEGER PRIMARY KEY, file_path TEXT UNIQUE, "
        "client_name TEXT, name_key TEXT, ico TEXT, date TEXT, full_text TEXT, "
        "content_hash TEXT, status TEXT NOT NULL DEFAULT 'uploaded')"
    )
    old.execute("INSERT INTO contracts (file_path, status) VALUES ('stara.txt', 'approved')")
    old.commit()
    old.close()

    c = get_db(path)
    old_contract = get_contract(c, 1)
    assert (old_contract["status"], old_contract["review_reasons"]) == ("approved", [])
    new_contract = get_contract(c, ingest_file(SAMPLE, c))
    assert new_contract["review_reasons"] == []
    c.close()


# ---------- known_clients ----------

def test_known_clients(conn):
    ingest_file(SAMPLE, conn)
    assert db.known_clients(conn) == {"novak": "Jana Nováková"}


@pytest.mark.parametrize(
    ("status", "is_known"),
    [("extracted", True), ("approved", True), ("needs_review", False), ("rejected", False)],
)
def test_unchecked_names_are_not_known(conn, status, is_known):
    """Překlep čekající na kontrolu nesmí potvrdit další smlouvu se stejným překlepem."""
    conn.execute(
        "INSERT INTO contracts (file_path, client_name, name_key, status) "
        "VALUES ('x.txt', 'Jana Navaková', 'navak', ?)", (status,)
    )
    assert ("navak" in db.known_clients(conn)) is is_known


def test_contract_without_name_is_not_known(conn):
    conn.execute("INSERT INTO contracts (file_path, status) VALUES ('x.txt', 'extracted')")
    assert db.known_clients(conn) == {}


# ---------- ingest_file ----------

def save(tmp_path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def codes(contract: dict) -> list[ReviewCode]:
    return [r.code for r in contract["review_reasons"]]


def test_ingest_without_name_needs_review(conn, tmp_path):
    contract = get_contract(conn, ingest_file(save(tmp_path, "a.txt", "Smlouva"), conn))
    assert contract["status"] == "needs_review"
    assert codes(contract) == [ReviewCode.MISSING_NAME]
    assert not conn.in_transaction


def test_ingest_low_confidence_needs_review(conn, monkeypatch):
    monkeypatch.setattr(
        db, "load_document", lambda path: LoadedDocument("Klient: Jana Nováková", 41.0)
    )
    contract = get_contract(conn, ingest_file(SAMPLE, conn))
    assert contract["status"] == "needs_review"
    assert codes(contract) == [ReviewCode.LOW_OCR_CONFIDENCE]


def test_same_typo_twice_needs_review_twice(conn, tmp_path):
    ingest_file(SAMPLE, conn)
    for name in ("b.txt", "c.txt"):
        path = save(tmp_path, name, f"Klient: Jana Navaková\nSmlouva {name}")
        contract = get_contract(conn, ingest_file(path, conn))
        assert contract["status"] == "needs_review", name
        assert codes(contract) == [ReviewCode.SIMILAR_CLIENT]


def test_contract_in_review_can_be_approved(conn, tmp_path):
    """Napojení na den 9: stav se měnil přes transition(), další krok je povolený."""
    contract_id = ingest_file(save(tmp_path, "a.txt", "Smlouva"), conn)
    transition(conn, contract_id, ContractStatus.APPROVED)


# ---------- API ----------

def test_detail_shows_reasons(client):
    created = client.post(
        "/contracts", files={"file": ("bez.txt", b"Smlouva bez klienta", "text/plain")}
    ).json()
    body = client.get(f"/contracts/{created['id']}").json()
    assert body["status"] == "needs_review"
    assert [r["code"] for r in body["review_reasons"]] == ["missing_name"]
    assert body["review_reasons"][0]["message"]


def test_detail_without_reasons(client):
    assert client.get("/contracts/1").json()["review_reasons"] == []


def test_reason_is_immutable():
    with pytest.raises(AttributeError):
        ReviewReason(ReviewCode.MISSING_NAME, "x").message = "y"
