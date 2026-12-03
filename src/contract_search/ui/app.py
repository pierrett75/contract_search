import httpx
import streamlit as st

from contract_search.ui.api_client import ApiError, get_contract, make_client, search_contracts

st.set_page_config(page_title="Hledání smluv", page_icon="📄")


@st.cache_resource
def api() -> httpx.Client:
    return make_client()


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
    st.error("API neběží – spusť: uvicorn contract_search.api:app --reload")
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


# BONUS – stažení originálu (jen když zbyde čas):
#   1) v api.py nový endpoint GET /contracts/{id}/file, který vrátí
#      fastapi.responses.FileResponse(contract["file_path"]) (404, když smlouva není)
#   2) v api_client.py funkce download_contract(client, id) -> bytes
#   3) tady st.download_button("Stáhnout originál", data=..., file_name=...)
#   Pozor: UI nesmí číst soubor z disku samo, i když by „to šlo“ – UI a API
#   můžou běžet na různých strojích (v Dockeru ve fázi 8 to tak bude).
