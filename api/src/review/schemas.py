import uuid
from datetime import datetime
from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator

from src.review.models import Decision, ReasonCode


class DecisionRequest(BaseModel):
    decision: Decision
    reason_code: ReasonCode | None = None
    comment: str | None = Field(default=None, max_length=4000)
    # Self-declared until authentication exists (ADR 0006)
    decided_by: str = Field(min_length=1, max_length=200)

    @field_validator("comment", "decided_by", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _check_rules(self) -> Self:
        if self.decision == Decision.FALSE_POSITIVE and self.reason_code is None:
            raise ValueError("A false positive needs a reason.")
        if self.decision != Decision.FALSE_POSITIVE and self.reason_code is not None:
            raise ValueError("Reasons apply to false positives only.")
        needs_comment = (
            self.decision in (Decision.TRUE_MATCH, Decision.NEEDS_INFO)
            or self.reason_code == ReasonCode.OTHER
        )
        if needs_comment and not self.comment:
            raise ValueError("Add a comment explaining this decision.")
        return self


class DecisionResponse(BaseModel):
    decision_id: uuid.UUID
    hit_id: uuid.UUID
    decision: str
    reason_code: str | None
    comment: str | None
    decided_by: str
    decided_at: datetime


class DecisionHistoryResponse(BaseModel):
    items: list[DecisionResponse]  # oldest first
