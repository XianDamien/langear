import pytest
from core.review import QUEUES
from core_tests.test_review import make_note, queue, next_card, flip, rate


def test_study_session_survives_queue_rebuild_and_ends_explicitly(client, account):
    make_note(client, account)
    q = queue(client, account)
    current = next_card(client, q)
    session_id = current["study_session_id"]
    saved = flip(client, q, current).json()
    assert saved["attempt"]["study_session_id"] == session_id
    QUEUES.clear()
    rebuilt = next_card(client, queue(client, account))
    assert rebuilt["study_session_id"] == session_id
    assert rebuilt["attempt"]["id"] == saved["attempt"]["id"]
    blocked = client.post(f"/api/v1/study-sessions/{session_id}/finish")
    assert blocked.status_code == 409
    assert rate(client, rebuilt["queue_id"], rebuilt).status_code == 200
    assert client.post(f"/api/v1/study-sessions/{session_id}/finish").status_code == 200
    assert next_card(client, queue(client, account))["study_session_id"] != session_id


def test_queue_filters_do_not_start_another_study_session(client, account):
    make_note(client, account)
    session_id = next_card(client, queue(client, account))['study_session_id']
    rebuilt = client.post('/api/v1/review/queues', json={'scope': {'deck_id': account['deck_id'],
        'include_descendants': False, 'exclude_imported': True,
        'card_template_keys': ['vocabulary_english_to_chinese']}})
    assert rebuilt.status_code == 200, rebuilt.text
    assert next_card(client, rebuilt.json()['queue_id'])['study_session_id'] == session_id


def test_deleting_a_practiced_deck_preserves_moved_card_history(client, account):
    from core_tests.test_content_api import delete
    item = make_note(client, account)
    q = queue(client, account)
    saved = flip(client, q, next_card(client, q)).json()
    assert rate(client, q, saved).status_code == 200
    destination = client.post('/api/v1/decks', json={'name': 'Keep my cards'}).json()['id']
    assert client.put('/api/v1/cards/' + item['cards'][0]['id'] + '/deck', json={'deck_id': destination}).status_code == 200
    assert delete(client, 'decks', account['deck_id'])['deleted'] is True
    historical = client.get('/api/v1/attempts/' + saved['attempt']['id'] + '/history')
    assert historical.status_code == 200, historical.text
    assert historical.json()['attempt']['rating'] == 'good'


def test_latest_rating_can_be_corrected_without_losing_current_answer(client, account):
    make_note(client, account)
    make_note(client, account, {'word': 'river', 'meaning': '河流'})
    q = queue(client, account)
    first = flip(client, q, next_card(client, q)).json()
    assert rate(client, q, first).status_code == 200
    current = flip(client, q, next_card(client, q)).json()
    historical = client.get('/api/v1/attempts/' + first['attempt']['id'] + '/history').json()
    assert historical['correction']['allowed'] is True
    from uuid6 import uuid7
    key = str(uuid7())
    path = '/api/v1/attempts/' + first['attempt']['id'] + '/rating-correction'
    body = {'rating': 'again', 'expected_rating': 'good',
            'rating_revision': historical['attempt']['rating_revision'],
            'card_schedule_revision': historical['card_schedule_revision']}
    response = client.put(path, json=body, headers={'Idempotency-Key': key})
    assert response.status_code == 200, response.text
    assert response.json()['card']['reps'] == 1
    assert client.put(path, json=body, headers={'Idempotency-Key': key}).json() == response.json()
    restored = next_card(client, q)
    assert restored['attempt']['id'] == current['attempt']['id']
    assert client.get('/api/v1/attempts/' + first['attempt']['id']).json()['rating'] == 'again'
    assert client.put(path, json=body, headers={'Idempotency-Key': str(uuid7())}).status_code == 409


def test_coach_feedback_summary_is_idempotent_and_does_not_start_agent(client, account, engine):
    from sqlalchemy.orm import Session
    from core.models import Attempt
    from uuid import UUID
    make_note(client, account, {'english': 'I came home.', 'chinese': '我回家了。'}, 'sentence_translation')
    q = queue(client, account)
    saved = flip(client, q, next_card(client, q), {'type': 'text', 'text': 'I come home.'}).json()['attempt']
    with Session(engine) as db, db.begin():
        attempt = db.get(Attempt, UUID(saved['id']))
        attempt.ai_status = 'succeeded'
        attempt.ai_feedback = {'summary': '注意过去时', 'completeness': 'came 表示过去'}
    path = '/api/v1/study-sessions/' + saved['study_session_id'] + '/coach'
    first = client.get(path)
    assert first.status_code == 200, first.text
    second = client.get(path).json()
    assert first.json()['messages'] == second['messages']
    assert len(second['messages']) == 1
    assert second['messages'][0]['references'][0]['attempt_id'] == saved['id']
    assert second['executions'] == []


