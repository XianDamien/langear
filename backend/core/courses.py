"""Deck hierarchy, membership and per-deck statistics for Library and My Courses.

Statistics are raw counts from core Card rows. They are intentionally not
quota-limited, so a parent Deck's numbers are the sum of its own subtree and
never change with the order a learner opens subdecks.
"""

import re

from sqlalchemy import case, select

from core.content import ContentService
from core.models import Attempt, Card, CardTemplate, Deck, Note, StudySession, utcnow
from core.scheduling import study_day

_NUMERIC_PART = re.compile(r"(\d+)")


def deck_sort_key(name):
    """Natural order so Lesson 2 precedes Lesson 10."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
        for part in _NUMERIC_PART.split(name)
    )


def _sort_decks(decks):
    return sorted(decks, key=lambda deck: (deck_sort_key(deck.name), deck.name))


def _practice_positions(db, collection):
    opened = {}
    for scope, updated_at in db.execute(
        select(StudySession.scope, StudySession.updated_at).where(
            StudySession.collection_id == collection.id, StudySession.ended_at.is_(None)
        )
    ):
        card_id = scope.get("current_card_id")
        if card_id and (card_id not in opened or updated_at > opened[card_id]):
            opened[card_id] = updated_at
    pending = dict(db.execute(
        select(Attempt.card_id, Attempt.created_at).where(
            Attempt.collection_id == collection.id, Attempt.rating.is_(None)
        )
    ).all())
    return opened, pending


def deck_statistics(db, collection, decks):
    """One pass over Cards; parents aggregate their descendants."""
    by_deck = {deck.id: [] for deck in decks}
    selected = {}
    for deck in decks:
        ids = (deck.scheduling_config or {}).get("study_card_ids")
        selected[deck.id] = None if ids is None else set(ids)
    opened, pending = _practice_positions(db, collection)
    activity = {}
    templates = {}
    imported_cards = set()
    preview = case(
        (CardTemplate.key == "vocabulary_english_to_chinese", Note.fields["word"].as_string()),
        (CardTemplate.key == "vocabulary_chinese_to_english", Note.fields["meaning"].as_string()),
        (CardTemplate.key == "sentence_translation", Note.fields["chinese"].as_string()),
    )
    rows = db.execute(
        select(Card, CardTemplate.key, Note.imported, preview)
        .join(CardTemplate, Card.card_template_id == CardTemplate.id)
        .join(Note, Card.note_id == Note.id)
        .where(Card.collection_id == collection.id)
    )
    for card, template, imported, front_text in rows:
        if card.deck_id in by_deck:
            by_deck[card.deck_id].append(card)
            templates[card.id] = template
            if imported:
                imported_cards.add(card.id)
            card_id = str(card.id)
            opened_at = opened.get(card_id)
            in_progress = opened_at is not None and (
                card.last_reviewed_at is None or opened_at > card.last_reviewed_at
            )
            times = [
                time for time in (card.last_reviewed_at, opened_at, pending.get(card.id))
                if time is not None
            ]
            if times:
                has_pending = card.id in pending
                activity[card.id] = {
                    "at": max(times), "card_id": card_id, "template": template,
                    "pending": has_pending,
                    "resume_card_id": card_id if in_progress or has_pending else None,
                    "preview": front_text[:120] if front_text else None,
                }
    children = {}
    for deck in decks:
        children.setdefault(deck.parent_id, []).append(deck.id)

    def subtree(deck_id):
        result = list(by_deck.get(deck_id, []))
        for child_id in children.get(deck_id, []):
            result.extend(subtree(child_id))
        return result

    today = study_day(utcnow(), collection.timezone)
    def is_due_for_review(card):
        return card.queue == "review" and card.due_day is not None and card.due_day <= today

    stats = {}
    for deck in decks:
        cards = subtree(deck.id)
        scoped = [
            card for card in cards
            if selected[card.deck_id] is None or str(card.id) in selected[card.deck_id]
        ]
        recent = max(
            (activity[card.id] for card in cards if card.id in activity),
            key=lambda practice: (practice["at"], practice["card_id"]),
            default=None,
        )
        stats[deck.id] = {
            "total_cards": len(cards),
            "note_count": len({card.note_id for card in cards}),
            "selected_cards": len(scoped),
            "new_cards": sum(card.queue == "new" for card in scoped),
            "remaining_new_cards": sum(card.type == "new" for card in scoped),
            "last_practice": recent,
            "learning_cards": sum(
                card.queue in ("learning", "day_learning") for card in scoped
            ),
            "review_cards": sum(is_due_for_review(card) for card in scoped),
            "completed_cards": sum(card.reps > 0 for card in scoped),
        }
        stats[deck.id]["due_cards"] = (
            stats[deck.id]["new_cards"]
            + stats[deck.id]["learning_cards"]
            + stats[deck.id]["review_cards"]
        )
        if deck.id not in children:
            # The dashboard starts or resumes the same card scope as Review.
            imported_deck = (deck.deck_guid or "").startswith("legacy:")
            template = recent["template"] if recent else "sentence_retelling" if imported_deck else None
            practice_cards = [
                card for card in scoped
                if (imported_deck or card.id not in imported_cards)
                and (template is None or templates[card.id] == template)
            ]
            stats[deck.id]["practice_progress"] = {
                "template": template,
                "selected_cards": len(practice_cards),
                "remaining_new_cards": sum(card.type == "new" for card in practice_cards),
                "review_cards": sum(is_due_for_review(card) for card in practice_cards),
            }
    return stats


def deck_content_statistics(db, collection, decks):
    """Count Library content without reading scheduling fields."""
    own_cards = {deck.id: 0 for deck in decks}
    own_notes = {deck.id: set() for deck in decks}
    children = {}
    for deck in decks:
        children.setdefault(deck.parent_id, []).append(deck.id)
    for deck_id, note_id in db.execute(
        select(Card.deck_id, Card.note_id).where(Card.collection_id == collection.id)
    ):
        if deck_id in own_cards:
            own_cards[deck_id] += 1
            own_notes[deck_id].add(note_id)

    totals = {}

    def subtree(deck_id):
        if deck_id not in totals:
            count = own_cards[deck_id]
            notes = set(own_notes[deck_id])
            for child_id in children.get(deck_id, []):
                child_count, child_notes = subtree(child_id)
                count += child_count
                notes.update(child_notes)
            totals[deck_id] = count, notes
        return totals[deck_id]

    return {
        deck.id: {"total_cards": subtree(deck.id)[0], "note_count": len(subtree(deck.id)[1])}
        for deck in decks
    }


def _study_day(db, collection):
    return study_day(utcnow(), collection.timezone)


def deck_node(service, deck, stats, children):
    return {
        **service.deck_data(deck),
        "stats": stats[deck.id],
        "children": children,
    }


def deck_ancestry(deck, by_id):
    """Root-first UUID chain for one Deck; a cycle stops instead of looping."""
    chain, seen = [], set()
    current = deck
    while current is not None and current.id not in seen:
        seen.add(current.id)
        chain.append(current.id)
        current = by_id.get(current.parent_id)
    return list(reversed(chain))


def deck_rows(service, decks, stats, all_decks=None):
    """Flat Deck list carrying what Library and My Courses both need."""
    by_id = {deck.id: deck for deck in (all_decks if all_decks is not None else decks)}
    return [
        {
            **service.deck_data(deck),
            "depth": len(deck_ancestry(deck, by_id)) - 1,
            "path": [str(value) for value in deck_ancestry(deck, by_id)],
            "stats": stats[deck.id],
        }
        for deck in decks
    ]


def _deck_tree(db, collection, statistics):
    """Nested Standard Deck tree plus a flat list; membership is per Deck."""
    service = ContentService(db, collection)
    decks = _sort_decks(
        db.scalars(
            select(Deck)
            .where(Deck.collection_id == collection.id, Deck.kind == "standard")
            .order_by(Deck.name)
        )
    )
    stats = statistics(db, collection, decks)
    children = {}
    for deck in decks:
        children.setdefault(deck.parent_id, []).append(deck.id)
    by_id = {deck.id: deck for deck in decks}

    def build(deck_id):
        deck = by_id[deck_id]
        return deck_node(
            service,
            deck,
            stats,
            [build(child_id) for child_id in children.get(deck_id, [])],
        )

    roots = [build(child_id) for child_id in children.get(None, [])]
    return {"decks": deck_rows(service, decks, stats), "tree": roots}


def deck_tree(db, collection):
    return _deck_tree(db, collection, deck_statistics)


def archived_deck_ids(db, collection):
    """IDs of archived roots and their whole subtrees.

    Archive state lives in ``Deck.source_metadata['archived']`` on the root, so
    retiring a course is reversible and needs no destructive delete.
    """
    decks = list(
        db.scalars(
            select(Deck).where(
                Deck.collection_id == collection.id, Deck.kind == "standard"
            )
        )
    )
    children = {}
    for deck in decks:
        children.setdefault(deck.parent_id, []).append(deck)
    archived = set()
    stack = [
        deck
        for deck in children.get(None, [])
        if (deck.source_metadata or {}).get("archived")
    ]
    while stack:
        deck = stack.pop()
        archived.add(deck.id)
        stack.extend(children.get(deck.id, []))
    return archived


def library_deck_tree(db, collection, user_collection=None):
    """Read-only content view for the shared library, without scheduling counts."""
    result = _deck_tree(db, collection, deck_content_statistics)
    hidden = archived_deck_ids(db, collection)
    result["tree"] = [node for node in result["tree"] if node["id"] not in hidden]
    result["decks"] = [row for row in result["decks"] if row["id"] not in hidden]
    joined_guids = set()
    if user_collection is not None:
        joined_guids = set(
            db.scalars(
                select(Deck.deck_guid).where(
                    Deck.collection_id == user_collection.id,
                    Deck.kind == "standard",
                )
            )
        )

    def content_only(node):
        node["in_my_courses"] = node["deck_guid"] in joined_guids
        node["children"] = [content_only(child) for child in node["children"]]
        return node

    result["tree"] = [content_only(node) for node in result["tree"]]
    for row in result["decks"]:
        row["in_my_courses"] = row["deck_guid"] in joined_guids
    return result


def my_courses(db, collection):
    decks = _sort_decks(
        db.scalars(
            select(Deck)
            .where(
                Deck.collection_id == collection.id,
                Deck.kind == "standard",
                Deck.in_my_courses.is_(True),
            )
            .order_by(Deck.name)
        )
    )
    stats = deck_statistics(db, collection, decks)
    return {
        "decks": [
            {
                "id": deck.id,
                "name": deck.name,
                "parent_id": deck.parent_id,
                "deck_guid": deck.deck_guid,
                "stats": stats[deck.id],
            }
            for deck in decks
        ]
    }
