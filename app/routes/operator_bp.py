import os
from datetime import datetime, timezone
from flask import Blueprint, request, jsonify, g
from sqlalchemy import func

from app.extensions import db
from app.models import Operator, Route, RideRequest, SavedPickupPoint
from app.auth import generate_operator_token, require_operator_auth
from app.whatsapp_service import send_whatsapp_text
from app.routes.requests_bp import mark_delivered, expire_pending_requests

operator_bp = Blueprint("operator_bp", __name__, url_prefix="/operator")

# Single shared password for all operators/assistants -- no individual
# accounts. Everyone who enters this password acts as the same operator
# identity, which routes/matches are still attributed to internally.
OPERATOR_SHARED_PASSWORD = os.environ.get("OPERATOR_SHARED_PASSWORD", "Agrifora@2026$")
SHARED_OPERATOR_NAME = "Agrifora Operator"


def _get_or_create_shared_operator():
    operator = Operator.query.filter_by(name=SHARED_OPERATOR_NAME).first()
    if not operator:
        operator = Operator(name=SHARED_OPERATOR_NAME, pin_hash="unused")
        db.session.add(operator)
        db.session.commit()
    return operator


@operator_bp.post("/login")
def login():
    data = request.get_json(force=True) or {}
    password = data.get("password")
    if not password:
        return jsonify({"error": "password is required"}), 400
    if password != OPERATOR_SHARED_PASSWORD:
        return jsonify({"error": "Incorrect password"}), 401

    operator = _get_or_create_shared_operator()
    token = generate_operator_token(operator.id)
    return jsonify({"token": token, "operator": operator.to_dict()})


@operator_bp.get("/routes")
@require_operator_auth
def list_own_routes():
    """Routes belonging to the logged-in operator, including inactive ones,
    so they can see and manage everything they've created. Each route also
    carries matched_count -- how many assistants are currently matched or
    in transit on it -- since more than one assistant can share a route,
    up to its capacity."""
    routes = Route.query.filter_by(operator_id=g.operator_id).order_by(Route.created_at.desc()).all()

    counts = dict(
        db.session.query(RideRequest.route_id, func.count(RideRequest.id))
        .filter(
            RideRequest.route_id.in_([r.id for r in routes]),
            RideRequest.status.in_(("matched", "in_transit")),
        )
        .group_by(RideRequest.route_id)
        .all()
    )

    result = []
    for r in routes:
        data = r.to_dict()
        data["matched_count"] = counts.get(r.id, 0)
        result.append(data)
    return jsonify(result)


@operator_bp.post("/routes")
@require_operator_auth
def create_route():
    """Operator creates a new route. This is the 'seeding' action — once created,
    it's saved permanently in the DB, not wiped by any script."""
    data = request.get_json(force=True) or {}

    required = ["name", "destination", "route_type", "waypoints"]
    missing = [f for f in required if not data.get(f)]
    if missing:
        return jsonify({"error": f"Missing required fields: {missing}"}), 400

    if data["route_type"] not in ("local", "regional"):
        return jsonify({"error": "route_type must be 'local' or 'regional'"}), 400

    waypoint_count = len(data["waypoints"])
    if not (2 <= waypoint_count <= 4):
        return jsonify({"error": "A route needs 2-4 stops: Harare plus 1-3 drop-off cities"}), 400

    route = Route(
        operator_id=g.operator_id,
        name=data["name"],
        origin=data.get("origin", "Harare"),
        destination=data["destination"],
        route_type=data["route_type"],
        waypoints=data["waypoints"],  # [{lat, lng, name}, ...]
        active_days=data.get("active_days", []),
        capacity=data.get("capacity", 4),
        is_active=True,
    )
    db.session.add(route)
    db.session.commit()
    return jsonify(route.to_dict()), 201


@operator_bp.patch("/routes/<uuid:route_id>")
@require_operator_auth
def update_route(route_id):
    """Update or deactivate a route. Only the operator who owns it can edit it."""
    route = Route.query.get_or_404(route_id)
    if str(route.operator_id) != str(g.operator_id):
        return jsonify({"error": "You do not own this route"}), 403

    data = request.get_json(force=True) or {}

    if "waypoints" in data and not (2 <= len(data["waypoints"]) <= 4):
        return jsonify({"error": "A route needs 2-4 stops: Harare plus 1-3 drop-off cities"}), 400

    for field in ["name", "destination", "route_type", "waypoints", "active_days", "capacity", "is_active"]:
        if field in data:
            setattr(route, field, data[field])

    db.session.commit()
    return jsonify(route.to_dict())



