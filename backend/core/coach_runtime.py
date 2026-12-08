"""Execution receipts, bounded leases and the authenticated Pi callback protocol."""
import asyncio
from datetime import timedelta
import hashlib
import hmac
import json
from uuid import UUID
import httpx
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from core.coach import CoachService, MAX_CONTEXT_BYTES, reference
from core.coach_cards import CARD_BATCH_TOOL, card_tool, propose_card_batch
from core.coach_decks import DECK_DRAFT_TOOL, propose_deck_draft
from core.coach_prompt import CARD_TOOL_NAMES
from core.coach_schemas import CoachAnswer
from core.config import get_settings
from core.db import get_engine
from core.errors import DomainError
from core.models import Collection, CoachEvent, CoachExecution, CoachMessage, utcnow

LEASE_SECONDS = 180


def capability(run):
    key = get_settings().confirmation_secret.encode()
    return hmac.new(key, f'coach:{run.id}:{run.generation}'.encode(), hashlib.sha256).hexdigest()


def authorize(db, execution_id, token):
    run = db.scalar(select(CoachExecution).where(CoachExecution.id == execution_id).with_for_update())
    if (run is None or not token or not hmac.compare_digest(token, capability(run))
            or run.status != 'running' or not run.lease_until or run.lease_until < utcnow()):
        raise DomainError(403, 'COACH_EXECUTION_UNAVAILABLE', '执行已结束或不可访问。')
    collection = db.get(Collection, run.collection_id)
    return run, CoachService(db, collection)


def append_event(db, run, kind, data):
    seq = (db.scalar(select(func.max(CoachEvent.sequence)).where(CoachEvent.execution_id == run.id)) or 0) + 1
    event = CoachEvent(collection_id=run.collection_id, execution_id=run.id,
                       sequence=seq, kind=kind, data=jsonable_encoder({**data, '_generation': run.generation}))
    db.add(event)
    db.flush()
    return {'sequence': seq, 'kind': kind, 'data': event.data}


def accept_answer(db, run, answer):
    answer = CoachAnswer.model_validate(answer)
    service = CoachService(db, db.get(Collection, run.collection_id))
    refs = []
    read_ids = set(run.snapshot.get('read_attempt_ids', []))
    allowed = read_ids | {r['attempt_id'] for r in run.snapshot['recent_feedback']}
    if run.target_attempt_id:
        allowed.add(str(run.target_attempt_id))
    for attempt_id in dict.fromkeys(answer.attempt_ids):
        if str(attempt_id) not in allowed:
            raise DomainError(422, 'COACH_EVIDENCE_REQUIRED', '引用缺少已读取的评估证据。')
        from core.models import Attempt
        attempt = service.repo.get(Attempt, attempt_id)
        refs.append(reference(attempt))
    summary = answer.is_summary or run.intent == 'summary'
    all_ids = {v['attempt_id'] for v in run.snapshot['versions']}
    full = all_ids <= read_ids if summary else False
    content_events = [{'kind': e.kind, 'data': e.data} for e in db.scalars(select(CoachEvent).where(
        CoachEvent.execution_id == run.id).order_by(CoachEvent.sequence))
        if e.data.get('_generation') == run.generation and (e.kind == 'text_delta' or e.kind.startswith('tool_'))]
    streamed = ''.join(e['data'].get('text', '') for e in content_events if e['kind'] == 'text_delta')
    if not streamed.endswith(answer.text):
        content_events.append({'kind': 'text_delta', 'data': {'text': answer.text}})
    details = {'execution_id': str(run.id), 'coverage': run.snapshot['coverage'],
               'is_summary': summary, 'complete': full,
               'analyzed_attempt_ids': sorted(read_ids | {r['attempt_id'] for r in run.snapshot['recent_feedback']}),
               'source_versions': run.snapshot['versions'], 'read_versions': run.snapshot.get('read_versions', {}),
               'model_requests': run.snapshot.get('model_requests', []), 'generation': run.generation,
               'tool_events': [e for e in content_events if e['kind'].startswith('tool_')],
               'content_events': content_events}
    for key in ('card_draft', 'deck_draft', 'card_batch_draft'):
        if draft := run.snapshot.get(key):
            details[key] = draft
    text = answer.text
    if summary:
        c = run.snapshot['coverage']
        text = f"{'本轮总结' if full else '部分总结'}：共 {c['total']} 次练习，已完成双音频评估 {c['completed_audio']}，待处理 {c['pending']}，失败 {c['failed']}。\n\n" + text
        content_events.insert(0, {'kind': 'text_delta', 'data': {'text': text[:-len(answer.text)]}})
    source_key = 'answer:' + str(run.id)
    message = db.scalar(select(CoachMessage).where(CoachMessage.session_id == run.session_id,
                                                   CoachMessage.source_key == source_key))
    if message is None:
        message = CoachMessage(collection_id=run.collection_id, session_id=run.session_id,
                               source_key=source_key, kind='assistant')
        db.add(message)
    message.text, message.references, message.details = text, refs, details
    run.status, run.lease_until = 'succeeded', None
    append_event(db, run, 'answer', {'text': text, 'references': refs, 'details': details})


