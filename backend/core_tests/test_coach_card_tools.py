from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session
from uuid6 import uuid7

from core import coach_runtime
from core.coach_runtime import accept_answer, capability
from core.config import get_settings
from core.models import CoachExecution
from core_tests.test_review import make_note, next_card, queue


def start(client, account, engine, monkeypatch, card_id=None, intent='question'):
    session_id = next_card(client, queue(client, account))['study_session_id']
    body = {'text': '请帮我整理这张卡', 'intent': intent}
    if card_id:
        body['target_card_id'] = card_id
    response = client.post(f'/api/v1/study-sessions/{session_id}/coach/executions',
                           json=body, headers={'Idempotency-Key': str(uuid7())})
    assert response.status_code == 200, response.text
    run_id = UUID(response.json()['id'])
    monkeypatch.setattr(get_settings(), 'dialogue_agent_token', SecretStr('coach-test-token'))
    monkeypatch.setattr(coach_runtime, 'schedule_run', lambda _args: None)
    launched = client.post(f'/api/v1/coach/executions/{run_id}/run')
    assert launched.status_code == 200, launched.text
    assert launched.json()['status'] == 'running'
    with Session(engine) as db:
        token = capability(db.get(CoachExecution, run_id))
    return session_id, run_id, token


def tool(client, run_id, token, name, args):
    return client.post(f'/api/v1/internal/coach/{run_id}/tool',
                       json={'name': name, 'arguments': args}, headers={'X-Coach-Capability': token})


def finish(client, engine, session_id, run_id):
    with Session(engine) as db, db.begin():
        accept_answer(db, db.get(CoachExecution, run_id), {'text': '草稿已生成。'})
    messages = client.get(f'/api/v1/study-sessions/{session_id}/coach').json()['messages']
    return next(message for message in messages if message['kind'] == 'assistant'
                and message['details']['execution_id'] == str(run_id))


@pytest.mark.parametrize(('template', 'fields'), [
    ('vocabulary_english_to_chinese', {'word': 'home', 'meaning': '家'}),
    ('sentence_translation', {'english': 'I went home.', 'chinese': '我回家了。'}),
])
def test_confirmed_creation_is_idempotent(client, account, engine, monkeypatch, template, fields):
    session, run, token = start(client, account, engine, monkeypatch)
    original = client.get('/api/v1/cards').json()['cards']
    assert tool(client, run, token, 'create_card_draft', {
        'template_key': template, 'fields': {**fields, 'reference_audio': 'made-up'}}).status_code == 422
    assert tool(client, run, token, 'create_card_draft', {
        'template_key': template, 'fields': fields}).status_code == 200
    assert client.get('/api/v1/cards').json()['cards'] == original
    message = finish(client, engine, session, run)
    path = f"/api/v1/coach/messages/{message['id']}/card-draft/save"
    assert client.post(path, json={'fields': {**fields, 'note': 'extra'}}).status_code == 422
    deck_id = client.post('/api/v1/decks', json={'name': '教练建议'}).json()['id']
    response = client.post(path, json={'fields': fields, 'deck_id': deck_id})
    assert response.status_code == 200, response.text
    assert client.post(path, json={'fields': fields}).json() == response.json()
    cards = client.get('/api/v1/cards').json()['cards']
    assert len(cards) == len(original) + 1
    created = next(card for card in cards if card['id'] in response.json()['card_ids'])
    assert created['deck_id'] == deck_id
    assert created['card_template_key'] == template


@pytest.mark.parametrize('concurrent_edit', [False, True])
def test_edit_requires_read_and_preserves_other_fields(client, account, engine, monkeypatch, concurrent_edit):
    item = make_note(client, account, {'word': 'apple', 'meaning': '苹果', 'note': 'keep'})
    session, run, token = start(client, account, engine, monkeypatch, item['cards'][0]['id'])
    fields = {'meaning': '一种水果'}
    assert tool(client, run, token, 'edit_card_draft', {'fields': fields}).status_code == 422
    assert tool(client, run, token, 'get_card_for_edit', {}).json()['fields']['meaning'] == '苹果'
    assert tool(client, run, token, 'edit_card_draft', {'fields': fields}).status_code == 200
    message = finish(client, engine, session, run)
    assert message['details']['card_draft']['before'] == {'meaning': '苹果'}
    note_path = f"/api/v1/notes/{item['id']}"
    assert client.get(note_path).json()['fields']['meaning'] == '苹果'
    if concurrent_edit:
        response = client.put(note_path, json={'revision': item['revision'], 'fields': {
            **item['fields'], 'meaning': '更新过的释义'}})
        assert response.status_code == 200, response.text
    path = f"/api/v1/coach/messages/{message['id']}/card-draft/save"
    response = client.post(path, json={'fields': fields})
    if concurrent_edit:
        assert response.status_code == 409, response.text
        assert client.get(note_path).json()['fields']['meaning'] == '更新过的释义'
    else:
        assert response.status_code == 200, response.text
        assert client.post(path, json={'fields': fields}).json() == response.json()
        note = client.get(note_path).json()
        assert note['revision'] == item['revision'] + 1
        assert note['fields'] == {**item['fields'], **fields}
        assert note['cards'][0]['id'] == item['cards'][0]['id']


def test_summary_cannot_propose_card_changes(client, account, engine, monkeypatch):
    _, run, token = start(client, account, engine, monkeypatch, intent='summary')
    assert tool(client, run, token, 'create_card_draft', {
        'template_key': 'vocabulary_english_to_chinese', 'fields': {'word': 'home', 'meaning': '家'}}).status_code == 422
