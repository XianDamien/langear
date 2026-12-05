"""Deterministic correction of the latest rating, at its original review time."""
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from sqlalchemy import select
from fastapi.encoders import jsonable_encoder
from core.models import Attempt, Card, RatingCorrection
from core.review import QUEUES, conflict
from core.scheduling import SCHEDULE_FIELDS, options, schedule


def eligibility(service, attempt, card):
    if not attempt.rating:
        return '这次作答尚未评分。'
    newer = service.db.scalar(select(Attempt.id).where(
        Attempt.collection_id == service.collection.id, Attempt.card_id == card.id,
        (Attempt.created_at > attempt.created_at) | ((Attempt.created_at == attempt.created_at) & (Attempt.id > attempt.id))).limit(1))
    if newer:
        return '该卡片已有更新的作答，仅可回看。'
    if not attempt.schedule_before or not attempt.scheduling_snapshot:
        return '这条旧记录没有评分前快照，仅可回看。'
    revision = (attempt.rating_result or {}).get('card', {}).get('card_schedule_revision')
    if card.schedule_revision != revision:
        return '此后卡片调度已发生变化，仅可回看。'
    return None


def original_card(attempt, card):
    values = deepcopy(attempt.schedule_before)
    for field in ('due_at', 'last_reviewed_at'):
        if values.get(field):
            values[field] = datetime.fromisoformat(values[field]).astimezone(UTC)
    return SimpleNamespace(id=card.id, **values)


def history(service, attempt_id):
    attempt = service.repo.get(Attempt, attempt_id)
    card = service.repo.get(Card, attempt.card_id)
    reason = eligibility(service, attempt, card)
    rendered = service.front(card)
    rendered['front'] = attempt.front_snapshot
    return {'attempt': service.attempt_data(attempt), 'card': rendered,
            'card_schedule_revision': card.schedule_revision,
            'correction': {'allowed': reason is None, 'reason': reason},
            'rating_options': options(original_card(attempt, card), attempt.rated_at.astimezone(UTC), service.collection,
                                      attempt.scheduling_snapshot) if reason is None else
                              [{'rating': r, 'display_interval': '—'} for r in ('again', 'hard', 'good', 'easy')]}


def correct(service, attempt_id, body, key):
    operation = 'correct:' + str(attempt_id)
    replay, fingerprint = service.replay(key, operation, body.model_dump())
    if replay is not None:
        return replay
    attempt = service.repo.get(Attempt, attempt_id)
    card = service.lock_card(attempt.card_id)
    reason = eligibility(service, attempt, card)
    if reason:
        conflict('RATING_CORRECTION_UNAVAILABLE', reason)
    if (attempt.rating != body.expected_rating or attempt.rating_revision != body.rating_revision
            or card.schedule_revision != body.card_schedule_revision):
        conflict('RATING_CORRECTION_CONFLICT', '评分或调度已变化，请重新加载这次作答。')
    before = {'rating': attempt.rating, 'rating_revision': attempt.rating_revision,
              'rated_at': attempt.rated_at, 'rating_result': attempt.rating_result}
    state = schedule(original_card(attempt, card), body.rating, attempt.rated_at.astimezone(UTC),
                     service.collection, attempt.scheduling_snapshot)
    for name in SCHEDULE_FIELDS:
        setattr(card, name, state[name])
    card.schedule_revision += 1
    attempt.rating = body.rating
    attempt.rating_revision += 1
    attempt.scheduled_interval_days = state['interval_days']
    attempt.fsrs_config_version = state['fsrs_state']['fsrs_config_version']
    attempt.fsrs_algorithm_version = state['fsrs_state']['fsrs_algorithm_version']
    result = {'attempt_id': attempt.id, 'rating': attempt.rating, 'rated_at': attempt.rated_at,
              'rating_revision': attempt.rating_revision,
              'card': {**state, 'id': card.id, 'card_schedule_revision': card.schedule_revision}}
    attempt.rating_result = jsonable_encoder(result)
    service.db.add(RatingCorrection(collection_id=service.collection.id, attempt_id=attempt.id,
                                   before=jsonable_encoder(before), after=jsonable_encoder(result)))
    q = QUEUES.get(service.collection.id)
    if q:
        q.undo = None
        if not service.pending():
            q.current, q.token = None, None
    return service.receipt(key, operation, fingerprint, result)
