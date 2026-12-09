"""Věci sdílené všemi stránkami UI."""
import httpx
import streamlit as st

from contract_search.ui.api_client import make_client

API_DOWN_MESSAGE = "API neběží – spusť: uvicorn contract_search.api:app --reload"


@st.cache_resource
def api() -> httpx.Client:
    """Jeden httpx klient pro celou aplikaci (cache_resource = nevytváří se při každém rerunu)."""
    return make_client()
