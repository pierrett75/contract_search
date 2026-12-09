"""Stránka Hledat."""
from pathlib import Path

import httpx
import streamlit as st

from contract_search.ui.api_client import (
    ApiError,
    download_contract,
    get_contract,
    search_contracts,
)
from contract_search.ui.common import API_DOWN_MESSAGE, api

st.title("Hledání smluv")

query = st.text_input("Jméno klienta", placeholder="např. Dvorak").strip()
if not query:
    st.stop()

try:
    results = search_contracts(api(), query)
except ApiError as err:
    st.error(err.message)
    st.stop()
except httpx.ConnectError:
    st.error(API_DOWN_MESSAGE)
    st.stop()

if not results:
    st.info("Nic nenalezeno")
    st.stop()

st.caption(f"Nalezeno: {len(results)}")
for hit in results:
    with st.expander(f"{hit['client_name']} · shoda {hit['score']:.0%}"):
        try:
            detail = get_contract(api(), hit["id"])
        except ApiError as err:
            st.error(f"Detail smlouvy se nepodařilo načíst: {err.message}")
            continue
        if detail is None:
            st.warning("Smlouva už neexistuje (mezitím ji někdo smazal).")
            continue
        st.write(f"**IČO:** {detail['ico'] or '—'}")
        st.write(f"**Datum:** {detail['date'] or '—'}")
        st.text(detail["full_text"])
        # Soubor jde přes API, ne z disku: UI a API můžou běžet na různých strojích.
        try:
            file_bytes = download_contract(api(), hit["id"])
        except ApiError as err:
            st.error(f"Originál smlouvy se nepodařilo stáhnout: {err.message}")
            continue
        if file_bytes is None:
            st.warning("Originál smlouvy chybí")
        else:
            st.download_button(
                "Stáhnout originál",
                data=file_bytes,
                file_name=Path(detail["file_path"]).name,
                # Víc tlačítek se stejným popiskem potřebuje unikátní key.
                key=f"download-{hit['id']}",
            )