"""Coach tools propose text changes. The authenticated save applies one confirmed draft."""
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, select

from core.coach_schemas import CoachCardCreate, CoachCardFields
from core.content import ContentService, present
from core.errors import DomainError, missing
from core.models import Attempt, Card, CardTemplate, CoachMessage, Note
from core.schemas import NoteCreate, NoteUpdate

SUPPORTED_TEMPLATES = {
    'vocabulary_english_to_chinese', 'vocabulary_chinese_to_english', 'sentence_translation',
}


def invalid(message):
    return DomainError(422, 'COACH_CARD_DRAFT_INVALID', message)


def text_fields(content, note_type_id, values):
    allowed = {field.key for field in content.fields_for(note_type_id) if field.kind == 'text'}
    if values.keys() - allowed:
        raise invalid('只能修改该卡片支持的文本字段。')
    return {key: value.strip() for key, value in values.items()}


def editable_card(run, service, content):
    card_id = run.snapshot.get('target_card_id')
    if not card_id and run.target_attempt_id:
        card_id = service.repo.get(Attempt, run.target_attempt_id).card_id
    if not card_id:
        raise invalid('请先打开要编辑的卡片，再向教练提出修改。')
    card = service.repo.get(Card, UUID(str(card_id)))
    template = service.db.get(CardTemplate, card.card_template_id)
    if template.key not in SUPPORTED_TEMPLATES:
        raise invalid('当前支持编辑单词卡和句子翻译卡。')
    note = service.repo.get(Note, card.note_id)
    fields = {field.key: (note.fields.get(field.key) or '')[:4000]
              for field in content.fields_for(note.note_type_id) if field.kind == 'text'}
    return note, template, fields


def card_tool(run, service, name, args):
    content = ContentService(service.db, service.collection)
    try:
        if name == 'create_card_draft':
            body = CoachCardCreate.model_validate(args)
            note_type = content.note_type('sentence' if body.template_key == 'sentence_translation' else 'vocabulary')
            template = next(t for t in content.templates_for(note_type.id) if t.key == body.template_key)
            fields = text_fields(content, note_type.id, body.fields)
            content.validate_fields(note_type.id, fields)
            if any(not present(fields.get(key)) for key in template.required_fields):
                raise invalid('草稿缺少该卡片类型的必填字段。')
            draft = {'kind': 'create', 'template_key': template.key, 'note_type_key': note_type.key,
                     'fields': fields, 'deck_id': str(service.session(run.session_id).deck_id)}
        else:
            note, template, before = editable_card(run, service, content)
            if name == 'get_card_for_edit':
                if args:
                    raise invalid('读取当前卡片无需参数。')
                run.snapshot = {**run.snapshot, 'editable_note_revision': note.revision}
                return {'template_key': template.key, 'fields': before}
            if run.snapshot.get('editable_note_revision') != note.revision:
                raise invalid('卡片内容已变化，请重新读取卡片后再生成草稿。')
            fields = text_fields(content, note.note_type_id, CoachCardFields.model_validate(args).fields)
            fields = {key: value for key, value in fields.items() if value != (note.fields.get(key) or '')}
            if not fields:
                raise invalid('草稿没有改动。')
            combined = {**note.fields, **fields}
            content.validate_fields(note.note_type_id, combined)
            if any(not present(combined.get(key)) for key in template.required_fields):
                raise invalid('请保留该卡片的必填字段。')
            cards = service.db.scalar(select(func.count(Card.id)).where(
                Card.collection_id == service.collection.id, Card.note_id == note.id))
            draft = {'kind': 'edit', 'template_key': template.key, 'note_id': str(note.id),
                     'revision': note.revision, 'fields': fields, 'before': {key: before[key] for key in fields},
                     'card_count': cards, 'original_prompt': (before.get('word') or before.get('english') or '')[:180]}
    except ValidationError:
        raise invalid('卡片草稿参数不符合要求。') from None
    run.snapshot = {**run.snapshot, 'card_draft': draft}
    return {'kind': draft['kind'], 'fields': draft['fields']}


def save_card_draft(db, collection, message_id, body):
    content = ContentService(db, collection)
    # Serialize with existing content writes and with other confirmations of this draft.
    content.repo.lock()
    message = content.repo.get(CoachMessage, message_id)
    draft = message.details.get('card_draft')
    if message.kind != 'assistant' or not draft:
        missing()
    if result := draft.get('saved'):
        return result
    if body.fields.keys() != draft['fields'].keys():
        raise invalid('保存时只能编辑草稿中展示的字段。')
    fields = {key: value.strip() for key, value in body.fields.items()}
    if draft['kind'] == 'create':
        deck_id = body.deck_id or UUID(draft['deck_id'])
        result = content.create_note(NoteCreate(deck_id=deck_id, note_type_key=draft['note_type_key'],
            card_template_key=draft['template_key'], fields=fields))
    else:
        note = content.repo.get(Note, UUID(draft['note_id']))
        if note.revision != draft['revision']:
            raise DomainError(409, 'NOTE_REVISION_CONFLICT', '卡片已更新，请重新生成编辑草稿。')
        template = next(t for t in content.templates_for(note.note_type_id) if t.key == draft['template_key'])
        combined = {**note.fields, **fields}
        if any(not present(combined.get(key)) for key in template.required_fields):
            raise invalid('请保留该卡片的必填字段。')
        result = content.edit_note(note.id, NoteUpdate(revision=draft['revision'], fields=combined))
    receipt = {'note_id': str(result['id']), 'card_ids': [str(card['id']) for card in result['cards']]}
    message.details = {**message.details, 'card_draft': {**draft, 'fields': fields, 'saved': receipt}}
    return receipt
