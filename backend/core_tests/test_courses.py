"""Deck hierarchy, statistics and My Courses membership."""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.models import Card, Collection, Deck, Note, utcnow
from core.review import QUEUES
from core.scheduling import schedule, study_day
from core_tests.test_content_api import asset, note
from core_tests.test_review import flip, make_note, next_card, queue, rate


def test_deck_list_includes_hierarchy_membership_and_statistics(client, account):
    root = account["deck_id"]
    child = client.post("/api/v1/decks", json={"name": "Lesson", "parent_id": root}).json()["id"]
    make_note(client, account)
    make_note(client, account, {"word": "pear", "meaning": "梨"}, deck_id=child)
    client.put(f"/api/v1/decks/{child}/membership", json={"joined": True})
    rows = client.get("/api/v1/decks").json()["decks"]
    by_id = {row["id"]: row for row in rows}
    assert by_id[child]["parent_id"] == root
    assert by_id[child]["depth"] == 1
    assert by_id[root]["depth"] == 0
    assert by_id[root]["stats"]["total_cards"] == 2
    assert by_id[root]["stats"]["note_count"] == 2
    assert by_id[child]["stats"]["total_cards"] == 1
    assert by_id[child]["stats"]["note_count"] == 1
    assert by_id[child]["in_my_courses"] is True
    assert by_id[root]["in_my_courses"] is False
    assert by_id[root]["path"] == [root]
    assert by_id[child]["path"] == [root, child]


def test_paginated_deck_keeps_ancestors_outside_the_page(client, account):
    root = account["deck_id"]
    child = client.post(
        "/api/v1/decks", json={"name": "Lesson", "parent_id": root}
    ).json()["id"]
    all_ids = [row["id"] for row in client.get("/api/v1/decks").json()["decks"]]
    response = client.get(
        "/api/v1/decks", params={"limit": 1, "offset": all_ids.index(child)}
    )
    assert response.status_code == 200
    assert response.json()["decks"][0]["path"] == [root, child]
    assert response.json()["decks"][0]["depth"] == 1


def test_deck_tree_reports_subtree_statistics_and_membership(client, account):
    root = account["deck_id"]
    child = client.post("/api/v1/decks", json={"name": "Lesson", "parent_id": root}).json()["id"]
    root_card = make_note(client, account)["cards"][0]["id"]
    child_card = make_note(client, account, deck_id=child)["cards"][0]["id"]
    tree = client.get("/api/v1/decks/tree")
    assert tree.status_code == 200, tree.text
    nodes = tree.json()["tree"]
    assert len(nodes) == 1
    node = nodes[0]
    assert node["id"] == root
    assert node["stats"]["total_cards"] == 2
    assert node["stats"]["note_count"] == 2
    assert node["stats"]["new_cards"] == 2
    assert node["stats"]["completed_cards"] == 0
    assert [item["id"] for item in node["children"]] == [child]
    assert node["children"][0]["stats"]["total_cards"] == 1
    assert node["children"][0]["stats"]["note_count"] == 1
    assert node["children"][0]["parent_id"] == root
    flat = {row["id"]: row for row in tree.json()["decks"]}
    assert flat[root]["stats"]["total_cards"] == 2
    assert flat[child]["stats"]["total_cards"] == 1
    assert all(row["in_my_courses"] is False for row in flat.values())
    _ = (root_card, child_card)


def test_deck_tree_orders_lesson_names_naturally(client, account):
    root = account["deck_id"]
    for name in ["Lesson 10", "Lesson 2", "Lesson 11", "Lesson 1", "Lesson 9"]:
        response = client.post("/api/v1/decks", json={"name": name, "parent_id": root})
        assert response.status_code == 201, response.text
    tree = client.get("/api/v1/decks/tree").json()["tree"]
    node = next(item for item in tree if item["id"] == root)
    assert [child["name"] for child in node["children"]] == [
        "Lesson 1",
        "Lesson 2",
        "Lesson 9",
        "Lesson 10",
        "Lesson 11",
    ]


