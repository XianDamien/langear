"""Stable practice ownership, independent of disposable Review Queues."""
from hashlib import sha256
import json
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from core.models import Attempt, StudySession, utcnow
from core.errors import DomainError


def resume(db, collection, scope):
    normalized = jsonable_encoder(scope)
    key = sha256(json.dumps(normalized, sort_keys=True).encode()).hexdigest()
    session = db.scalar(select(StudySession).where(StudySession.collection_id == collection.id,
        StudySession.scope_key == key, StudySession.ended_at.is_(None)))
    if session is None:
        session = StudySession(collection_id=collection.id, deck_id=scope['deck_id'], scope_key=key, scope=normalized)
        db.add(session)
        db.flush()
    return session


def finish(db, collection, session):
    pending = db.scalar(select(Attempt.id).where(Attempt.collection_id == collection.id,
        Attempt.study_session_id == session.id, Attempt.rating.is_(None)).limit(1))
    if pending:
        raise DomainError(409, 'STUDY_HAS_PENDING_ATTEMPT', '请先评分已保存的作答，再结束本轮。')
    if session.ended_at is None:
        session.ended_at = utcnow()
    return {'id': session.id, 'ended_at': session.ended_at}
