"""Stránka Nahrát."""
import httpx
import streamlit as st

from contract_search.ui.api_client import ApiError, upload_contract
from contract_search.ui.common import API_DOWN_MESSAGE, api
from contract_search.ui.upload_intent import forget_key, key_for_upload

# Jen nápověda pro výběr souboru. Typ ověřuje server, proto UI neimportuje
# ALLOWED_SUFFIXES ze serverového modulu.
FILE_TYPES = ["pdf", "txt", "png", "jpg", "jpeg", "tif", "tiff"]

st.title("Nahrát smlouvu")

uploaded = st.file_uploader("Soubor se smlouvou", type=FILE_TYPES)

if uploaded is None:
    # Soubor odebrán → znovu vybraný stejný soubor je nový záměr s novým klíčem.
    forget_key(st.session_state)
    st.stop()

data = uploaded.getvalue()

key = key_for_upload(st.session_state, uploaded.name, data)

if st.button("Nahrát", type="primary"):
    try:
        with st.spinner("Zpracovávám…"):
            result = upload_contract(api(), uploaded.name, data, key)
    except ApiError as err:
        if err.status_code == 409:
            # Server pořád zpracovává požadavek se stejným klíčem. Klíč necháváme,
            # aby další klik navázal na tentýž záměr a nevznikla druhá smlouva.
            st.warning("Nahrávání tohoto souboru ještě běží, zkus to za chvíli znovu.")
        else:
            st.error(err.message)
    except httpx.TimeoutException:
        st.warning(
            "Server neodpověděl včas, nevíme, jestli se nahrání povedlo. "
            "Klikni znovu – pošle se stejný klíč, takže smlouva nevznikne dvakrát."
        )
    except httpx.ConnectError:
        st.error(API_DOWN_MESSAGE)
    else:
        contract_id = result.contract["id"]
        if result.replayed:
            st.info(f"Tenhle požadavek už byl zpracován dřív (id {contract_id}).")
        elif result.created:
            client_name = result.contract.get("client_name") or "klient nerozpoznán"
            st.success(f"Smlouva uložena (id {contract_id}, klient: {client_name}).")
        else:
            st.info(f"Stejná smlouva už v systému je (id {contract_id}).")