"""Authenticated Study Session and coach API."""
import asyncio
import json
import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core import coach_runtime as runtime
from core.coach import CoachService
from core.coach_cards import save_card_batch, save_card_draft
from core.coach_decks import save_deck_draft
from core.coach_schemas import CoachCardSave, CoachQuestion
from core.content import ContentService
from core.db import get_engine
from core.errors import DomainError
from core.models import CoachEvent, CoachExecution, CoachMessage, StudySession
from core.review import ReviewService
from core.review_routes import Identity, IdempotencyKey
from core.schemas import Body
from core.study_sessions import finish

router = APIRouter(prefix='/api/v1')


@router.post('/study-sessions/{session_id}/finish')
def finish_session(session_id: UUID, collection: Identity):
    with Session(get_engine(), expire_on_commit=False) as db, db.begin():
        service = ReviewService(db, collection)
        return finish(db, collection, service.repo.get(StudySession, session_id))


@router.get('/study-sessions/{session_id}/coach')
def coach_view(session_id: UUID, collection: Identity):
    from core.coach import CoachService
    with Session(get_engine(), expire_on_commit=False) as db, db.begin():
        service = CoachService(db, collection)
        service.repo.lock()
        return service.view(session_id)


@router.post('/study-sessions/{session_id}/coach/executions')
def create_execution(session_id: UUID, body: CoachQuestion, key: IdempotencyKey, collection: Identity):
    with Session(get_engine(), expire_on_commit=False) as db, db.begin():
        return CoachService(db, collection).start(session_id, body, key)


@router.post('/coach/messages/{message_id}/card-draft/save')
def save_coach_card_draft(message_id: UUID, body: CoachCardSave, collection: Identity):
    with Session(get_engine(), expire_on_commit=False) as db, db.begin():
        return save_card_draft(db, collection, message_id, body)


def latest_assistant_reply(service, session_id):
    return service.db.scalar(select(CoachMessage).where(CoachMessage.session_id == session_id,
        CoachMessage.collection_id == service.collection.id, CoachMessage.kind == 'assistant')
        .order_by(CoachMessage.created_at.desc(), CoachMessage.id.desc()).limit(1))


def confirm_draft(service, message, *, execution_id=None):
    if message is None or message.kind != 'assistant':
        raise DomainError(422, 'COACH_DRAFT_MISSING', '当前没有可确认的草稿。')
    if receipt := message.details.get('draft_confirmation'):
        return receipt
    latest = latest_assistant_reply(service, message.session_id)
    if latest is None or latest.id != message.id:
        raise DomainError(409, 'COACH_DRAFT_SUPERSEDED', '请确认教练最新给出的草稿。')
    service.expire_runs(message.session_id)
    pending = select(CoachExecution.id).where(CoachExecution.session_id == message.session_id,
        CoachExecution.status.in_(['pending', 'running']))
    if execution_id is not None:
        pending = pending.where(CoachExecution.id != execution_id)
    if service.db.scalar(pending.limit(1)):
        raise DomainError(409, 'COACH_BUSY', '请等待教练回复后再确认。')

    db, collection = service.db, service.collection
    if batch := message.details.get('card_batch_draft'):
        receipt = save_card_batch(ContentService(db, collection), batch)
    elif message.details.get('deck_draft'):
        receipt = save_deck_draft(db, collection, message.id)
    elif card := message.details.get('card_draft'):
        receipt = save_card_draft(db, collection, message.id, CoachCardSave(fields=card['fields']))
    else:
        raise DomainError(422, 'COACH_DRAFT_MISSING', '当前没有可确认的草稿。')
    message.details = {**message.details, 'draft_confirmation': receipt}
    return receipt


@router.post('/coach/messages/{message_id}/confirm')
def confirm_coach_draft(message_id: UUID, collection: Identity):
    with Session(get_engine(), expire_on_commit=False) as db, db.begin():
        service = CoachService(db, collection)
        service.repo.lock()
        return confirm_draft(service, service.repo.get(CoachMessage, message_id))


