import jwt
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import request, jsonify, current_app, g

ALGORITHM = "HS256"
TOKEN_EXPIRY_HOURS = 12


def generate_operator_token(operator_id):
    payload = {
        "operator_id": str(operator_id),
        "exp": datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRY_HOURS),
    }
    return jwt.encode(payload, current_app.config["SECRET_KEY"], algorithm=ALGORITHM)


def require_operator_auth(fn):
    """Protects an endpoint so only a logged-in operator (User 2) can call it.
    Expects header: Authorization: Bearer <token>
    Sets g.operator_id for the view to use.
    """

    @wraps(fn)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"error": "Missing or invalid Authorization header"}), 401

        token = auth_header.split(" ", 1)[1]
        try:
            payload = jwt.decode(token, current_app.config["SECRET_KEY"], algorithms=[ALGORITHM])
        except jwt.ExpiredSignatureError:
            return jsonify({"error": "Token expired, please log in again"}), 401
        except jwt.InvalidTokenError:
            return jsonify({"error": "Invalid token"}), 401

        g.operator_id = payload["operator_id"]
        return fn(*args, **kwargs)

    return wrapper
