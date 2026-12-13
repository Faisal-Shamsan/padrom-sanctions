import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.batch import service
from src.batch.models import ReviewFilter, RowStatus
from src.batch.parser import FileRejectedError
from src.batch.schemas import (
    BatchDetailResponse,
    BatchListResponse,
    BatchRowsResponse,
    StartBatchRequest,
)
from src.config import settings
from src.database import get_db
from src.ops import attachment

router = APIRouter(tags=["batch"])


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Batch not found.")


@router.post("", response_model=BatchDetailResponse, status_code=201)
async def upload_batch(
    file: UploadFile = File(...),  # noqa: B008
    sheet: str | None = Form(default=None),
    header_row: int = Form(default=1, ge=1, le=1000),
    created_by: str | None = Form(default=None, max_length=200),
    session: AsyncSession = Depends(get_db),  # noqa: B008
) -> BatchDetailResponse:
    """Upload .xlsx or .csv; returns headers, a preview and a suggested mapping."""
    limit = settings.batch_max_file_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"The file is larger than {settings.batch_max_file_mb} MB.",
        )
    try:
        return await service.create_batch(
            session,
            filename=file.filename or "upload",
            data=data,
            sheet=sheet or None,
            header_row=header_row,
            created_by=created_by,
        )
    except FileRejectedError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("", response_model=BatchListResponse)
async def list_batches(
    session: AsyncSession = Depends(get_db),  # noqa: B008
) -> BatchListResponse:
    """Most recent batches first."""
    return await service.list_batches(session)


@router.get("/{batch_id}", response_model=BatchDetailResponse)
async def get_batch(
    batch_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),  # noqa: B008
) -> BatchDetailResponse:
    try:
        return await service.get_batch_detail(session, batch_id)
    except service.BatchNotFoundError as exc:
        raise _not_found() from exc


@router.post("/{batch_id}/start", response_model=BatchDetailResponse)
async def start_batch(
    batch_id: uuid.UUID,
    body: StartBatchRequest,
    session: AsyncSession = Depends(get_db),  # noqa: B008
) -> BatchDetailResponse:
    """Confirm the column mapping and queue the batch for screening."""
    try:
        return await service.start_batch(session, batch_id, body)
    except service.BatchNotFoundError as exc:
        raise _not_found() from exc
    except service.BatchConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.MappingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{batch_id}/rows", response_model=BatchRowsResponse)
async def get_rows(
    batch_id: uuid.UUID,
    only_hits: bool = Query(default=False),
    status: RowStatus | None = Query(default=None),  # noqa: B008
    review: ReviewFilter | None = Query(default=None),  # noqa: B008
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),  # noqa: B008
) -> BatchRowsResponse:
    """Screened rows with their hits, in file order."""
    try:
        return await service.get_rows(
            session,
            batch_id,
            only_hits=only_hits,
            status=status,
            review=review,
            page=page,
            page_size=page_size,
        )
    except service.BatchNotFoundError as exc:
        raise _not_found() from exc


@router.get("/{batch_id}/export", response_class=Response)
async def export_batch(
    batch_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),  # noqa: B008
) -> Response:
    """Excel workbook: Summary, Results, Hits and Skipped sheets."""
    from src.batch import export  # needs openpyxl

    try:
        filename, content = await export.build_export(session, batch_id)
    except service.BatchNotFoundError as exc:
        raise _not_found() from exc
    except service.BatchConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": attachment(filename)},
    )
