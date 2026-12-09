"""Jeden Idempotency-Key na jeden záměr uživatele.

Streamlit při každém kliknutí spustí celý skript znovu, takže klíč vygenerovaný
obyčejnou proměnnou by byl při každém rerunu nový – a dvojklik by poslal dva
různé klíče. Proto se klíč drží ve st.session_state.

Záměr = „nahrát TENHLE soubor“. Pozná se podle otisku (název + obsah), stejně
jako to dělá server v request_fingerprint. Jiný soubor = nový záměr = nový klíč.

Funkce berou `state` jako obyčejný MutableMapping, aby šly testovat bez
Streamlitu: v aplikaci předáš st.session_state, v testu {}.
"""
import hashlib
import uuid
from collections.abc import MutableMapping

INTENT_FIELD = "upload_intent"  # otisk souboru, pro který klíč platí
KEY_FIELD = "upload_key"        # samotný Idempotency-Key


def _fingerprint(filename: str, data: bytes) -> str:
    """Otisk záměru (název + obsah)."""
    return hashlib.sha256(filename.encode("utf-8") + b"\0" + data).hexdigest()


def key_for_upload(state: MutableMapping, filename: str, data: bytes) -> str:
    """Vrátí Idempotency-Key pro tento soubor; pro stejný soubor pořád stejný."""
    cal_fingerprint = _fingerprint(filename, data)

    if state.get(INTENT_FIELD) == cal_fingerprint and state.get(KEY_FIELD) is not None:
        return state[KEY_FIELD]

    new_key = str(uuid.uuid4())
   
    state[KEY_FIELD] = new_key
    state[INTENT_FIELD] = cal_fingerprint
    return new_key


def forget_key(state: MutableMapping) -> None:
    """Zapomene klíč i otisk (uživatel soubor z uploaderu odebral)."""
    state.pop(KEY_FIELD, None)
    state.pop(INTENT_FIELD, None)
