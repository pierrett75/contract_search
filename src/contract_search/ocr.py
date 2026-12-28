"""OCR včetně jistoty rozpoznání.

image_to_string vrátí jen text. image_to_data vrátí text i jistotu každého slova,
takže stačí jedno volání Tesseractu na stránku a text se z dat složí zpátky.

`data` je slovník sloupců (jako tabulka uložená po sloupcích), i-tý prvek každého
seznamu patří ke stejnému řádku:

    {"text": ["",  "Klient:", "Jana"],
     "conf": [-1,  80,        91   ], ...}

Řádky s conf = -1 nejsou slova, ale obálky (stránka, blok, odstavec, řádek).
"""
from dataclasses import dataclass

import pytesseract
from PIL import Image

OCR_LANG = "ces"


@dataclass(frozen=True)
class LoadedDocument:
    """Text dokumentu a průměrná jistota OCR (0–100). None = OCR nebylo potřeba."""

    text: str
    ocr_confidence: float | None = None


def ocr_page(img: Image.Image) -> dict[str, list]:
    """Jedno volání Tesseractu na jednu stránku."""
    return pytesseract.image_to_data(
        img, lang=OCR_LANG, output_type=pytesseract.Output.DICT
    )


def page_text(data: dict[str, list]) -> str:
    """Složí slova zpátky do řádků, mezi odstavce dá prázdný řádek."""
    lines: list[str] = []
    last_paragraph = last_line = None
    for block, par, line, word in zip(
        data["block_num"], data["par_num"], data["line_num"], data["text"]
    ):
        if not word.strip():
            continue
        if (block, par, line) == last_line:
            lines[-1] += " " + word
        else:
            if last_paragraph is not None and (block, par) != last_paragraph:
                lines.append("")
            lines.append(word)
        last_paragraph, last_line = (block, par), (block, par, line)
    return "\n".join(lines)


def mean_confidence(pages: list[dict[str, list]]) -> float:
    """Průměrná jistota všech slov ze všech stránek, 0.0 když OCR nic nepřečetlo."""
    total_sum = 0
    count_word = 0
    for page in pages:
        for text, conf in zip(page["text"], page["conf"]):
            if conf != -1 and text.strip():
                total_sum += conf
                count_word += 1

    return total_sum / count_word if count_word > 0 else 0.0
