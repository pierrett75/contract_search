
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.params import Header
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from contract_search.db import find_by_hash, get_contract, ingest_file
from contract_search.deps import DbConn, UploadDir
from contract_search.idempotency import (
    complete_key,
    release_key,
    replay_response,
    request_fingerprint,
    reserve_key,
)
from contract_search.review import ContractNotFound, ContractStatus, InvalidTransition
from contract_search.review_actions import MissingClientName
from contract_search.review_api import router
from contract_search.review_rules import ReviewReason
from contract_search.search import search
from contract_search.storage import (
    ALLOWED_SUFFIXES,
    MAX_BYTES,
    EmptyFile,
    FileTooLarge,
    UnsupportedFileType,
    content_hash,
    save_upload,
    validate_upload,
)

app = FastAPI(title="contract-search API", version="0.1.0")
app.include_router(router)

@app.exception_handler(ContractNotFound)
def handle_contract_not_found(request: Request, exc: ContractNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(InvalidTransition)
def handle_invalid_transition(request: Request, exc: InvalidTransition) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})

@app.exception_handler(MissingClientName)
def handle_missing_client_name(request: Request, exc: MissingClientName) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


class SearchHit(BaseModel):
    """Jedna nalezená smlouva v seznamu výsledků (BEZ celého textu)."""
    id: int
    client_name: str
    file_path: str
    score: float = Field(ge=0, le=1, description="Podobnost 0–1, 1.0 = přesná shoda")


class SearchResponse(BaseModel):
    """Obálka odpovědi na /search."""

    query: str
    count: int = Field(ge=0)
    results: list[SearchHit]


class HealthResponse(BaseModel):
    status: str


class ContractDetailResponse(BaseModel):
    id: int
    file_path: str
    client_name: str | None
    ico: str | None
    date: str | None
    full_text: str
    status: ContractStatus
    review_reasons: list[ReviewReason]


class ContractCreated(BaseModel):
    id: int
    client_name: str | None
    file_path: str
    original_filename: str


@app.get("/health")
def health() -> HealthResponse:
    return HealthResponse(status="ok")


@app.get("/search")
def search_contracts(
    q: Annotated[str, Query(min_length=2, description="Dotaz musí mít alespoň dva znaky")],
    conn: DbConn
) -> SearchResponse:
    """Vrací odpověď na dotaz"""
    results = search(q, conn)
    return SearchResponse(query= q, count= len(results),results = results)


@app.get("/contracts/{contract_id}",
         responses={404: {"description": "Smlouva neexistuje"}},)
def get_by_contract_id(
    contract_id: int,
    conn: DbConn
) -> ContractDetailResponse:
    contract = get_contract(conn,contract_id)
    if contract is None:
        detail=f"Smlouva s id {contract_id} neexistuje"
        raise HTTPException(404, detail=detail)

    return contract


@app.get(
    "/contracts/{contract_id}/file",
    response_class=FileResponse,
    responses={404: {"description": "Smlouva nebo její soubor neexistuje"}},
)
def download_contract_file(contract_id: int, conn: DbConn) -> FileResponse:
    """Vrátí originální soubor smlouvy (filename nastaví Content-Disposition)."""
    contract = get_contract(conn, contract_id)

    if contract is None:
           detail=f"Smlouva s id {contract_id} neexistuje"
           raise HTTPException(404, detail=detail)
    path = Path(contract["file_path"])
    if not path.is_file():
        detail=f"Smlouva s id {contract_id} není na disku"
        raise HTTPException(404, detail=detail)
    return FileResponse(path, filename = path.name)


@app.post(
    "/contracts",
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"description": "Smlouva se stejným obsahem už existuje, vrací se ta"},
        400: {"description": "Prázdný soubor"},
        409: {"description":  "Požadavek s tímto klíčem se právě zpracovává"},
        413: {"description": "Soubor je příliš velký"},
        415: {"description": "Nepodporovaný typ souboru"},
        422: {"description": "Zneužitý klíč"},
    },
)
def upload_contract(
    file: UploadFile,
    conn: DbConn,
    upload_dir: UploadDir,
    response: Response,
    idempotency_key: Annotated[
                   str | None, Header(alias="Idempotency-Key", min_length=1, max_length=255)
               ] = None
) -> ContractCreated:
    data = file.file.read()
    fingerprint = None

    if idempotency_key is not None:
        fingerprint = request_fingerprint(file.filename, data)
        existing = reserve_key(conn, idempotency_key, fingerprint)
        if existing is not None:
            if existing.request_hash != fingerprint:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "Idempotency-Key už byl použit pro jiný požadavek",
                )
            if existing.status_code is None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "Požadavek s tímto klíčem se právě zpracovává",
                )
            return replay_response(existing)

    try:
        try:
            validate_upload(filename=file.filename, size=len(data))
        except UnsupportedFileType:
            detail = "Povolené soubory jsou: " + ", ".join(sorted(ALLOWED_SUFFIXES))
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail)
        except EmptyFile:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Soubor je prázdný")
        except FileTooLarge:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"Soubor je větší než {MAX_BYTES // (1024 * 1024)} MB",
            )

        file_hash = content_hash(data=data)
        existing_id = find_by_hash(conn=conn, content_hash=file_hash)

        if existing_id is not None:
            contract = get_contract(conn, existing_id)
            response.status_code = status.HTTP_200_OK
            model = ContractCreated(**contract, original_filename=file.filename)
            if idempotency_key is not None:
                complete_key(conn, idempotency_key, 200, model.model_dump_json())
            return model

        path = save_upload(data, file.filename, upload_dir)
        file_id = ingest_file(path, conn)
        contract = get_contract(conn, file_id)
        model = ContractCreated(**contract, original_filename=file.filename)
        if idempotency_key is not None:
            complete_key(conn, idempotency_key, 201, model.model_dump_json())
        return model
    except Exception:
        if idempotency_key is not None:
            release_key(conn, idempotency_key)
        raise
