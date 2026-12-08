from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session
from uuid6 import uuid7

from core import coach_runtime
from core.coach_runtime import accept_answer, capability
from core.config import get_settings
from core.models import CoachExecution, Deck, MediaAsset
from core_tests.test_review import make_note, next_card, queue


def start(client, account, engine, monkeypatch, card_id=None, intent='question', session_id=None):
    if session_id is None:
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
    path = f"/api/v1/coach/messages/{message['id']}/confirm"
    response = client.post(path)
    if concurrent_edit:
        assert response.status_code == 409, response.text
        assert client.get(note_path).json()['fields']['meaning'] == '更新过的释义'
    else:
        assert response.status_code == 200, response.text
        assert client.post(path).json() == response.json()
        note = client.get(note_path).json()
        assert note['revision'] == item['revision'] + 1
        assert note['fields'] == {**item['fields'], **fields}
        assert note['cards'][0]['id'] == item['cards'][0]['id']


def test_summary_cannot_propose_card_changes(client, account, engine, monkeypatch):
    _, run, token = start(client, account, engine, monkeypatch, intent='summary')
    assert tool(client, run, token, 'create_card_draft', {
        'template_key': 'vocabulary_english_to_chinese', 'fields': {'word': 'home', 'meaning': '家'}}).status_code == 422



def confirm(client, message):
    return client.post(f"/api/v1/coach/messages/{message['id']}/confirm")


@pytest.mark.parametrize('destination', ['existing', 'new'])
def test_confirm_batch_creates_cards_in_one_deck(client, account, engine, monkeypatch, destination):
    parent = client.post('/api/v1/decks', json={'name': '无耻之徒'}).json()
    session, run, token = start(client, account, engine, monkeypatch)
    cards = [
        {'template_key': 'vocabulary_english_to_chinese', 'fields': {'word': 'home', 'meaning': '家'}},
        {'template_key': 'sentence_translation', 'fields': {'english': 'I went home.', 'chinese': '我回家了。'}},
    ]
    target = {'deck_path': ['无耻之徒']} if destination == 'existing' else {
        'new_deck': {'name': '单词', 'parent_path': ['无耻之徒']}}
    before = client.get('/api/v1/decks').json()['decks']
    proposal = tool(client, run, token, 'create_cards_draft',
                    {'cards': cards, 'destination': destination, **target})
    assert proposal.status_code == 200, proposal.text
    assert client.get('/api/v1/decks').json()['decks'] == before
    assert client.get('/api/v1/cards').json()['cards'] == []
    message = finish(client, engine, session, run)
    assert len(message['details']['card_batch_draft']['cards']) == 2
    response = confirm(client, message)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert confirm(client, message).json() == receipt
    saved_cards = client.get('/api/v1/cards').json()['cards']
    assert len(saved_cards) == 2
    assert {card['id'] for card in saved_cards} == set(receipt['card_ids'])
    assert {card['deck_id'] for card in saved_cards} == {receipt['deck_id']}
    decks = client.get('/api/v1/decks').json()['decks']
    if destination == 'new':
        deck = next(deck for deck in decks if deck['id'] == receipt['deck_id'])
        assert deck['parent_id'] == parent['id']
        assert deck['in_my_courses']
        assert len(decks) == len(before) + 1
    else:
        assert receipt['deck_id'] == parent['id']
        assert len(decks) == len(before)


def test_requires_an_unambiguous_parent_and_confirms_top_level_deck(client, account, engine, monkeypatch):
    for root_name in ['课程一', '课程二']:
        root = client.post('/api/v1/decks', json={'name': root_name}).json()
        assert client.post('/api/v1/decks', json={'name': '单词', 'parent_id': root['id']}).status_code == 201
    session, run, token = start(client, account, engine, monkeypatch)
    assert tool(client, run, token, 'create_deck_draft', {
        'name': '新词', 'parent_path': ['单词'],
    }).json()['error']['code'] == 'COACH_DECK_PATH_UNRESOLVED'
    assert tool(client, run, token, 'create_deck_draft', {
        'name': '新词', 'parent_path': ['课程一', '单词'],
    }).json()['parent_path'] == ['课程一', '单词']
    assert tool(client, run, token, 'create_deck_draft', {'name': '本周新词'}).status_code == 200
    message = finish(client, engine, session, run)
    assert message['details']['deck_draft']['parent_path'] == []
    response = confirm(client, message)
    assert response.status_code == 200, response.text
    assert confirm(client, message).json() == response.json()
    decks = client.get('/api/v1/decks').json()['decks']
    created = [deck for deck in decks if deck['name'] == '本周新词']
    assert len(created) == 1
    assert created[0]['parent_id'] is None
    assert created[0]['in_my_courses']