def confirm_from_chat(service, run):
    message = latest_assistant_reply(service, run.session_id)
    try:
        with service.db.begin_nested():
            receipt = confirm_draft(service, message, execution_id=run.id)
    except DomainError as error:
        text = error.message
    else:
        if message.details.get('deck_draft'):
            text = f"已创建牌组「{message.details['deck_draft']['name']}」。"
        elif message.details.get('card_draft', {}).get('kind') == 'edit':
            text = '已保存卡片修改。'
        else:
            text = f"已保存 {len(receipt['card_ids'])} 张卡片。"
    runtime.accept_answer(service.db, run, {'text': text})


@router.post('/coach/executions/{execution_id}/run')
async def run_execution(execution_id: UUID, collection: Identity):
    with Session(get_engine(), expire_on_commit=False) as db, db.begin():
        service = CoachService(db, collection)
        service.repo.lock()
        run = service.repo.get(CoachExecution, execution_id)
        if run.status == 'pending' and run.intent == 'question' and re.fullmatch(r'确认(?:保存)?[。！!]?', run.question):
            confirm_from_chat(service, run)
            return service.execution_data(run)
        args = runtime.launch(run, service)
        result = service.execution_data(run)
    runtime.schedule_run(args)
    return result


@router.post('/coach/executions/{execution_id}/retry')
def retry_execution(execution_id: UUID, collection: Identity):
    from core.models import utcnow
    with Session(get_engine(), expire_on_commit=False) as db, db.begin():
        service = CoachService(db, collection)
        service.repo.lock()
        run = service.repo.get(CoachExecution, execution_id)
        if run.status == 'running' and run.lease_until and run.lease_until < utcnow():
            run.status = 'failed'
        if run.status not in ('failed', 'cancelled'):
            return service.execution_data(run)
        service.expire_runs(run.session_id)
        # Explicit retries refresh evidence, but never change the submitted target/question.
        active = db.scalar(select(CoachExecution.id).where(CoachExecution.session_id == run.session_id,
            CoachExecution.id != run.id, CoachExecution.status.in_(['pending', 'running'])))
        if active:
            raise DomainError(409, 'COACH_BUSY', '请先等待当前回复。')
        snapshot = service.snapshot(run.session_id)
        if 'target_card_id' in run.snapshot:
            snapshot['target_card_id'] = run.snapshot['target_card_id']
        if run.target_attempt_id:
            snapshot['target_attempt'] = service.read_attempt(run, run.target_attempt_id)
        run.snapshot, run.status, run.error_code = snapshot, 'pending', None
        return service.execution_data(run)


@router.post('/coach/executions/{execution_id}/cancel')
async def cancel_execution(execution_id: UUID, collection: Identity):
    with Session(get_engine(), expire_on_commit=False) as db, db.begin():
        service = CoachService(db, collection)
        service.repo.lock()
        run = service.repo.get(CoachExecution, execution_id)
        if run.status in ('pending', 'running'):
            run.status, run.lease_until = 'cancelled', None
            runtime.append_event(db, run, 'cancelled', {})
        result = service.execution_data(run)
    task = runtime.TASKS.get(execution_id)
    if task and result['status'] == 'cancelled':
        task.cancel()
    return result


@router.get('/coach/executions/{execution_id}/events')
async def execution_events(execution_id: UUID, collection: Identity, after: int = Query(0, ge=0)):
    with Session(get_engine()) as db:
        CoachService(db, collection).repo.get(CoachExecution, execution_id)

    async def events():
        cursor = after
        for _ in range(650):
            with Session(get_engine()) as db:
                service = CoachService(db, collection)
                run = service.repo.get(CoachExecution, execution_id)
                rows = list(db.scalars(select(CoachEvent).where(CoachEvent.execution_id == execution_id,
                    CoachEvent.sequence > cursor).order_by(CoachEvent.sequence).limit(100)))
                from core.models import utcnow
                if run.status == 'running' and run.lease_until and run.lease_until < utcnow():
                    run.status, run.error_code, run.lease_until = 'failed', 'COACH_INTERRUPTED', None
                    db.commit()
                status, generation = run.status, run.generation
                payloads = [{'sequence': e.sequence, 'kind': e.kind, 'data': e.data, 'generation': e.data.get('_generation', generation)} for e in rows]
            for item in payloads:
                cursor = item['sequence']
                yield f"id: {cursor}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
            if status in ('succeeded', 'failed', 'cancelled') and len(rows) < 100:
                yield f"event: status\ndata: {json.dumps({'status': status})}\n\n"
                return
            yield ': heartbeat\n\n'
            await asyncio.sleep(0.25)
    return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


