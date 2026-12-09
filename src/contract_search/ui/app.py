"""Vstupní bod UI: streamlit run src/contract_search/ui/app.py

Funguje jako router – jen nadefinuje stránky a spustí tu vybranou.
Cesty ke stránkám jsou relativní k tomuto souboru. Složka se jmenuje
app_pages/, ne pages/, protože pages/ má ve Streamlitu starší automatický
význam a jen by mátla.
"""
import streamlit as st

st.set_page_config(page_title="Smlouvy", page_icon="📄")

page = st.navigation(
    [
        st.Page("app_pages/hledat.py", title="Hledat", icon="🔍", default=True),
        st.Page("app_pages/nahrat.py", title="Nahrát", icon="⬆️"),
    ]
)
page.run()
