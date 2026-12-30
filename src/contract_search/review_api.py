""" endpointy pro kontrolu člověkem."""
from datetime import date
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from contract_search.audit import read_log
from contract_search.deps import CurrentUser, DbConn
from contract_search.review import ContractStatus, get_status
from contract_search.review_actions import approve, reject, review_queue
from contract_search.review_rules import ReviewReason

router = APIRouter(tags=["review"])


# ---------- modely ----------

class QueueItem(BaseModel):
    id: int
    client_name: str | None
    review_reasons: list[ReviewReason]


class Corrections(BaseModel):
    """Opravy údajů. extra="forbid": neznámé pole (třeba status) je chyba 422."""

    model_config = ConfigDict(extra="forbid")

    client_name: str | None = None
    ico: Annotated[str, Field(pattern=r"^\d{8}$")] | None = None
    date_: Annotated[date | None, Field(alias="date")] = None


class Rejection(BaseModel):
    note: str = Field(min_length=3, max_length=500)


class ReviewResult(BaseModel):
    id: int
    status: ContractStatus
    client_name: str | None
    ico: str | None
    date: str | None

class HistoryItem(BaseModel):
    contract_id: int
    user: str
    action: str
    changes: dict 
    note: str | None
    created_at: str



@router.get("/review/queue")
def queue(conn: DbConn)->list[QueueItem]:
    return review_queue(conn)


@router.post("/contracts/{contract_id}/approve")
def approve_contract( contract_id: int,
                     conn: DbConn,
                     user: CurrentUser,
                     body: Corrections | None = None,
    )->ReviewResult:
    corrections = None
    if body:
        corrections = body.model_dump(exclude_unset=True, by_alias=True, mode="json")
    return approve(conn=conn, contract_id=contract_id, user=user, corrections=corrections)


@router.post("/contracts/{contract_id}/reject")
def reject_contract( contract_id: int,
                    body: Rejection,
                    user: CurrentUser,
    conn: DbConn)->ReviewResult:
    return reject(conn=conn, contract_id=contract_id, user=user, note=body.note)


@router.get("/contracts/{contract_id}/history")
def get_history(contract_id: int,
                conn: DbConn)-> list[HistoryItem]:
    get_status(conn, contract_id)
    return read_log(conn, contract_id)