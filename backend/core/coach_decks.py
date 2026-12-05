from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints, ValidationError
from sqlalchemy import select

from core.content import ContentService
from core.courses import deck_ancestry
from core.errors import DomainError, missing
from core.models import CoachMessage, Deck
from core.schemas import Body, DeckCreate

DECK_DRAFT_TOOL = 'create_deck_draft'
DeckName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class DeckDraft(Body):
    name: DeckName
    parent_path: list[DeckName] = Field(default_factory=list, max_length=20)


def resolve_deck(content, path):
    decks = {deck.id: deck for deck in content.db.scalars(select(Deck).where(
        Deck.collection_id == content.collection.id, Deck.kind == 'standard'))}
    matches = []
    for deck in decks.values():
        if deck.name != path[-1]:
            continue
        full_path = [decks[key].name for key in deck_ancestry(deck, decks)]
        if full_path[-len(path):] == path:
            matches.append((deck.id, full_path))
    if len(matches) != 1:
        raise DomainError(422, 'COACH_DECK_PATH_UNRESOLVED',
                          '无法唯一确定牌组，请核对名称或提供完整的牌组路径。')
    return matches[0]


def deck_draft(content, body):
    parent_id, parent_path = resolve_deck(content, body.parent_path) if body.parent_path else (None, [])
    return {'name': body.name, 'parent_id': str(parent_id) if parent_id else None, 'parent_path': parent_path}


def propose_deck_draft(run, service, arguments):
    try:
        body = DeckDraft.model_validate(arguments)
    except ValidationError:
        raise DomainError(422, 'COACH_DECK_DRAFT_INVALID', '请提供有效的牌组名称和父牌组路径。') from None
    draft = deck_draft(ContentService(service.db, service.collection), body)
    run.snapshot = {**run.snapshot, 'deck_draft': draft}
    return {'name': draft['name'], 'parent_path': draft['parent_path']}


def create_draft_deck(content, draft):
    parent_id = UUID(draft['parent_id']) if draft['parent_id'] else None
    return content.create_deck(DeckCreate(name=draft['name'], parent_id=parent_id), in_my_courses=True)


def save_deck_draft(db, collection, message_id):
    content = ContentService(db, collection)
    content.repo.lock()
    message = content.repo.get(CoachMessage, message_id)
    draft = message.details.get('deck_draft')
    if message.kind != 'assistant' or not draft:
        missing()
    if receipt := draft.get('saved'):
        return receipt

    deck = create_draft_deck(content, draft)
    receipt = {'deck_id': str(deck['id'])}
    message.details = {**message.details, 'deck_draft': {**draft, 'saved': receipt}}
    return receipt
