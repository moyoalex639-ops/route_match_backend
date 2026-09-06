"""
Run with: python apply_schema_changes.py
Applies pending schema changes directly, using the same DATABASE_URL your
Flask app already uses successfully. Safe to re-run -- skips anything that
already exists instead of erroring out.
"""
from app import create_app
from app.extensions import db
from sqlalchemy import text

app = create_app()

STATEMENTS = [
    "ALTER TABLE riders ADD COLUMN IF NOT EXISTS name VARCHAR;",
    "ALTER TABLE riders ADD COLUMN IF NOT EXISTS phone VARCHAR;",
    "ALTER TABLE riders ADD COLUMN IF NOT EXISTS whatsapp VARCHAR;",
    "ALTER TABLE requests ALTER COLUMN route_id DROP NOT NULL;",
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

    print("\nDone. Verifying columns on 'riders':")
    result = db.session.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name='riders'")
    )
    for row in result:
        print(f"  - {row[0]}")