def test_coach_injects_latest_ten_complete_audio_records_and_scopes_tools(client, account, engine, monkeypatch):
    from datetime import UTC, datetime, timedelta
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from uuid import UUID
    from uuid6 import uuid7
    from core.models import Attempt, Card, MediaAsset, CoachExecution
    from core.config import get_settings
    from core.coach_runtime import capability
    from pydantic import SecretStr
    make_note(client, account)
    q = queue(client, account)
    session_id = next_card(client, q)['study_session_id']
    ids = []
    with Session(engine) as db, db.begin():
        card = db.scalar(select(Card))
        media = MediaAsset(collection_id=card.collection_id, object_key='test/coach/audio', kind='audio')
        db.add(media)
        db.flush()
        for i in range(14):
            attempt = Attempt(collection_id=card.collection_id, card_id=card.id, note_id=card.note_id,
                card_template_id=card.card_template_id, study_session_id=UUID(session_id), practice_deck_id=card.deck_id,
                note_snapshot={'english': 'I came home.', 'reference_audio': str(media.id)},
                front_snapshot={}, back_snapshot={}, answer_snapshot={'english': 'I came home.'},
                input_type='audio', input_snapshot={'type': 'audio'}, media_asset_id=media.id,
                rating='good', rated_at=datetime.now(UTC), created_at=datetime.now(UTC) + timedelta(seconds=i),
                ai_status='succeeded' if i < 12 else 'pending' if i == 12 else 'failed',
                ai_feedback={'summary': str(i), 'nested': {'complete_json': ['keep', i]}} if i < 12 else None)
            db.add(attempt)
            db.flush()
            ids.append(str(attempt.id))
    path = f'/api/v1/study-sessions/{session_id}/coach/executions'
    key = str(uuid7())
    question = {'text': '这些错误为什么反复出现？', 'target_attempt_id': ids[0]}
    created = client.post(path, json=question, headers={'Idempotency-Key': key})
    assert created.status_code == 200, created.text
    assert client.post(path, json=question, headers={'Idempotency-Key': key}).json() == created.json()
    run_id = created.json()['id']
    with Session(engine) as db, db.begin():
        run = db.get(CoachExecution, UUID(run_id))
        run.status, run.generation, run.lease_until = 'running', 1, datetime.now(UTC) + timedelta(minutes=3)
        token = capability(run)
    headers = {'X-Coach-Capability': token}
    base = f'/api/v1/internal/coach/{run_id}'
    assert client.get(base + '/context', headers={'X-Coach-Capability': 'bad'}).status_code == 403
    context = client.get(base + '/context', headers=headers).json()
    recent = context['snapshot']['recent_feedback']
    assert [r['attempt_id'] for r in recent] == ids[2:12]
    assert recent[-1]['feedback']['nested'] == {'complete_json': ['keep', 11]}
    assert len(context['snapshot']['unfinished']) == 2
    assert 'reference_audio' not in str(recent)
    page = client.post(base + '/tool', headers=headers, json={'name': 'list_session_records', 'arguments': {'offset': 0, 'limit': 10}})
    assert page.status_code == 200, page.text
    assert page.json()['next_offset'] == 10
    assert client.post(base + '/tool', headers=headers, json={'name': 'get_attempt', 'arguments': {'attempt_id': str(uuid7())}}).status_code == 404
    calls = []
    import core.coach_gemini
    def fake_model(snapshot, context):
        calls.append(snapshot)
        yield {'kind': 'message', 'content': [{'type': 'text', 'text': '依据反馈解释。'}], 'model': 'gemini-3.8-flash'}
    monkeypatch.setattr(core.coach_gemini, 'stream_model', fake_model)
    for messages in ([], [{'role': 'toolResult', 'content': [{'type': 'text', 'text': '工具结果'}]}]):
        response = client.post(base + '/model', headers=headers, json={'context': {'messages': messages}})
        assert response.status_code == 200, response.text
    assert len(calls) == 2
    assert calls[0]['recent_feedback'] == calls[1]['recent_feedback'] == recent
    assert calls[0]['target_attempt']['attempt_id'] == ids[0]
    assert client.post(f'/api/v1/coach/executions/{run_id}/cancel').status_code == 200
    assert client.get(base + '/context', headers=headers).status_code == 403


