"""
Carrying review decisions over to rescreens (ADR 0006).

A new hit is linked to the latest decision on an *equivalent* earlier hit:
same counterparty (subject_key + subject_hash) and same list entry with the same
content (source_list + list_external_id + entry_content_hash). Any change on
either side breaks the equivalence, so the hit re-alerts as new.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.review.models import HitDecision
from src.screening.models import ScreeningHit, ScreeningLog

# (subject_key, subject_hash, source_list, list_external_id, entry_content_hash)
PriorKey = tuple[str, str, str, str, str]


def canonical(value: str) -> str:
    """
    Formatting-insensitive form of an attribute for the subject hash.

    Deliberately frozen and independent of the matching normaliser: changing how
    names are matched (e.g. ADR 0007) must not change counterparty identity, or
    every earlier decision would silently stop carrying over.
    """
    stripped = re.sub(r"[^\w\s]", " ", value.lower())
    return re.sub(r"\s+", " ", stripped).strip()


@dataclass(frozen=True)
class Subject:
    """Who was screened. key is None when there is no stable record id."""

    key: str | None
    hash: str


def subject_for(record_id: str | None, attributes: Mapping[str, str]) -> Subject:
    """
    Build the counterparty identity from its record id and screened attributes.

    Attributes are normalised so formatting differences (case, punctuation,
    spacing) do not count as changes; any substantive change does.
    """
    normalised = {
        field: canonical(value)
        for field, value in attributes.items()
        if value and canonical(value)
    }
    digest = hashlib.sha256(
        json.dumps(normalised, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    key = (record_id or "").strip() or None
    return Subject(key=key, hash=digest)


def prior_key(
    subject: Subject, source_list: str, list_external_id: str, content_hash: str | None
) -> PriorKey | None:
    if subject.key is None or not content_hash:
        return None
    return (subject.key, subject.hash, source_list, list_external_id, content_hash)


async def find_prior_decisions(
    session: AsyncSession, subjects: Iterable[Subject]
) -> dict[PriorKey, uuid.UUID]:
    """Latest decision id per equivalent (subject, list entry) for these subjects."""
    keys = {s.key for s in subjects if s.key is not None}
    if not keys:
        return {}
    rows = await session.execute(
        select(
            ScreeningLog.subject_key,
            ScreeningLog.subject_hash,
            ScreeningHit.source_list,
            ScreeningHit.list_external_id,
            ScreeningHit.entry_content_hash,
            HitDecision.id,
        )
        .join(ScreeningHit, ScreeningHit.id == HitDecision.hit_id)
        .join(ScreeningLog, ScreeningLog.id == ScreeningHit.screening_log_id)
        .where(
            ScreeningLog.subject_key.in_(keys),
            ScreeningLog.subject_hash.is_not(None),
            ScreeningHit.entry_content_hash.is_not(None),
        )
        .order_by(HitDecision.decided_at, HitDecision.id)
    )
    latest: dict[PriorKey, uuid.UUID] = {}
    for key, digest, source, external_id, content, decision_id in rows:
        latest[(key, digest, source, external_id, content)] = decision_id  # later wins
    return latest