Capability = Annotated[str, Header(alias='X-Coach-Capability')]


@router.get('/internal/coach/{execution_id}/context')
def internal_context(execution_id: UUID, token: Capability):
    from core.coach_prompt import DRAFT_TOOLS, SYSTEM, TOOLS
    with Session(get_engine()) as db, db.begin():
        run, service = runtime.authorize(db, execution_id, token)
        messages = list(db.scalars(select(CoachMessage).where(CoachMessage.session_id == run.session_id,
            CoachMessage.kind.in_(['user', 'assistant']), CoachMessage.created_at < run.created_at)
            .order_by(CoachMessage.created_at.desc()).limit(20)))
        history = []
        for message in reversed(messages):
            text = message.text
            draft_data = {key: message.details[key] for key in
                          ('card_draft', 'card_batch_draft', 'deck_draft', 'draft_confirmation')
                          if key in message.details}
            if draft_data:
                text += '\n界面显示的草稿和保存记录：' + json.dumps(draft_data, ensure_ascii=False)
            history.append({'role': 'user' if message.kind == 'user' else 'assistant', 'text': text})
        while len(json.dumps(history, ensure_ascii=False).encode()) > 16_000:
            history.pop(0)
        tools = TOOLS + DRAFT_TOOLS if run.intent == 'question' else TOOLS
        return {'system_prompt': SYSTEM, 'tools': tools, 'question': run.question, 'intent': run.intent,
                'history': history, 'snapshot': run.snapshot}


class ToolRequest(Body):
    name: str = Field(max_length=80)
    arguments: dict


@router.post('/internal/coach/{execution_id}/tool')
def internal_tool(execution_id: UUID, body: ToolRequest, token: Capability):
    with Session(get_engine()) as db, db.begin():
        run, service = runtime.authorize(db, execution_id, token)
        return runtime.tool_call(db, run, service, body.name, body.arguments)


class ModelRequest(Body):
    context: dict


@router.post('/internal/coach/{execution_id}/model')
def internal_model(execution_id: UUID, body: ModelRequest, token: Capability):
    from core.coach_gemini import stream_model
    from core.config import get_settings
    from urllib.parse import urlsplit
    with Session(get_engine()) as db, db.begin():
        run, service = runtime.authorize(db, execution_id, token)
        snapshot = dict(run.snapshot)
        snapshot['question'] = run.question
        snapshot['intent'] = run.intent
        requests = list(snapshot.get('model_requests', []))
        if len(requests) >= 16:
            raise DomainError(422, 'COACH_TURN_LIMIT', '已达到本次查询上限，可继续追问。')
        settings = get_settings()
        requests.append({'model': settings.gemini_model_id,
            'endpoint': urlsplit(settings.gemini_base_url or 'https://generativelanguage.googleapis.com').hostname,
            'sdk': 'google-genai', 'prompt_version': 'study-coach/v1'})
        snapshot['model_requests'] = requests
        run.snapshot = snapshot
    def stream():
        try:
            for event in stream_model(snapshot, body.context):
                if event.get('kind') == 'message':
                    with Session(get_engine()) as audit_db, audit_db.begin():
                        current, _ = runtime.authorize(audit_db, execution_id, token)
                        audit = dict(current.snapshot)
                        requests = list(audit.get('model_requests', []))
                        if requests:
                            requests[-1] = {**requests[-1], 'response_model': event.get('model'), 'usage': event.get('usage', {})}
                            audit['model_requests'] = requests
                            current.snapshot = audit
                yield json.dumps(event, ensure_ascii=False) + '\n'
        except Exception:
            yield json.dumps({'kind': 'error', 'code': 'COACH_MODEL_FAILED'}) + '\n'
    return StreamingResponse(stream(), media_type='application/x-ndjson', headers={'X-Accel-Buffering': 'no'})
