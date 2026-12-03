# contract-search

Vyhledávání smluv podle jména klienta: OCR → extrakce metadat → normalizace českých jmen → SQLite → přesná + fuzzy shoda. Nad tím REST API (FastAPI) a webové UI (Streamlit).

## Instalace

Předpoklady: Python 3.10+, [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) s češtinou (`ces`) – jen pro skeny a obrázky.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pip install streamlit
```

## Spuštění

Potřebuješ dva terminály, v obou aktivní `.venv`. UI volá jen API, nikdy přímo databázi, takže API musí běžet první.

**1. API (terminál 1)**

```powershell
uvicorn contract_search.api:app --reload
```

- API běží na http://localhost:8000
- dokumentace a zkoušení endpointů: http://localhost:8000/docs

**2. UI (terminál 2)**

```powershell
streamlit run src/contract_search/ui/app.py
```

- otevře se v prohlížeči na http://localhost:8501
- když API neběží, stránka ukáže chybu „API neběží“

Ukončení: `Ctrl+C` v každém terminálu.

### Konfigurace (proměnné prostředí)

| Proměnná | Výchozí hodnota | Co nastavuje |
| --- | --- | --- |
| `CONTRACTS_DB` | `contracts.db` | cesta k SQLite databázi (API) |
| `CONTRACTS_UPLOAD_DIR` | `data/uploads` | kam API ukládá nahrané soubory |
| `CONTRACTS_API_URL` | `http://localhost:8000` | adresa API, kterou volá UI |

Příklad v PowerShellu (platí jen pro daný terminál):

```powershell
$env:CONTRACTS_DB = "data/test.db"
uvicorn contract_search.api:app --reload
```

## Testy

```powershell
pytest
```

Testy používají databázi v paměti a dočasnou složku, takže `contracts.db` ani `data/uploads` nezmění. API ani UI kvůli nim spouštět nemusíš.