@operator_bp.delete("/routes/<uuid:route_id>")
@require_operator_auth
def delete_route(route_id):
    """Permanently delete a route owned by the operator.
    Matched assistants are released as cancelled; in-transit assistants are
    protected so deleting a route cannot silently interrupt an active journey."""
    route = Route.query.get_or_404(route_id)
    if str(route.operator_id) != str(g.operator_id):
        return jsonify({"error": "You do not own this route"}), 403

    active = RideRequest.query.filter(
        RideRequest.route_id == route.id,
        RideRequest.status.in_(("matched", "in_transit")),
    ).all()
    if any(r.status == "in_transit" for r in active):
        return jsonify({"error": "This route has an assistant already en route. Remove or complete that journey before deleting the route."}), 409

    for ride_request in active:
        ride_request.status = "cancelled"
        ride_request.route_id = None
        ride_request.pickup_point = None
        ride_request.matched_by = None
        ride_request.matched_at = None

    # Location pings belong to requests, not the route. Keep request history
    # but clear the route's assignments before removing the route row.
    db.session.delete(route)
    db.session.commit()
    return jsonify({"deleted": True, "route_id": str(route_id)})


@operator_bp.get("/requests")
@require_operator_auth
def pending_requests():
    """All pending requests, visible to every operator -- since no route is
    assigned yet, any operator can claim (match) any assistant to one of their routes."""
    expire_pending_requests()
    pending = (
        RideRequest.query.filter(RideRequest.status == "pending")
        .order_by(RideRequest.created_at.asc())
        .all()
    )
    return jsonify([r.to_dict(include_route=False, include_assistant=True) for r in pending])


@operator_bp.get("/requests/active")
@require_operator_auth
def active_requests():
    """Matched or in-transit requests -- assistants the operator has already
    accepted and needs to track until delivery."""
    route_ids = [r.id for r in Route.query.filter_by(operator_id=g.operator_id).all()]
    active = (
        RideRequest.query.filter(
            RideRequest.route_id.in_(route_ids),
            RideRequest.status.in_(["matched", "in_transit"]),
        )
        .order_by(RideRequest.matched_at.asc())
        .all()
    )
    return jsonify([r.to_dict(include_route=True, include_assistant=True) for r in active])


