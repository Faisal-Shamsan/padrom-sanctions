import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_db
from src.review import service
from src.review.schemas import (
    DecisionHistoryResponse,
    DecisionRequest,
    DecisionResponse,
)

router = APIRouter(tags=["review"])


@router.post(
    "/hits/{hit_id}/decisions", response_model=DecisionResponse, status_code=201
)
async def record_decision(
    hit_id: uuid.UUID,
    body: DecisionRequest,
    session: AsyncSession = Depends(get_db),  # noqa: B008
) -> DecisionResponse:
    """Record a review decision on a hit. Decisions are append-only."""
    try:
        return await service.record_decision(session, hit_id, body)
    except service.HitNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Hit not found.") from exc


@router.get("/hits/{hit_id}/decisions", response_model=DecisionHistoryResponse)
async def decision_history(
    hit_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),  # noqa: B008
) -> DecisionHistoryResponse:
    """Every decision ever recorded on a hit, oldest first."""
    try:
        return await service.get_history(session, hit_id)
    except service.HitNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Hit not found.") from exc