def test_deck_statistics_count_due_and_completed_cards(client, account):
    make_note(client, account)
    make_note(client, account, {"word": "pear", "meaning": "梨"})
    q = queue(client, account)
    flipped = flip(client, q, next_card(client, q)).json()
    assert rate(client, q, flipped, "good").status_code == 200
    stats = client.get("/api/v1/decks/" + account["deck_id"]).json()
    _ = stats
    tree = client.get("/api/v1/decks/tree").json()["tree"][0]["stats"]
    assert tree["total_cards"] == 2
    assert tree["completed_cards"] == 1
    assert tree["last_practice"]["card_id"] == flipped["attempt"]["card_id"]
    assert tree["last_practice"]["resume_card_id"] is None
    assert tree["due_cards"] == tree["new_cards"] + tree["learning_cards"] + tree["review_cards"]


def test_practice_position_recovers_after_queue_expiry(client, account):
    deck_id = account["deck_id"]
    first = make_note(client, account)["cards"][0]["id"]
    second = make_note(client, account, {"word": "pear", "meaning": "梨"})["cards"][0]["id"]
    template = "vocabulary_english_to_chinese"
    scope = {"deck_id": deck_id, "card_template_keys": [template]}

    opened = client.post("/api/v1/review/queues", json={"scope": scope, "resume_card_id": second})
    assert opened.status_code == 200, opened.text
    q = opened.json()["queue_id"]
    current = next_card(client, q)
    assert current["card"]["id"] == second

    def last_practice():
        return client.get("/api/v1/decks/tree").json()["decks"][0]["stats"]["last_practice"]

    position = last_practice()
    assert position.pop("at")
    assert position == {
        "card_id": second, "resume_card_id": second,
        "template": template, "pending": False, "preview": "pear",
    }
    QUEUES.clear()
    resumed = client.post("/api/v1/review/queues", json={"scope": scope, "resume_card_id": last_practice()["resume_card_id"]})
    assert resumed.status_code == 200, resumed.text
    q = resumed.json()["queue_id"]
    assert next_card(client, q)["card"]["id"] == second
    flipped = flip(client, q, next_card(client, q))
    assert flipped.status_code == 200, flipped.text
    assert last_practice()["pending"] is True

    # The saved answer wins even if a stale entry asks for another card.
    resumed = client.post("/api/v1/review/queues", json={"scope": scope, "resume_card_id": first})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["current"]["attempt"]["id"] == flipped.json()["attempt"]["id"]
    assert rate(client, resumed.json()["queue_id"], flipped.json(), "easy").status_code == 200
    assert last_practice()["resume_card_id"] is None
    assert last_practice()["pending"] is False

    stale = client.post("/api/v1/review/queues", json={"scope": scope, "resume_card_id": second})
    assert stale.status_code == 200, stale.text
    assert next_card(client, stale.json()["queue_id"])["card"]["id"] == first


def test_progress_counts_only_selected_cards_and_includes_suspended_new_cards(client, account):
    root = account["deck_id"]
    child = client.post("/api/v1/decks", json={"name": "Lesson", "parent_id": root}).json()["id"]
    fresh = make_note(client, account, deck_id=child)["cards"][0]["id"]
    learned = make_note(client, account, {"word": "pear", "meaning": "梨"}, deck_id=child)["cards"][0]["id"]
    make_note(client, account, {"word": "peach", "meaning": "桃"}, deck_id=child)
    assert client.put(f"/api/v1/decks/{child}/study-selection", json={"card_ids": [fresh, learned]}).status_code == 200
    assert client.post(f"/api/v1/cards/{fresh}/schedule", json={"action": "suspend", "card_schedule_revision": 0}).status_code == 200
    q = queue(client, account, child)
    current = next_card(client, q)
    assert current["card"]["id"] == learned
    assert rate(client, q, flip(client, q, current).json(), "easy").status_code == 200
    rows = client.get("/api/v1/decks/tree").json()["decks"]
    for row in rows:
        assert row["stats"]["total_cards"] == 3
        assert row["stats"]["selected_cards"] == 2
        assert row["stats"]["new_cards"] == 0
        assert row["stats"]["remaining_new_cards"] == 1