@operator_bp.post("/requests/<uuid:request_id>/match")
@require_operator_auth
def match_request(request_id):
    """Operator claims a pending assistant AND assigns them to one of their own
    routes in the same action. The pickup point is always the route's own
    origin (its first waypoint, set once when the route was created) -- there's
    no reason to ask the operator to set it again per-assistant. More than one
    assistant can share a route, up to its capacity."""
    ride_request = RideRequest.query.get_or_404(request_id)

    if ride_request.status != "pending":
        return jsonify({"error": f"Request is already '{ride_request.status}', cannot match"}), 409

    data = request.get_json(force=True) or {}

    route_id = data.get("route_id")
    if not route_id:
        return jsonify({"error": "route_id is required to match this assistant"}), 400
    route = Route.query.get(route_id)
    if not route or str(route.operator_id) != str(g.operator_id):
        return jsonify({"error": "That route does not belong to you"}), 403
    if not route.is_active:
        return jsonify({"error": "That route is not active"}), 400
    if not route.waypoints:
        return jsonify({"error": "This route has no waypoints set"}), 400

    current_count = RideRequest.query.filter(
        RideRequest.route_id == route.id,
        RideRequest.status.in_(("matched", "in_transit")),
    ).count()
    if current_count >= (route.capacity or 1):
        return jsonify({"error": f"This route is full ({current_count}/{route.capacity})"}), 409

    pickup_point_id = data.get("pickup_point_id")
    pickup_point = None
    if pickup_point_id:
        saved_point = SavedPickupPoint.query.get(pickup_point_id)
        if not saved_point or saved_point.route_id != route.id or str(saved_point.operator_id) != str(g.operator_id):
            return jsonify({"error": "That pickup point is not available for this route"}), 400
        saved_point.last_used_at = datetime.now(timezone.utc)
        pickup_point = saved_point.to_dict()

    else:
        raw_point = data.get("pickup_point")
        if raw_point:
            description = str(raw_point.get("description") or "Pickup point").strip()
            lat = raw_point.get("lat")
            lng = raw_point.get("lng")
            try:
                lat = float(lat) if lat is not None else None
                lng = float(lng) if lng is not None else None
            except (TypeError, ValueError):
                return jsonify({"error": "lat and lng must be numbers if provided"}), 400

            saved_point = SavedPickupPoint.query.filter_by(
                route_id=route.id, description=description
            ).first()
            if saved_point is None:
                saved_point = SavedPickupPoint(
                    operator_id=g.operator_id, route_id=route.id,
                    description=description, lat=lat, lng=lng,
                )
                db.session.add(saved_point)
            else:
                saved_point.last_used_at = datetime.now(timezone.utc)
                if lat is not None and lng is not None:
                    saved_point.lat, saved_point.lng = lat, lng
            db.session.flush()
            pickup_point = {"lat": lat, "lng": lng, "description": description, "id": str(saved_point.id)}
        else:
            origin_waypoint = route.waypoints[0]
            pickup_point = {
                "lat": origin_waypoint["lat"],
                "lng": origin_waypoint["lng"],
                "description": origin_waypoint.get("name") or route.origin,
            }


    ride_request.route_id = route.id
    ride_request.status = "matched"
    ride_request.pickup_point = pickup_point
    ride_request.matched_by = g.operator_id
    ride_request.matched_at = datetime.now(timezone.utc)
    db.session.commit()

    if ride_request.assistant and ride_request.assistant.whatsapp:
        route_label = route.name or f"{route.origin} → {route.destination}"
        send_whatsapp_text(
            ride_request.assistant.whatsapp,
            f"You've been matched! 🚐\n\n"
            f"Route: {route_label}\n"
            f"Pickup: {pickup_point['description']}\n\n"
            f"Head to the pickup point -- your operator will be tracking you from there.",
        )

    return jsonify(ride_request.to_dict(include_route=True))



@operator_bp.get("/routes/<uuid:route_id>/assistants")
@require_operator_auth
def route_assistants(route_id):
    route = Route.query.get_or_404(route_id)
    if str(route.operator_id) != str(g.operator_id):
        return jsonify({"error": "You do not own this route"}), 403
    requests = RideRequest.query.filter(
        RideRequest.route_id == route.id,
        RideRequest.status.in_(("matched", "in_transit")),
    ).order_by(RideRequest.matched_at.asc()).all()
    return jsonify([
        r.to_dict(include_route=False, include_assistant=True) for r in requests
    ])


@operator_bp.delete("/requests/<uuid:request_id>/route")
@require_operator_auth
def remove_assistant_from_route(request_id):
    """Release an assistant from a route before they are en route."""
    ride_request = RideRequest.query.get_or_404(request_id)
    route = Route.query.get(ride_request.route_id)
    if not route or str(route.operator_id) != str(g.operator_id):
        return jsonify({"error": "This request is not on one of your routes"}), 403

    if ride_request.status == "in_transit":
        return jsonify({"error": "This assistant is already en route and cannot be removed from the route."}), 409
    if ride_request.status != "matched":
        return jsonify({"error": f"Cannot remove an assistant from a request that is '{ride_request.status}'"}), 409

    ride_request.status = "cancelled"
    ride_request.route_id = None
    ride_request.pickup_point = None
    ride_request.matched_by = None
    ride_request.matched_at = None
    db.session.commit()

    if ride_request.assistant and ride_request.assistant.whatsapp:
        send_whatsapp_text(
            ride_request.assistant.whatsapp,
            "Your route assignment was removed by the operator. You can submit a new request when you need another route.",
        )

    return jsonify(ride_request.to_dict(include_route=False, include_assistant=True))


@operator_bp.get("/requests/<uuid:request_id>/location")
@require_operator_auth
def latest_location(request_id):
    """Operator polls this for the matched assistant's most recent position."""
    from app.models import LocationPing

    ride_request = RideRequest.query.get_or_404(request_id)
    route = Route.query.get(ride_request.route_id)
    if not route or str(route.operator_id) != str(g.operator_id):
        return jsonify({"error": "This request is not on one of your routes"}), 403

    latest = (
        LocationPing.query.filter_by(request_id=request_id)
        .order_by(LocationPing.recorded_at.desc())
        .first()
    )
    if not latest:
        return jsonify({"location": None, "status": ride_request.status})

    return jsonify({"location": latest.to_dict(), "status": ride_request.status})


