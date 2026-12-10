"""Recording and reading review decisions (ADR 0006)."""

import uuid
from collections.abc import Iterable

from sqlalchemy import ColumnElement, Select, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from src.review.models import Decision, HitDecision, ReviewStatus
from src.review.schemas import (
    DecisionHistoryResponse,
    DecisionRequest,
    DecisionResponse,
)
from src.screening.models import ScreeningHit


class HitNotFoundError(Exception):
    pass


def to_response(decision: HitDecision) -> DecisionResponse:
    return DecisionResponse(
        decision_id=decision.id,
        hit_id=decision.hit_id,
        decision=decision.decision,
        reason_code=decision.reason_code,
        comment=decision.comment,
        decided_by=decision.decided_by,
        decided_at=decision.decided_at,
    )


async def record_decision(
    session: AsyncSession, hit_id: uuid.UUID, body: DecisionRequest
) -> DecisionResponse:
    """Append a decision. Earlier decisions are kept; the latest one applies."""
    if await session.get(ScreeningHit, hit_id) is None:
        raise HitNotFoundError
    decision = HitDecision(
        hit_id=hit_id,
        decision=body.decision,
        reason_code=body.reason_code,
        comment=body.comment or None,
        decided_by=body.decided_by,
    )
    session.add(decision)
    await session.commit()
    return to_response(decision)


async def get_history(
    session: AsyncSession, hit_id: uuid.UUID
) -> DecisionHistoryResponse:
    if await session.get(ScreeningHit, hit_id) is None:
        raise HitNotFoundError
    decisions = (
        await session.execute(
            select(HitDecision)
            .where(HitDecision.hit_id == hit_id)
            .order_by(HitDecision.decided_at, HitDecision.id)
        )
    ).scalars()
    return DecisionHistoryResponse(items=[to_response(d) for d in decisions])


async def latest_decisions(
    session: AsyncSession, hit_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, HitDecision]:
    """The decision currently in force for each hit (if any)."""
    ids = list(set(hit_ids))
    if not ids:
        return {}
    rows = (
        await session.execute(
            select(HitDecision)
            .where(HitDecision.hit_id.in_(ids))
            .distinct(HitDecision.hit_id)
            .order_by(
                HitDecision.hit_id,
                HitDecision.decided_at.desc(),
                HitDecision.id.desc(),
            )
        )
    ).scalars()
    return {d.hit_id: d for d in rows}


async def decisions_by_id(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, HitDecision]:
    unique = list(set(ids))
    if not unique:
        return {}
    rows = (
        await session.execute(select(HitDecision).where(HitDecision.id.in_(unique)))
    ).scalars()
    return {d.id: d for d in rows}


def hit_review_status_query() -> Select[tuple[uuid.UUID, uuid.UUID, str]]:
    """
    (hit_id, screening_log_id, review_status) for every hit, in SQL.

    Mirrors models.review_status() so lists can be filtered and counted in the
    database. Callers add their own WHERE clauses.
    """
    latest = (
        select(HitDecision.hit_id, HitDecision.decision)
        .distinct(HitDecision.hit_id)
        .order_by(
            HitDecision.hit_id, HitDecision.decided_at.desc(), HitDecision.id.desc()
        )
        .subquery("latest")
    )
    prior = aliased(HitDecision, name="prior")
    status = case(
        (latest.c.decision.is_not(None), latest.c.decision),
        (
            prior.decision == Decision.FALSE_POSITIVE,
            ReviewStatus.PREVIOUSLY_CLEARED.value,
        ),
        else_=ReviewStatus.OPEN.value,
    ).label("review_status")
    return (
        select(ScreeningHit.id, ScreeningHit.screening_log_id, status)
        .outerjoin(latest, latest.c.hit_id == ScreeningHit.id)
        .outerjoin(prior, prior.id == ScreeningHit.prior_decision_id)
    )


async def review_counts_for_logs(
    session: AsyncSession, log_filter: ColumnElement[bool]
) -> dict[ReviewStatus, int]:
    """Hit counts per review status for the screening logs matching log_filter."""
    statuses = hit_review_status_query().where(log_filter).subquery()
    rows = await session.execute(
        select(statuses.c.review_status, func.count()).group_by(
            statuses.c.review_status
        )
    )
    counts = dict.fromkeys(ReviewStatus, 0)
    for status, count in rows:
        counts[ReviewStatus(status)] = count
    return counts
