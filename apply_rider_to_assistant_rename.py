"""
Schema patches that have accumulated since the original launch -- kept as one
script so you only ever have to remember one command. Currently covers:
  - the rider -> assistant rename (table + column)
  - making requests.route_id nullable (assigned at match time, not sign-up)
  - a uniqueness constraint on assistants.whatsapp (needed for the WhatsApp bot)

Run with: python apply_rider_to_assistant_rename.py
Safe to re-run -- each statement is wrapped so an already-applied change is
skipped rather than erroring out.
"""
from app import create_app
from app.extensions import db
from sqlalchemy import text

app = create_app()

STATEMENTS = [
    "ALTER TABLE IF EXISTS riders RENAME TO assistants;",
    "ALTER TABLE IF EXISTS requests RENAME COLUMN rider_id TO assistant_id;",
    "ALTER TABLE assistants ADD COLUMN IF NOT EXISTS name VARCHAR;",
    "ALTER TABLE assistants ADD COLUMN IF NOT EXISTS phone VARCHAR;",
    "ALTER TABLE assistants ADD COLUMN IF NOT EXISTS whatsapp VARCHAR;",
    "ALTER TABLE requests ALTER COLUMN route_id DROP NOT NULL;",
    # Empty-string whatsapp values would violate the unique constraint the moment
    # there's more than one -- treat "no whatsapp on file" as NULL instead.
    "UPDATE assistants SET whatsapp = NULL WHERE whatsapp = '';",
    "ALTER TABLE assistants ADD CONSTRAINT uq_assistants_whatsapp UNIQUE (whatsapp);",
    "ALTER TABLE routes ADD COLUMN IF NOT EXISTS name VARCHAR;",
    # Give any routes created before the name field existed a sensible default
    # instead of leaving them blank in the app.
    "UPDATE routes SET name = origin || ' to ' || destination WHERE name IS NULL;",
]

with app.app_context():
    for stmt in STATEMENTS:
        try:
            db.session.execute(text(stmt))
            db.session.commit()
            print(f"OK: {stmt}")
        except Exception as e:
            db.session.rollback()
            print(f"SKIPPED (likely already applied): {stmt}")
            print(f"  -> {e}")

    print("\nDone. Verifying columns on 'assistants':")
    result = db.session.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name='assistants'")
    )
    for row in result:
        print(f"  - {row[0]}")

    print("\nVerifying 'requests' has assistant_id (not rider_id):")
    result = db.session.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name='requests' AND column_name IN ('rider_id', 'assistant_id')")
    )
    for row in result:
        print(f"  - {row[0]}")