@operator_bp.post("/requests/<uuid:request_id>/complete")
@require_operator_auth
def manual_complete(request_id):
    """Manual fallback in case GPS is noisy and auto-arrival detection doesn't fire."""
    ride_request = RideRequest.query.get_or_404(request_id)
    route = Route.query.get(ride_request.route_id)
    if not route or str(route.operator_id) != str(g.operator_id):
        return jsonify({"error": "This request is not on one of your routes"}), 403

    if not mark_delivered(ride_request):
        return jsonify({"error": f"Cannot complete a request that is '{ride_request.status}'"}), 409

    return jsonify(ride_request.to_dict(include_route=True))

@operator_bp.get("/routes/<uuid:route_id>/pickup-points")
@require_operator_auth
def list_saved_pickup_points(route_id):
    from app.models import SavedPickupPoint
    route = Route.query.get_or_404(route_id)
    if str(route.operator_id) != str(g.operator_id):
        return jsonify({"error": "You do not own this route"}), 403
    points = SavedPickupPoint.query.filter_by(route_id=route.id).order_by(
        SavedPickupPoint.last_used_at.desc()
    ).all()
    return jsonify([p.to_dict() for p in points])


@operator_bp.post("/routes/<uuid:route_id>/pickup-points")
@require_operator_auth
def create_saved_pickup_point(route_id):
    from app.models import SavedPickupPoint
    route = Route.query.get_or_404(route_id)
    if str(route.operator_id) != str(g.operator_id):
        return jsonify({"error": "You do not own this route"}), 403
    data = request.get_json(force=True) or {}
    description = str(data.get("description") or "").strip()
    if not description:
        return jsonify({"error": "description is required"}), 400

    lat = data.get("lat")
    lng = data.get("lng")
    try:
        lat = float(lat) if lat is not None else None
        lng = float(lng) if lng is not None else None
    except (TypeError, ValueError):
        return jsonify({"error": "lat and lng must be numbers if provided"}), 400

    # Reuse an existing point if the operator gives the same description.
    # This prevents duplicate saved points with the same name.
    point = SavedPickupPoint.query.filter_by(
        route_id=route.id, description=description
    ).first()
    if point is None:
        point = SavedPickupPoint(
            operator_id=g.operator_id, route_id=route.id,
            description=description, lat=lat, lng=lng,
        )
        db.session.add(point)
    else:
        point.last_used_at = datetime.now(timezone.utc)
        if lat is not None and lng is not None:
            point.lat, point.lng = lat, lng
    db.session.commit()
    return jsonify(point.to_dict()), 201

@operator_bp.get("/assistants/<uuid:assistant_id>/history")
@require_operator_auth
def assistant_history_for_operator(assistant_id):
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


@operator_bp.post("/assistants/<uuid:assistant_id>/history/reset")
@require_operator_auth
def reset_assistant_history(assistant_id):
    from app.models import Assistant
    assistant = Assistant.query.get_or_404(assistant_id)
    assistant.history_reset_at = datetime.now(timezone.utc)
    db.session.commit()
    return jsonify({"reset": True, "assistant_id": str(assistant.id), "reset_at": assistant.history_reset_at.isoformat()})

@operator_bp.get("/history")
@require_operator_auth
def all_delivery_history_for_operator():
    """All completed deliveries visible to the operator, grouped client-side by assistant."""
    from app.models import Assistant
    assistants = Assistant.query.join(RideRequest, Assistant.id == RideRequest.assistant_id).filter(
        RideRequest.status == "delivered"
    ).distinct().all()
    result = []
    for assistant in assistants:
        query = RideRequest.query.filter(
            RideRequest.assistant_id == assistant.id,
            RideRequest.status == "delivered",
        )
        if assistant.history_reset_at:
            query = query.filter(RideRequest.delivered_at > assistant.history_reset_at)
        deliveries = query.order_by(RideRequest.delivered_at.desc()).all()
        if deliveries:
            result.append({
                "assistant": assistant.to_dict(),
                "deliveries": [r.to_dict(include_route=True, include_assistant=False) for r in deliveries],
            })
    result.sort(key=lambda x: (x["deliveries"][0].get("delivered_at") or ""), reverse=True)
    return jsonify(result)
