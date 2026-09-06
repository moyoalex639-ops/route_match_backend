import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    _raw_db_url = os.environ.get(
        "DATABASE_URL", "postgresql://postgres:password@localhost:5432/route_match"
    )
    # SQLAlchemy needs "postgresql+psycopg://" to use the psycopg3 driver;
    # Neon (and most providers) give you a plain "postgresql://" URL, so we
    # rewrite it here rather than making you edit it by hand.
    if _raw_db_url.startswith("postgresql://"):
        _raw_db_url = _raw_db_url.replace("postgresql://", "postgresql+psycopg://", 1)
    SQLALCHEMY_DATABASE_URI = _raw_db_url

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")
    DELIVERY_RADIUS_METERS = float(os.environ.get("DELIVERY_RADIUS_METERS", 200))