def test_chat_confirmation_saves_the_batch_without_a_model_call(client, account, engine, monkeypatch):
    session, run, token = start(client, account, engine, monkeypatch)
    response = tool(client, run, token, 'create_cards_draft', {
        'destination': 'new', 'new_deck': {'name': '复习单词'}, 'cards': [
            {'template_key': 'vocabulary_english_to_chinese', 'fields': {'word': 'home', 'meaning': '家'}},
            {'template_key': 'vocabulary_english_to_chinese', 'fields': {'word': 'work', 'meaning': '工作'}},
        ],
    })
    assert response.status_code == 200, response.text
    message = finish(client, engine, session, run)
    assert not client.get('/api/v1/cards').json()['cards']

    def send_confirmation():
        started = client.post(f'/api/v1/study-sessions/{session}/coach/executions',
            json={'text': '确认'}, headers={'Idempotency-Key': str(uuid7())})
        assert started.status_code == 200, started.text
        path = f"/api/v1/coach/executions/{started.json()['id']}/run"
        launched = client.post(path)
        assert launched.status_code == 200, launched.text
        assert launched.json()['status'] == 'succeeded'
        assert client.post(path).json() == launched.json()
        view = client.get(f'/api/v1/study-sessions/{session}/coach').json()
        return [item for item in view['messages'] if item['kind'] == 'assistant']

    draft, saved = send_confirmation()
    assert draft['id'] == message['id']
    assert saved['text'] == '已保存 2 张卡片。'
    assert saved['details']['model_requests'] == []
    receipt = draft['details']['draft_confirmation']
    assert len(receipt['card_ids']) == 2
    assert {card['deck_id'] for card in client.get('/api/v1/cards').json()['cards']} == {receipt['deck_id']}
    assert send_confirmation()[-1]['text'] == '当前没有可确认的草稿。'
    assert len(client.get('/api/v1/cards').json()['cards']) == 2


def test_coach_reads_every_lesson_note_once_before_practice(client, account, engine, monkeypatch):
    lesson_id = account['deck_id']
    child = client.post('/api/v1/decks', json={'name': '第二段', 'parent_id': lesson_id})
    other = client.post('/api/v1/decks', json={'name': '其他课'})
    assert child.status_code == other.status_code == 201
    make_note(client, account, {'word': 'elsewhere', 'meaning': '别处'}, deck_id=other.json()['id'])
    with Session(engine) as db, db.begin():
        collection_id = db.get(Deck, UUID(lesson_id)).collection_id
        media = MediaAsset(collection_id=collection_id, object_key='test/lesson/reference.mp3', kind='audio')
        db.add(media)
        db.flush()
        audio_id = str(media.id)

    sentence = {'english': 'I missed the train.', 'chinese': '我没赶上火车。', 'note': 'missed 是过去式'}
    response = client.post('/api/v1/notes', json={'note_type_key': 'sentence', 'deck_id': lesson_id,
        'fields': {**sentence, 'reference_audio': audio_id}})
    assert response.status_code == 201, response.text
    note = response.json()
    assert {'sentence_translation', 'sentence_retelling'} <= {c['card_template_key'] for c in note['cards']}
    vocab = make_note(client, account, {'word': 'platform', 'meaning': '站台'}, deck_id=child.json()['id'])

    # Bind the session to the lesson while restricting the practice queue to one template.
    queue_response = client.post('/api/v1/review/queues', json={'scope': {'deck_id': lesson_id,
        'include_descendants': False, 'card_template_keys': ['sentence_translation']}})
    assert queue_response.status_code == 200, queue_response.text
    session_id = next_card(client, queue_response.json()['queue_id'])['study_session_id']
    _, run, token = start(client, account, engine, monkeypatch, session_id=session_id)
    base = f'/api/v1/internal/coach/{run}'
    context = client.get(base + '/context', headers={'X-Coach-Capability': token}).json()
    assert context['snapshot']['coverage']['total'] == 0
    assert 'list_lesson_cards' in {tool['name'] for tool in context['tools']}

    assert tool(client, run, 'invalid', 'list_lesson_cards', {}).status_code == 403
    assert tool(client, run, token, 'list_lesson_cards', {'deck_id': other.json()['id']}).status_code == 422
    first = tool(client, run, token, 'list_lesson_cards', {'limit': 1})
    assert first.status_code == 200, first.text
    assert first.json()['total'] == 2
    assert first.json()['cards'] == [{'note_id': note['id'], 'fields': sentence}]
    assert first.json()['next_offset'] == 1
    second = tool(client, run, token, 'list_lesson_cards', {'offset': first.json()['next_offset'], 'limit': 1})
    assert second.status_code == 200, second.text
    assert second.json()['cards'] == [{'note_id': vocab['id'], 'fields': vocab['fields']}]
    assert second.json()['next_offset'] is None
    with Session(engine) as db:
        assert 'read_attempt_ids' not in db.get(CoachExecution, run).snapshot
