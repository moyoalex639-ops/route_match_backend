from flask import Blueprint, jsonify

from app.models import Route

routes_bp = Blueprint("routes_bp", __name__, url_prefix="/routes")


@routes_bp.get("")
def list_routes():
    """Public endpoint — no auth needed. User 1 sees this on app open."""
    active_only = Route.query.filter_by(is_active=True).all()
    return jsonify([r.to_dict() for r in active_only])


@routes_bp.get("/<uuid:route_id>")
def get_route(route_id):
    route = Route.query.get_or_404(route_id)
    return jsonify(route.to_dict())
