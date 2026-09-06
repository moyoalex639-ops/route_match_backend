from datetime import datetime, timezone
from flask import Blueprint, request, jsonify, current_app

from app.extensions import db
from app.models import Assistant, Route, RideRequest, LocationPing, next_day_six_am_utc
from app.geo_utils import distance_meters

requests_bp = Blueprint("requests_bp", __name__, url_prefix="/requests")


def _ensure_assistant(assistant_id):
    """No sign-in for User 1 -- the client generates a UUID and persists it locally.
    First time we see it, create the row; after that, just reuse it."""
    assistant = Assistant.query.get(assistant_id)
    if not assistant:
        assistant = Assistant(id=assistant_id)
        db.session.add(assistant)
        db.session.commit()
    return assistant



def expire_pending_requests():
    """Mark overdue pending requests as expired. Expiration is enforced lazily
    on every request-related read/write, so no background worker is required."""
    now = datetime.now(timezone.utc)
    stale = RideRequest.query.filter(
        RideRequest.status == "pending",
        RideRequest.expires_at.isnot(None),
        RideRequest.expires_at <= now,
    ).all()
    if not stale:
        return 0
    for ride_request in stale:
        ride_request.status = "expired"
    db.session.commit()
    return len(stale)


def create_pending_request(assistant_id):
    """Create a request unless the assistant already has one waiting.
    Pending requests expire at 06:00 Africa/Harare on the following calendar day."""
    expire_pending_requests()
    _ensure_assistant(assistant_id)
    existing = RideRequest.query.filter_by(assistant_id=assistant_id, status="pending").first()
    if existing:
        return existing, False
    created_at = datetime.now(timezone.utc)
    new_request = RideRequest(
        assistant_id=assistant_id,
        status="pending",
        created_at=created_at,
        expires_at=next_day_six_am_utc(created_at),
    )
    db.session.add(new_request)
    db.session.commit()
    return new_request, True


def mark_delivered(ride_request):
    """Shared by the operator's manual-complete button and the WhatsApp bot's
    DONE command -- either party can close out a request early, which matters
    for WhatsApp-only assistants who have no app pinging GPS to auto-detect
    arrival. Returns False (no-op) if the request isn't in a state that can
    be completed, e.g. already delivered or still pending."""
    if ride_request.status not in ("matched", "in_transit"):
        return False
    ride_request.status = "delivered"
    ride_request.delivered_at = datetime.now(timezone.utc)
    db.session.commit()
    return True


@requests_bp.post("")
def create_request():
    expire_pending_requests()
    data = request.get_json(force=True) or {}
    assistant_id = data.get("assistant_id")
    if not assistant_id:
        return jsonify({"error": "assistant_id is required"}), 400

    ride_request, created = create_pending_request(assistant_id)
    return jsonify(ride_request.to_dict()), 201 if created else 200


@requests_bp.get("/mine/<uuid:assistant_id>")
def my_requests(assistant_id):
    """User 1 polls this to see their own request status. Once matched, the
    response includes pickup_point and route -- otherwise those stay hidden/null,
    since a pending request shouldn't show route details yet."""
    expire_pending_requests()
    reqs = (
        RideRequest.query.filter_by(assistant_id=assistant_id)
        .order_by(RideRequest.created_at.desc())
        .all()
    )
    return jsonify([r.to_dict(include_route=(r.status != "pending")) for r in reqs])


@requests_bp.post("/<uuid:request_id>/location")
def post_location(request_id):
    """Assistant pushes a location ping every 30-60s once matched. Only accepted
    for matched/in_transit requests -- pending or delivered requests reject this,
    which naturally enforces 'tracking only runs from match until delivery'."""
    ride_request = RideRequest.query.get_or_404(request_id)

    data = request.get_json(force=True) or {}
    assistant_id = data.get("assistant_id")
    lat = data.get("lat")
    lng = data.get("lng")

    if assistant_id is None or lat is None or lng is None:
        return jsonify({"error": "assistant_id, lat, and lng are required"}), 400
    if str(ride_request.assistant_id) != str(assistant_id):
        return jsonify({"error": "assistant_id does not match this request"}), 403
    if ride_request.status not in ("matched", "in_transit"):
        return jsonify({"error": f"Cannot log location for a request that is '{ride_request.status}'"}), 409

    ping = LocationPing(request_id=ride_request.id, lat=lat, lng=lng)
    db.session.add(ping)

    if ride_request.status == "matched":
        ride_request.status = "in_transit"

    # Auto-complete delivery once close enough to the route's final destination
    route = Route.query.get(ride_request.route_id)
    delivered_now = False
    if route and route.waypoints:
        destination = route.waypoints[-1]
        dist = distance_meters(lat, lng, destination["lat"], destination["lng"])
        if dist <= current_app.config["DELIVERY_RADIUS_METERS"]:
            ride_request.status = "delivered"
            ride_request.delivered_at = datetime.now(timezone.utc)
            delivered_now = True

    db.session.commit()
    return jsonify({"status": ride_request.status, "delivered": delivered_now})

@requests_bp.get("/history/<uuid:assistant_id>")
def assistant_history(assistant_id):
    """Completed delivery history for the assistant. The operator can reset
    the visible history without deleting the underlying delivery records."""
    from app.models import Assistant
    assistant = Assistant.query.get_or_404(assistant_id)
    query = RideRequest.query.filter(
        RideRequest.assistant_id == assistant.id,
        RideRequest.status == "delivered",
    )
    if assistant.history_reset_at:
        query = query.filter(RideRequest.delivered_at > assistant.history_reset_at)
    rows = query.order_by(RideRequest.delivered_at.desc()).all()
    return jsonify([r.to_dict(include_route=True, include_assistant=True) for r in rows])
