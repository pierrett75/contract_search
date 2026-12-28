"""
Každé pravidlo je čistá funkce: dostane hodnoty, vrátí důvod, nebo None.
Do databáze nesahá, takže se testuje bez ní a nové pravidlo = nová funkce.
"""
import json
from dataclasses import asdict, dataclass
from enum import Enum

from contract_search.normalize import name_key, similarity

# Výchozí odhad. Správnou hodnotu ukážou až data: kolik smluv pod hranicí
# člověk opravdu opravil a kolik chyb prošlo nad ní.
MIN_OCR_CONFIDENCE = 75.0
SIMILARITY_THRESHOLD = 0.8  # stejně jako fuzzy hledání v search.py


class ReviewCode(str, Enum):
    """Kód pro program (filtrování, statistiky)."""

    MISSING_NAME = "missing_name"
    LOW_OCR_CONFIDENCE = "low_ocr_confidence"
    SIMILAR_CLIENT = "similar_client"


@dataclass(frozen=True)
class ReviewReason:
    code: ReviewCode
    message: str  # věta pro člověka, který bude smlouvu kontrolovat


def check_missing_name(client_name: str | None) -> ReviewReason | None:
    """Jméno klienta se nenašlo (None), nebo je prázdné či jen z mezer."""
    if not client_name or not client_name.strip():
        return ReviewReason(ReviewCode.MISSING_NAME, "Jméno klienta se nenašlo")


def check_ocr_confidence(confidence: float | None) -> ReviewReason | None:
    """Jistota OCR je pod MIN_OCR_CONFIDENCE. Přesně na hranici je ještě v pořádku."""
    if confidence is not None and confidence < MIN_OCR_CONFIDENCE:
        return ReviewReason(ReviewCode.LOW_OCR_CONFIDENCE, f"Nízká jistota OCR: {confidence:.0f} %")


def check_similar_client(
    client_name: str | None, known_clients: dict[str, str]
) -> ReviewReason | None:
    """Jméno se podobá známému klientovi, ale neshoduje se (nejspíš překlep z OCR).

    known_clients = {name_key: client_name}, např. {"novak": "Jana Nováková"}.
    """
    if not client_name:
        return None
    client_key = name_key(client_name)
    if not client_key or not known_clients or client_key in known_clients:
        return None

    best_key = max(known_clients, key=lambda k: similarity(client_key, k))
    if similarity(client_key, best_key) >= SIMILARITY_THRESHOLD:
        return ReviewReason(
            ReviewCode.SIMILAR_CLIENT,
            f"Jméno se podobá známému klientovi {known_clients[best_key]}, ale neshoduje se.",
        )
    return None


def evaluate(
    client_name: str | None,
    ocr_confidence: float | None,
    known_clients: dict[str, str],
) -> list[ReviewReason]:
    """Spustí všechna pravidla a vrátí všechny důvody. Prázdný seznam = v pořádku."""
    results = [
        check_missing_name(client_name),
        check_ocr_confidence(ocr_confidence),
        check_similar_client(client_name, known_clients),
    ]
    return [reason for reason in results if reason is not None]


def reasons_to_json(reasons: list[ReviewReason]) -> str:
    return json.dumps([asdict(r) for r in reasons], ensure_ascii=False)


def reasons_from_json(text: str) -> list[ReviewReason]:
    return [ReviewReason(ReviewCode(r["code"]), r["message"]) for r in json.loads(text)]
