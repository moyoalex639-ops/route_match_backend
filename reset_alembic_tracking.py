"""
Run with: python reset_alembic_tracking.py
Clears the alembic_version tracking table so 'flask db stamp head' can work
without erroring on a revision ID that doesn't exist in this local
migrations folder (this happens when a fresh zip's migrations folder
doesn't match what a previous session's database was stamped with).
Your actual data and tables are untouched -- this only clears Alembic's
bookkeeping table.
"""
from app import create_app
from app.extensions import db
from sqlalchemy import text

app = create_app()

with app.app_context():
    db.session.execute(text("DROP TABLE IF EXISTS alembic_version;"))
    db.session.commit()
    print("Cleared alembic_version tracking table. Now run: flask db stamp head")
