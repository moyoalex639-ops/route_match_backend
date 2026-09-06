"""
Run with: python seed.py
Operators no longer have individual accounts -- login uses one shared
password (see OPERATOR_SHARED_PASSWORD in operator_bp.py), and the single
underlying operator identity is created automatically on first login.
This script is kept as a no-op placeholder in case future seeding is needed.
"""
from app import create_app

app = create_app()

if __name__ == "__main__":
    print("No seeding needed -- operator identity is created automatically on first login.")