def test_manual_schedule_change_and_new_attempt_disable_correction(client, account):
    make_note(client, account)
    q = queue(client, account)
    saved = flip(client, q, next_card(client, q)).json()
    rated = rate(client, q, saved).json()
    path = '/api/v1/attempts/' + saved['attempt']['id'] + '/history'
    assert client.get(path).json()['correction']['allowed']
    changed = client.post('/api/v1/cards/' + saved['attempt']['card_id'] + '/schedule',
        json={'action': 'suspend', 'card_schedule_revision': rated['card']['card_schedule_revision']})
    assert changed.status_code == 200, changed.text
    assert client.get(path).json()['correction']['allowed'] is False


def test_official_sdk_bridge_preserves_audio_feedback_and_function_signatures(client, account, monkeypatch):
    from core import coach_gemini
    from core.coach_prompt import TOOLS
    from core.config import get_settings
    from google.genai import types
    from pydantic import SecretStr
    from types import SimpleNamespace
    monkeypatch.setattr(get_settings(), 'gemini_api_key', SecretStr('test-only'))
    monkeypatch.setattr(get_settings(), 'gemini_base_url', 'https://relay.example.test')
    observed = []
    class Models:
        def generate_content_stream(self, **kwargs):
            observed.append(kwargs)
            yield types.GenerateContentResponse(model_version='gemini-3.8-flash', candidates=[types.Candidate(
                content=types.Content(role='model', parts=[types.Part(function_call=types.FunctionCall(name='get_attempt', args={'attempt_id': 'a1'}), thought_signature=b'signature')]))])
    monkeypatch.setattr(coach_gemini.genai, 'Client', lambda **kwargs: SimpleNamespace(models=Models(), close=lambda: None))
    snapshot = {'recent_feedback': [{'attempt_id': 'a1', 'feedback': {'nested': {'raw': [1, 'evidence']}}}]}
    first = list(coach_gemini.stream_model(snapshot, {'messages': [{'role': 'user', 'content': 'why'}]}))
    second_messages = [{'role': 'user', 'content': 'why'}, {'role': 'assistant', 'content': first[-1]['content']},
        {'role': 'toolResult', 'toolCallId': first[-1]['content'][0]['id'], 'toolName': 'get_attempt', 'content': [{'type': 'text', 'text': 'evidence'}]}]
    list(coach_gemini.stream_model(snapshot, {'messages': second_messages, 'tools': TOOLS}))
    assert len(observed) == 2
    declarations = observed[1]['config'].tools[0].function_declarations
    assert 'list_lesson_cards' in {tool.name for tool in declarations}
    for request in observed:
        assert '"raw": [1, "evidence"]' in request['config'].system_instruction
        assert request['model'] == 'gemini-3.8-flash'
    assert observed[1]['contents'][1].parts[0].thought_signature == b'signature'
    assert observed[1]['contents'][2].parts[0].function_response.name == 'get_attempt'


def test_finished_session_rejects_old_queue_and_correction_survives_queue_restart(client, account):
    from uuid6 import uuid7
    make_note(client, account)
    q = queue(client, account)
    current = next_card(client, q)
    saved = flip(client, q, current).json()
    assert rate(client, q, saved).status_code == 200
    assert client.post('/api/v1/study-sessions/' + current['study_session_id'] + '/finish').status_code == 200
    assert client.get('/api/v1/review/queues/' + q + '/next').status_code == 409
    QUEUES.clear()
    path = '/api/v1/attempts/' + saved['attempt']['id']
    history = client.get(path + '/history').json()
    response = client.put(path + '/rating-correction', headers={'Idempotency-Key': str(uuid7())}, json={
        'rating': 'again', 'expected_rating': 'good', 'rating_revision': history['attempt']['rating_revision'],
        'card_schedule_revision': history['card_schedule_revision']})
    assert response.status_code == 200, response.text
    assert response.json()['card']['reps'] == 1