def test_practice_progress_matches_the_recent_template(client, account, engine):
    audio = asset(engine, account["collection"]["id"])
    notes = [
        note(client, account, {
            "english": f"Sentence {i}.", "chinese": f"句子 {i}。", "reference_audio": audio,
        })
        for i in range(10)
    ]
    template = "sentence_retelling"
    with Session(engine) as db, db.begin():
        collection = db.get(Collection, UUID(account["collection"]["id"]))
        now = utcnow()
        for sentence in notes[:8]:
            for item in sentence["cards"]:
                card = db.get(Card, UUID(item["id"]))
                for field, value in schedule(
                    card, "easy", now - timedelta(days=30), collection, collection.scheduling_config
                ).items():
                    setattr(card, field, value)
                card.due_day = study_day(now, collection.timezone)
    opened = client.post("/api/v1/review/queues", json={
        "scope": {"deck_id": account["deck_id"], "card_template_keys": [template]},
    })
    assert opened.status_code == 200, opened.text
    current = next_card(client, opened.json()["queue_id"])
    assert current["card"]["card_template_key"] == template
    stats = client.get("/api/v1/decks/tree").json()["tree"][0]["stats"]
    assert stats["last_practice"]["template"] == template
    assert stats["selected_cards"] == 30
    assert stats["remaining_new_cards"] == 6
    assert stats["practice_progress"] == {
        "template": template,
        "selected_cards": 10,
        "remaining_new_cards": 2,
        "review_cards": 8,
    }


def test_my_courses_lists_only_joined_decks_with_statistics(client, account):
    joined = account["deck_id"]
    other = client.post("/api/v1/decks", json={"name": "NotJoined"}).json()["id"]
    make_note(client, account)
    make_note(client, account, deck_id=other)
    assert client.get("/api/v1/my-courses").json()["decks"] == []
    assert client.put(f"/api/v1/decks/{joined}/membership", json={"joined": True}).status_code == 200
    rows = client.get("/api/v1/my-courses").json()["decks"]
    assert [row["id"] for row in rows] == [joined]
    assert rows[0]["stats"]["total_cards"] == 1
    assert client.put(f"/api/v1/decks/{joined}/membership", json={"joined": False}).status_code == 200
    assert client.get("/api/v1/my-courses").json()["decks"] == []


def test_deck_tree_and_my_courses_are_collection_isolated(client, account):
    from fastapi.testclient import TestClient
    from core.main import app

    make_note(client, account)
    client.put(f"/api/v1/decks/{account['deck_id']}/membership", json={"joined": True})
    with TestClient(
        app, base_url="https://testserver", headers={"Origin": "http://localhost:3002"}
    ) as other:
        identity = other.post(
            "/api/v1/auth/register",
            json={"email": "courses@example.com", "password": "another strong password"},
        ).json()
        other.headers["X-CSRF-Token"] = identity["csrf_token"]
        assert other.get("/api/v1/my-courses").json()["decks"] == []
        theirs = other.get("/api/v1/decks/tree").json()["tree"]
        assert len(theirs) == 1
        assert theirs[0]["stats"]["total_cards"] == 0
        assert other.put(
            f"/api/v1/decks/{account['deck_id']}/membership", json={"joined": True}
        ).status_code == 404


def test_imported_flag_is_not_set_by_client_supplied_guids(client, account, engine):
    note = make_note(client, account)
    asset = note["id"]
    with Session(engine) as db, db.begin():
        stored = db.get(Note, UUID(asset))
        assert stored.imported is False
        stored.imported = True
    cards = client.get(
        "/api/v1/cards", params={"exclude_imported": True}
    ).json()["cards"]
    assert cards == []
    with Session(engine) as db:
        assert db.get(Note, UUID(asset)).imported is True
        deck = db.scalar(
            Deck.__table__.select().where(Deck.collection_id == UUID(account["collection"]["id"]))
        )
        assert deck is not None


