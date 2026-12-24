"""Read-only evidence and idempotent conversation facts for Study Sessions."""
from hashlib import sha256
import json
from uuid import UUID
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, or_, select
from core.content import ContentService
from core.errors import DomainError
from core.models import Attempt, Card, CoachMessage, CoachExecution, Deck, Note, StudySession, utcnow
from core.repository import ContentRepository

MAX_CONTEXT_BYTES = 180_000
LESSON_PAGE_TARGET_BYTES = 48_000


def reference(attempt):
    return {'attempt_id': str(attempt.id), 'card_id': str(attempt.card_id),
            'deck_id': str(attempt.practice_deck_id or attempt.quota_deck_id), 'type': 'attempt'}


def audio_feedback(attempt):
    return (attempt.input_type == 'audio' and attempt.media_asset_id is not None
            and bool(attempt.note_snapshot.get('reference_audio'))
            and attempt.ai_status == 'succeeded' and isinstance(attempt.ai_feedback, dict))


def evidence(attempt):
    # Deliberately omit media keys, signed URLs and raw provider logs.
    return jsonable_encoder({'session_id': attempt.study_session_id, **reference(attempt),
        'practiced_at': attempt.created_at, 'source_version': attempt.updated_at,
        'original': attempt.note_snapshot.get('english'),
        'note_snapshot': {k: v for k, v in attempt.note_snapshot.items() if k not in ('reference_audio', 'image')},
        'front_snapshot': {k: v for k, v in attempt.front_snapshot.items() if k not in ('reference_audio', 'image')},
        'back_snapshot': {k: v for k, v in attempt.back_snapshot.items() if k not in ('reference_audio', 'image')},
        'answer_snapshot': {k: v for k, v in attempt.answer_snapshot.items() if k not in ('reference_audio', 'image')},
        'answer': attempt.answer_snapshot.get('english'),
        'input': attempt.input_snapshot.get('text'),
        'transcription': (attempt.asr_result or {}).get('text'),
        'ai_status': attempt.ai_status, 'audio_evaluated': audio_feedback(attempt),
        'feedback': attempt.ai_feedback})