def test_summary_is_complete_only_after_every_session_page_is_read(client, account, engine, monkeypatch):
    from core.coach_runtime import capability
    from core.config import get_settings
    from core.models import CoachExecution
    from datetime import UTC, datetime, timedelta
    from sqlalchemy.orm import Session
    from uuid import UUID
    from uuid6 import uuid7
    from pydantic import SecretStr
    import httpx
    import core.coach_runtime
    make_note(client, account)
    q = queue(client, account)
    saved = flip(client, q, next_card(client, q)).json()
    rate(client, q, saved)
    session_id = saved['attempt']['study_session_id']
    monkeypatch.setattr(get_settings(), 'dialogue_agent_token', SecretStr('a' * 32))
    async def handler(request):
        payload = __import__('json').loads(request.content)
        if complete_pages:
            with Session(engine) as db, db.begin():
                current = db.get(CoachExecution, UUID(payload['execution_id']))
                snapshot = dict(current.snapshot)
                snapshot['read_attempt_ids'] = [saved['attempt']['id']]
                current.snapshot = snapshot
        # A real HTTP transport boundary replaces the private Node service here.
        events = [
            {'kind': 'text_delta', 'data': {'text': '正在检查。'}},
            {'kind': 'tool_start', 'data': {'call_id': 'records', 'label': '读取记录', 'status': 'running'}},
            {'kind': 'tool_end', 'data': {'call_id': 'records', 'label': '读取记录', 'status': 'completed'}},
            {'kind': 'text_delta', 'data': {'text': '练习已完成。'}},
            {'kind': 'result', 'data': {'text': '练习已完成。', 'attempt_ids': [], 'is_summary': True}},
        ]
        return httpx.Response(200, text=''.join(__import__('json').dumps(event) + '\n' for event in events))
    complete_pages = False
    original_client = httpx.AsyncClient
    monkeypatch.setattr(core.coach_runtime.httpx, 'AsyncClient', lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs))
    first = client.post(f'/api/v1/study-sessions/{session_id}/coach/executions',
        headers={'Idempotency-Key': str(uuid7())}, json={'text': '总结本轮', 'intent': 'summary'}).json()
    run_id = first['id']
    import time
    assert client.post(f'/api/v1/coach/executions/{run_id}/run').status_code == 200
    for _ in range(100):
        view = client.get(f'/api/v1/study-sessions/{session_id}/coach').json()
        if view['executions'][0]['status'] == 'succeeded':
            break
        time.sleep(.01)
    answer = [m for m in view['messages'] if m['kind'] == 'assistant'][0]
    assert answer['details']['complete'] is False
    assert answer['text'].startswith('部分总结')
    assert [e['kind'] for e in answer['details']['content_events']] == ['text_delta', 'text_delta', 'tool_start', 'tool_end', 'text_delta']
    assert answer['details']['content_events'][-1]['data']['text'] == '练习已完成。'
    second = client.post(f'/api/v1/study-sessions/{session_id}/coach/executions',
        headers={'Idempotency-Key': str(uuid7())}, json={'text': '总结本轮', 'intent': 'summary'}).json()
    with Session(engine) as db, db.begin():
        run = db.get(CoachExecution, UUID(second['id']))
        run.status, run.generation, run.lease_until = 'running', 1, datetime.now(UTC) + timedelta(minutes=3)
        token = capability(run)
    page = client.post(f"/api/v1/internal/coach/{second['id']}/tool", headers={'X-Coach-Capability': token},
        json={'name': 'list_session_records', 'arguments': {}})
    assert page.status_code == 200, page.text
    # Resume the same active lease; run is idempotent and never starts a second execution.
    with Session(engine) as db, db.begin():
        run = db.get(CoachExecution, UUID(second['id']))
        run.status, run.lease_until = 'pending', None
    complete_pages = True
    assert client.post(f"/api/v1/coach/executions/{second['id']}/run").status_code == 200
    for _ in range(100):
        view = client.get(f'/api/v1/study-sessions/{session_id}/coach').json()
        answers = [m for m in view['messages'] if m['kind'] == 'assistant']
        if len(answers) == 2: break
        time.sleep(.01)
    assert answers[-1]['details']['complete'] is True
    assert answers[-1]['text'].startswith('本轮总结')
    events = client.get(f"/api/v1/coach/executions/{second['id']}/events?after=0")
    assert events.status_code == 200 and '本轮总结' in events.text
    last_sequence = max(int(line[4:]) for line in events.text.splitlines() if line.startswith('id: '))
    replay = client.get(f"/api/v1/coach/executions/{second['id']}/events?after={last_sequence}").text
    assert 'data: {"sequence"' not in replay