def test_incremental_content_filter_and_collection_isolation(client, account, engine):
    created = []
    for guid in ["legacy:fixture:1", "user-authored"]:
        response = client.post(
            "/api/v1/notes",
            json={
                "deck_id": account["deck_id"],
                "note_type_key": "vocabulary",
                "guid": guid,
                "fields": {"word": "hello", "meaning": "你好"},
            },
        )
        assert response.status_code == 201, response.text
        created.append(response.json()["id"])
    # Import provenance is an explicit flag; a client-supplied GUID must not
    # hide user content from the editor.
    assert len(client.get("/api/v1/cards", params={"exclude_imported": True}).json()["cards"]) == 4
    with Session(engine) as db, db.begin():
        db.get(Note, UUID(created[0])).imported = True
    assert len(client.get("/api/v1/cards").json()["cards"]) == 4
    result = client.get(
        "/api/v1/cards",
        params={"exclude_imported": True, "deck_id": account["deck_id"]},
    )
    assert len(result.json()["cards"]) == 2
    client.post(
        "/api/v1/auth/register",
        json={"email": "other@example.com", "password": "another long password"},
    )
    assert client.get("/api/v1/cards", params={"exclude_imported": True}).json()["cards"] == []
    assert client.get(
        "/api/v1/cards",
        params={"exclude_imported": True, "deck_id": account["deck_id"]},
    ).status_code == 404


def test_migration_backfills_source_metadata_for_pre_existing_legacy_rows(engine):
    """Rows imported before lan33_0011 must stay findable through provenance."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    config = Config(str(Path(__file__).resolve().parents[1] / "alembic-core.ini"))
    command.downgrade(config, "lan21_0010")
    with engine.begin() as connection:
        collection_id = connection.scalar(
            text("SELECT id FROM collections WHERE kind = 'library'")
        )
        note_type_id = connection.scalar(
            text("SELECT id FROM note_types WHERE key = 'sentence'")
        )
        connection.execute(
            text(
                "INSERT INTO decks (id, collection_id, name, deck_guid, kind, parent_kind,"
                " in_my_courses, scheduling_config, created_at, updated_at)"
                " VALUES (gen_random_uuid(), :c, 'Old lesson', 'legacy:fixture:deck:7',"
                " 'standard', 'standard', false, '{}', now(), now())"
            ),
            {"c": collection_id},
        )
        connection.execute(
            text(
                "INSERT INTO notes (id, collection_id, guid, note_type_id, fields, tags,"
                " revision, created_at, updated_at)"
                " VALUES (gen_random_uuid(), :c, 'legacy:fixture:card:9', :nt,"
                " '{\"english\": \"Old sentence.\"}', '[]', 1, now(), now())"
            ),
            {"c": collection_id, "nt": note_type_id},
        )
    command.upgrade(config, "head")
    with Session(engine) as db:
        collection = db.get(Collection, collection_id)
        deck = db.scalar(select(Deck).where(Deck.deck_guid == "legacy:fixture:deck:7"))
        note = db.scalar(select(Note).where(Note.guid == "legacy:fixture:card:9"))
        assert deck.imported is True
        assert note.imported is True
        assert deck.source_metadata == {
            "kind": "deck",
            "source": "fixture",
            "legacy_id": "7",
        }
        assert note.source_metadata == {
            "kind": "card",
            "source": "fixture",
            "legacy_id": "9",
        }
        # Provenance lookup remains available without a legacy ID bridge.
        assert db.scalar(select(Deck).where(
            Deck.collection_id == collection.id,
            Deck.imported.is_(True),
            Deck.source_metadata["legacy_id"].astext == "7",
        )).id == deck.id


def test_practice_options_lists_available_templates(client, account):
    make_note(
        client,
        account,
        {"english": "Hello", "chinese": "你好"},
        "sentence_translation",
    )
    make_note(
        client,
        account,
        {"word": "apple", "meaning": "苹果"},
        "vocabulary_english_to_chinese",
    )
    response = client.get(f"/api/v1/decks/{account['deck_id']}/practice-options")
    assert response.status_code == 200, response.text
    counts = {row["key"]: row["count"] for row in response.json()["templates"]}
    assert counts == {
        "sentence_translation": 1,
        "vocabulary_english_to_chinese": 1,
    }