def tool_call(db, run, service, name, args):
    if name == 'list_lesson_cards':
        offset, limit = args.get('offset', 0), args.get('limit', 30)
        if set(args) - {'offset', 'limit'} or type(offset) is not int or offset < 0 or (
                type(limit) is not int or not 1 <= limit <= 100):
            raise DomainError(422, 'INVALID_COACH_TOOL', '无效课文卡片分页参数。')
        return service.lesson_cards(run, offset, limit)
    if name in CARD_TOOL_NAMES or name in (DECK_DRAFT_TOOL, CARD_BATCH_TOOL):
        if run.intent != 'question':
            raise DomainError(422, 'COACH_DRAFT_INVALID', '总结本轮时不能生成草稿。')
        if name == DECK_DRAFT_TOOL:
            result = propose_deck_draft(run, service, args)
            draft_key = 'deck_draft'
        elif name == CARD_BATCH_TOOL:
            result = propose_card_batch(run, service, args)
            draft_key = 'card_batch_draft'
        else:
            result = card_tool(run, service, name, args)
            draft_key = 'card_draft' if name != 'get_card_for_edit' else None
        if draft_key:
            run.snapshot = {key: value for key, value in run.snapshot.items()
                            if key not in ('card_draft', 'deck_draft', 'card_batch_draft') or key == draft_key}
        return result
    if name == 'get_attempt':
        if set(args) != {'attempt_id'}:
            raise DomainError(422, 'INVALID_COACH_TOOL', '无效查询参数。')
        result = service.read_attempt(run, args['attempt_id'])
        records = [result]
    elif name == 'list_session_records':
        if set(args) - {'offset', 'limit'}:
            raise DomainError(422, 'INVALID_COACH_TOOL', '无效查询参数。')
        offset, limit = args.get('offset', 0), args.get('limit', 10)
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10:
            raise DomainError(422, 'INVALID_COACH_TOOL', '无效分页参数。')
        result = service.page(run, offset, limit)
        records = result['records']
    else:
        raise DomainError(422, 'INVALID_COACH_TOOL', '只允许读取已授权的练习记录。')
    if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_CONTEXT_BYTES:
        raise DomainError(422, 'COACH_CONTEXT_TOO_LARGE', '查询结果超过上下文预算。')
    snapshot = dict(run.snapshot)
    snapshot['read_attempt_ids'] = sorted(set(snapshot.get('read_attempt_ids', [])) | {r['attempt_id'] for r in records})
    snapshot['read_versions'] = {**snapshot.get('read_versions', {}), **{r['attempt_id']: r['source_version'] for r in records}}
    run.snapshot = snapshot
    return result


async def forward_run(execution_id, generation, token):
    settings = get_settings()
    async with httpx.AsyncClient(timeout=httpx.Timeout(150, connect=10), trust_env=False) as client:
        async with client.stream('POST', settings.dialogue_agent_url.rstrip('/') + '/coach',
            headers={'Authorization': 'Bearer ' + settings.dialogue_agent_token.get_secret_value()},
            json={'execution_id': str(execution_id), 'capability': token,
                  'callback_url': settings.coach_callback_url.rstrip('/')}) as response:
            response.raise_for_status()
            size = 0
            async for line in response.aiter_lines():
                size += len(line)
                if size > 2_000_000:
                    raise ValueError('Coach stream limit')
                if not line:
                    continue
                event = json.loads(line)
                with Session(get_engine()) as db, db.begin():
                    run = db.scalar(select(CoachExecution).where(CoachExecution.id == execution_id).with_for_update())
                    if run.status != 'running' or run.generation != generation:
                        return
                    run.lease_until = utcnow() + timedelta(seconds=LEASE_SECONDS)
                    kind = event.get('kind')
                    if kind == 'result':
                        accept_answer(db, run, event['data'])
                    elif kind in ('text_delta', 'tool_start', 'tool_update', 'tool_end', 'tool_error'):
                        append_event(db, run, kind, event.get('data', {}))
                    else:
                        raise ValueError('Invalid coach event')


async def drive(execution_id, generation, token):
    error_code = 'COACH_REQUEST_FAILED'
    try:
        await asyncio.wait_for(forward_run(execution_id, generation, token), timeout=150)
        error_code = 'COACH_NO_ANSWER'
    except asyncio.CancelledError:
        error_code = 'COACH_CANCELLED'
        raise
    except Exception:
        error_code = 'COACH_REQUEST_FAILED'
    finally:
        with Session(get_engine()) as db, db.begin():
            run = db.scalar(select(CoachExecution).where(CoachExecution.id == execution_id).with_for_update())
            if run and run.generation == generation and run.status == 'running':
                run.status, run.error_code, run.lease_until = 'failed', error_code, None
                append_event(db, run, 'failed', {'code': error_code})


TASKS = {}


def launch(run, service):
    settings = get_settings()
    if not settings.dialogue_agent_token:
        raise DomainError(503, 'COACH_NOT_CONFIGURED', '口语教练暂未配置，问题已保留。')
    if run.status == 'running' and run.lease_until and run.lease_until > utcnow():
        return None
    if run.status in ('succeeded', 'cancelled', 'failed'):
        return None
    snapshot = service.snapshot(run.session_id)
    if 'target_card_id' in run.snapshot:
        snapshot['target_card_id'] = run.snapshot['target_card_id']
    if run.target_attempt_id:
        snapshot['target_attempt'] = service.read_attempt(run, run.target_attempt_id)
    run.snapshot = snapshot
    run.status, run.generation = 'running', run.generation + 1
    run.lease_until = utcnow() + timedelta(seconds=LEASE_SECONDS)
    return (run.id, run.generation, capability(run))


def schedule_run(args):
    if args:
        task = asyncio.create_task(drive(*args))
        TASKS[args[0]] = task
        task.add_done_callback(lambda done: TASKS.pop(args[0], None) if TASKS.get(args[0]) is done else None)
