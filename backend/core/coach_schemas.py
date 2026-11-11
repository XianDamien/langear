from typing import Literal
from uuid import UUID
from pydantic import Field, field_validator
from core.schemas import Body


class CoachQuestion(Body):
    text: str = Field(min_length=1, max_length=4000)
    intent: Literal['question', 'summary'] = 'question'
    target_attempt_id: UUID | None = None

    @field_validator('text')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('Question cannot be blank')
        return value


class CoachAnswer(Body):
    text: str = Field(min_length=1, max_length=16000)
    attempt_ids: list[UUID] = Field(default_factory=list, max_length=100)
    is_summary: bool = False
