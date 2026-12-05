"""One-off source-wins merge of frozen coach snapshots; dry-run unless --execute."""
import argparse
import json
from pathlib import Path
from sqlalchemy import text
from core.db import get_engine
from core.models import Base

ORDER = ["invitation_codes", "users", "collections", "note_types", "note_type_fields", "card_templates", "decks", "notes", "media_assets", "cards", "media_references", "study_sessions", "attempts", "daily_activities", "legacy_imports", "review_receipts", "coach_messages", "coach_executions", "coach_events", "rating_corrections", "processing_outbox", "dialogue_sessions", "dialogue_turns", "dialogue_reviews"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-dir", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    source = json.loads((args.snapshot_dir / "source-data-final.json").read_text())
    baseline = json.loads((args.snapshot_dir / "destination-data-final.json").read_text())
    missing = set(ORDER) - (set(source) & set(baseline))
    if missing:
        raise RuntimeError("Incomplete frozen snapshots: " + ", ".join(sorted(missing)))
    report = {"policy": "coach-source-wins; destination-only rows preserved", "executed": args.execute, "tables": {}}
    engine = get_engine()
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            if connection.execute(text("SELECT current_database()")).scalar() != "langear_staging":
                raise RuntimeError("This one-off merge is restricted to the existing staging database")
            connection.execute(text("SELECT pg_advisory_xact_lock(3000280030)"))
            if connection.execute(text("SELECT version_num FROM alembic_version")).scalar() != "lan35_0014":
                raise RuntimeError("Migrate staging to lan35_0014 before merging")
            for name in ORDER:
                table = Base.metadata.tables[name]
                columns = [column.name for column in table.columns]
                primary = [column.name for column in table.primary_key.columns]
                key = lambda row: tuple(str(row[column]) for column in primary)
                old = {key(row): row for row in baseline.get(name, [])}
                live = connection.execute(text("SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM " + name + ") t")).scalar()
                live_map = {key(row): row for row in live}
                if live_map != old:
                    raise RuntimeError("Destination changed since freeze: " + name)
                new = [row for row in source.get(name, []) if key(row) not in old]
                changed = [row for row in source.get(name, []) if key(row) in old and row != old[key(row)]]
                quoted = lambda values: ", ".join('"' + value + '"' for value in values)
                sql = ('INSERT INTO "' + name + '" (' + quoted(columns) + ') SELECT ' + quoted(columns) + ' FROM jsonb_populate_recordset(NULL::"' + name + '", CAST(:rows AS jsonb)) ON CONFLICT (' + quoted(primary) + ') DO UPDATE SET ' + ", ".join('"' + column + '" = EXCLUDED."' + column + '"' for column in columns if column not in primary))
                rows = new + changed
                for start in range(0, len(rows), 500):
                    connection.execute(text(sql), {"rows": json.dumps(rows[start:start + 500])})
                expected = dict(old)
                expected.update({key(row): row for row in source.get(name, [])})
                after = connection.execute(text("SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM " + name + ") t")).scalar()
                if {key(row): row for row in after} != expected:
                    raise RuntimeError("Post-merge row mismatch: " + name)
                report["tables"][name] = {"inserted": len(new), "source_wins_updates": len(changed), "before": len(old), "after": len(after)}
            connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            if args.execute:
                transaction.commit()
            else:
                transaction.rollback()
        except Exception:
            if transaction.is_active:
                transaction.rollback()
            raise
    engine.dispose()
    target = args.snapshot_dir / ("merge-result.json" if args.execute else "merge-dry-run.json")
    target.write_text(json.dumps(report, indent=2))
    target.chmod(0o600)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