class CoachService:
    def __init__(self, db, collection):
        self.db, self.collection = db, collection
        self.repo = ContentRepository(db, collection)

    def session(self, session_id):
        return self.repo.get(StudySession, session_id)

    def attempts(self, session_id):
        self.session(session_id)
        return list(self.db.scalars(select(Attempt).where(Attempt.collection_id == self.collection.id,
            Attempt.study_session_id == session_id).order_by(Attempt.created_at, Attempt.id)))

    def sync_feedback(self, session_id):
        for attempt in self.attempts(session_id):
            if attempt.input_type != 'audio' and attempt.ai_status == 'skipped':
                continue
            key = 'feedback:' + str(attempt.id)
            message = self.db.scalar(select(CoachMessage).where(CoachMessage.session_id == session_id,
                CoachMessage.source_key == key))
            details = {'status': attempt.ai_status, 'source_version': attempt.updated_at.isoformat()}
            feedback = attempt.ai_feedback or {}
            summary = next((feedback.get(k) for k in ('summary', 'completeness', 'pronunciation', 'fluency')
                            if isinstance(feedback.get(k), str) and feedback[k].strip()), None)
            text = (summary or '本次反馈已完成。')[:500] if attempt.ai_status == 'succeeded' else (
                '本次反馈生成失败，可回到卡片重试。' if attempt.ai_status == 'failed' else '本次反馈正在生成。')
            if message is None:
                message = CoachMessage(collection_id=self.collection.id, session_id=session_id,
                    source_key=key, kind='feedback', created_at=attempt.created_at)
                self.db.add(message)
            message.text, message.references, message.details = text, [reference(attempt)], details
        self.db.flush()

    def view(self, session_id):
        self.expire_runs(session_id)
        session = self.session(session_id)
        self.sync_feedback(session_id)
        messages = list(self.db.scalars(select(CoachMessage).where(CoachMessage.session_id == session_id,
            CoachMessage.collection_id == self.collection.id).order_by(CoachMessage.created_at, CoachMessage.id)))
        executions = list(self.db.scalars(select(CoachExecution).where(CoachExecution.session_id == session_id,
            CoachExecution.collection_id == self.collection.id).order_by(CoachExecution.created_at)))
        return {'session_id': session.id, 'ended_at': session.ended_at,
                'messages': [self.message_data(m) for m in messages],
                'executions': [self.execution_data(e) for e in executions]}

    def expire_runs(self, session_id):
        for run in self.db.scalars(select(CoachExecution).where(CoachExecution.session_id == session_id,
                CoachExecution.collection_id == self.collection.id, CoachExecution.status == 'running')):
            if run.lease_until and run.lease_until < utcnow():
                run.status, run.error_code, run.lease_until = 'failed', 'COACH_INTERRUPTED', None
        self.db.flush()

    @staticmethod
    def message_data(message):
        return {k: getattr(message, k) for k in ('id', 'kind', 'text', 'references', 'details', 'created_at')}

    @staticmethod
    def execution_data(run):
        return {k: getattr(run, k) for k in ('id', 'status', 'question', 'intent', 'target_attempt_id', 'error_code', 'generation')}

    def snapshot(self, session_id):
        attempts = self.attempts(session_id)
        complete = [a for a in attempts if audio_feedback(a)]
        recent = [evidence(a) for a in complete[-10:]]
        data = {'session_id': str(session_id), 'recent_feedback': recent,
            'feedback_notice': '没有已完成的双音频反馈。' if not recent else None,
            'unfinished': [{'attempt_id': str(a.id), 'ai_status': a.ai_status} for a in attempts
                           if a.input_type == 'audio' and a.ai_status in ('pending', 'processing', 'failed')],
            'coverage': {'total': len(attempts), 'completed_audio': len(complete),
                         'pending': sum(a.ai_status in ('pending', 'processing') for a in attempts),
                         'failed': sum(a.ai_status == 'failed' for a in attempts)},
            'versions': [{'attempt_id': str(a.id), 'version': a.updated_at.isoformat()} for a in attempts]}
        if len(json.dumps(data, ensure_ascii=False).encode()) > MAX_CONTEXT_BYTES:
            raise DomainError(422, 'COACH_CONTEXT_TOO_LARGE', '反馈超过上下文预算，问题已保留，请稍后重试。')
        return data

    def start(self, session_id, body, key):
        self.repo.lock()
        self.session(session_id)
        payload = body.model_dump(mode='json')
        if body.target_card_id is None:
            payload.pop('target_card_id')
        fingerprint = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        existing = self.db.scalar(select(CoachExecution).where(CoachExecution.collection_id == self.collection.id,
            CoachExecution.request_key == key))
        if existing:
            if existing.payload_hash != fingerprint or existing.session_id != session_id:
                raise DomainError(409, 'IDEMPOTENCY_KEY_REUSED', '请求标识已被其他问题使用。')
            return self.execution_data(existing)
        self.expire_runs(session_id)
        active = self.db.scalar(select(CoachExecution).where(CoachExecution.session_id == session_id,
            CoachExecution.status.in_(['pending', 'running'])))
        if active:
            raise DomainError(409, 'COACH_BUSY', '请等待当前回复或取消后重试。')
        if body.target_attempt_id:
            self.repo.get(Attempt, body.target_attempt_id)
        snapshot = self.snapshot(session_id)
        if body.target_card_id:
            self.repo.get(Card, body.target_card_id)
            snapshot['target_card_id'] = str(body.target_card_id)
        if body.target_attempt_id:
            snapshot['target_attempt'] = evidence(self.repo.get(Attempt, body.target_attempt_id))
        run = CoachExecution(collection_id=self.collection.id, session_id=session_id, request_key=key,
            payload_hash=fingerprint, question=body.text.strip(), intent=body.intent,
            target_attempt_id=body.target_attempt_id, snapshot=snapshot)
        self.db.add(run)
        self.db.flush()
        self.db.add(CoachMessage(collection_id=self.collection.id, session_id=session_id,
            source_key='question:' + str(run.id), kind='user', text=run.question,
            references=[reference(self.repo.get(Attempt, body.target_attempt_id))] if body.target_attempt_id else [],
            details={'execution_id': str(run.id), 'intent': run.intent}))
        return self.execution_data(run)

    def read_attempt(self, run, attempt_id):
        try:
            key = UUID(str(attempt_id))
        except ValueError:
            raise DomainError(422, 'INVALID_COACH_TOOL', '无效作答标识。') from None
        attempt = self.repo.get(Attempt, key)
        if attempt.study_session_id != run.session_id and attempt.id != run.target_attempt_id:
            raise DomainError(403, 'COACH_ATTEMPT_OUTSIDE_SESSION', '只能读取本轮记录或明确指定的历史作答。')
        return evidence(attempt)

    def page(self, run, offset=0, limit=10):
        attempts = self.attempts(run.session_id)
        return {'records': [evidence(a) for a in attempts[offset:offset+limit]],
                'total': len(attempts), 'next_offset': offset+limit if offset+limit < len(attempts) else None}

    def lesson_cards(self, run, offset, limit):
        deck = self.repo.get(Deck, self.session(run.session_id).deck_id)
        deck_ids = self.repo.descendants(deck.id)
        membership = select(Card.id).where(
            Card.collection_id == Note.collection_id,
            Card.note_id == Note.id,
            or_(Card.deck_id.in_(deck_ids), Card.original_deck_id.in_(deck_ids)),
        ).exists()
        scope = (Note.collection_id == self.collection.id, membership)
        total = self.db.scalar(select(func.count()).select_from(Note).where(*scope))
        if offset >= total:
            return {'lesson': deck.name, 'cards': [], 'total': total, 'next_offset': None}
        notes = self.db.scalars(select(Note).where(*scope).order_by(Note.id).offset(offset).limit(limit))
        content = ContentService(self.db, self.collection)
        text_fields = {}
        cards, page_bytes = [], 0
        for note in notes:
            if note.note_type_id not in text_fields:
                text_fields[note.note_type_id] = [
                    field.key for field in content.fields_for(note.note_type_id) if field.kind == 'text'
                ]
            fields = {key: note.fields[key] for key in text_fields[note.note_type_id] if key in note.fields}
            card = {'note_id': str(note.id), 'fields': fields}
            card_bytes = len(json.dumps(card, ensure_ascii=False).encode())
            # Keep the whole note even when it needs a page of its own.
            if cards and page_bytes + card_bytes > LESSON_PAGE_TARGET_BYTES:
                break
            cards.append(card)
            page_bytes += card_bytes
        end = offset + len(cards)
        return {'lesson': deck.name, 'cards': cards, 'total': total,
                'next_offset': end if cards and end < total else None}
