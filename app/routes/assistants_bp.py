from flask import Blueprint, request, jsonify

from app.extensions import db
from app.models import Assistant
from app.whatsapp_service import normalize_whatsapp_number

assistants_bp = Blueprint("assistants_bp", __name__, url_prefix="/assistants")


@assistants_bp.post("/signup")
def signup():
    """One-time sign-up. assistant_id is generated client-side and persisted on
    the device; this call registers the profile against that same ID so it
    survives reinstalls being irrelevant -- the device is the source of truth,
    this is just so operators can see who they're matching.

    whatsapp is normalized and unique across all assistants -- if this number
    is already linked to a profile created via the WhatsApp bot, that's the
    same person, so we return a conflict instead of silently creating a
    duplicate. The app should surface this to the person rather than retry."""
    data = request.get_json(force=True) or {}
    assistant_id = data.get("assistant_id")
    name = data.get("name")
    phone = data.get("phone")
    whatsapp = normalize_whatsapp_number(data.get("whatsapp"))

    if not assistant_id or not name or not phone:
        return jsonify({"error": "assistant_id, name, and phone are required"}), 400

    if whatsapp:
        conflict = Assistant.query.filter(
            Assistant.whatsapp == whatsapp, Assistant.id != assistant_id
        ).first()
        if conflict:
            return jsonify({
                "error": "This WhatsApp number is already linked to another profile.",
                "code": "whatsapp_already_linked",
            }), 409

    assistant = Assistant.query.get(assistant_id)
    if not assistant:
        assistant = Assistant(id=assistant_id)
        db.session.add(assistant)

    assistant.name = name
    assistant.phone = phone
    assistant.whatsapp = whatsapp
    db.session.commit()

    return jsonify(assistant.to_dict()), 200