def test_concurrent_rating_corrections_apply_once_and_keep_review_statistics(client, account):
    from concurrent.futures import ThreadPoolExecutor
    from uuid6 import uuid7
    make_note(client, account)
    q = queue(client, account)
    saved = flip(client, q, next_card(client, q)).json()
    rated = rate(client, q, saved).json()
    path = '/api/v1/attempts/' + saved['attempt']['id']
    history = client.get(path + '/history').json()
    body = {'rating': 'again', 'expected_rating': 'good', 'rating_revision': history['attempt']['rating_revision'],
            'card_schedule_revision': history['card_schedule_revision']}
    def update(_):
        return client.put(path + '/rating-correction', headers={'Idempotency-Key': str(uuid7())}, json=body)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(update, range(2)))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert next(r for r in results if r.status_code == 200).json()['card']['reps'] == rated['card']['reps'] == 1
    assert client.get(path).json()['rated_at'] == rated['rated_at']


def test_new_attempt_blocks_older_rating_and_foreign_collection_cannot_read_session(client, account):
    from uuid6 import uuid7
    make_note(client, account)
    q = queue(client, account)
    first = flip(client, q, next_card(client, q)).json()
    assert rate(client, q, first, 'again').status_code == 200
    # Learning-ahead creates a real newer Attempt for the same card.
    second = flip(client, q, next_card(client, q)).json()
    path = '/api/v1/attempts/' + first['attempt']['id']
    assert client.get(path + '/history').json()['correction']['allowed'] is False
    session_id = first['attempt']['study_session_id']
    foreign = client.post('/api/v1/auth/register', json={'email': 'other-coach@example.com', 'password': 'other-coach-password'}).json()
    client.headers['X-CSRF-Token'] = foreign['csrf_token']
    assert client.get('/api/v1/study-sessions/' + session_id + '/coach').status_code == 404
    assert client.get(path + '/history').status_code == 404
    assert client.post('/api/v1/study-sessions/' + session_id + '/coach/executions',
        json={'text': '查看记录'}, headers={'Idempotency-Key': str(uuid7())}).status_code == 404


@pytest.mark.parametrize('compressed', [False, True])
def test_official_sdk_stream_ignores_relay_heartbeat_comments(monkeypatch, compressed):
    import httpx
    from core import coach_gemini
    from core.config import get_settings
    from google import genai
    from pydantic import SecretStr

    monkeypatch.setattr(get_settings(), 'gemini_api_key', SecretStr('test-only'))
    monkeypatch.setattr(get_settings(), 'gemini_base_url', 'https://relay.example.test')
    sdk_client = genai.Client
    observed = []

    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            import gzip
            body = b': ping' + bytes([13, 10, 13, 10]) + b'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"Practice the original sentence."}]}}],"modelVersion":"gemini-test"}' + bytes([10, 10])
            payload = gzip.compress(body) if compressed else body
            yield payload[:4]
            yield payload[4:]

    def respond(request):
        observed.append(request)
        return httpx.Response(200, headers={'Content-Type': 'text/event-stream', **({'Content-Encoding': 'gzip'} if compressed else {})}, stream=Stream())

    def client(**kwargs):
        options = kwargs['http_options'].model_copy(deep=True)
        options.client_args = {**(options.client_args or {}), 'transport': httpx.MockTransport(respond)}
        return sdk_client(**{**kwargs, 'http_options': options})

    monkeypatch.setattr(coach_gemini.genai, 'Client', client)
    events = list(coach_gemini.stream_model({'recent_feedback': []}, {'messages': [{'role': 'user', 'content': 'How should I practice?'}]}))
    assert len(observed) == 1
    assert observed[0].url.path.endswith(':streamGenerateContent')
    assert [event['text'] for event in events if event['kind'] == 'delta'] == ['Practice the original sentence.']
    assert events[-1]['kind'] == 'message'
    assert events[-1]['model'] == 'gemini-test'
