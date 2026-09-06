"""
Run with: python apply_request_expiry.py

Adds the request expiry timestamp used to enforce the 06:00 Africa/Harare
next-day timeout. Safe to re-run.
"""
from app import create_app
from app.extensions import db
from sqlalchemy import text

app = create_app()

with app.app_context():
    stmt = "ALTER TABLE requests ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;"
    try:
        db.session.execute(text(stmt))
        db.session.commit()
        db.session.execute(text("""
            UPDATE requests
            SET expires_at = (
                (
                    (created_at AT TIME ZONE 'Africa/Harare')::date
                    + INTERVAL '1 day'
                    + TIME '06:00'
                ) AT TIME ZONE 'Africa/Harare'
            )
            WHERE status = 'pending' AND expires_at IS NULL
        """))
        db.session.commit()
        print("OK: expires_at column is ready and existing pending requests were backfilled.")
    except Exception as e:
        db.session.rollback()
        print(f"SKIPPED: {e}")
