import uuid
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.dialects.postgresql import UUID, JSONB, ARRAY
from app.extensions import db


def now_utc():
    return datetime.now(timezone.utc)


def next_day_six_am_utc(from_dt=None):
    current = from_dt or now_utc()
    local = current.astimezone(ZoneInfo("Africa/Harare"))
    cutoff_local = (local + timedelta(days=1)).replace(
        hour=6, minute=0, second=0, microsecond=0
    )
    return cutoff_local.astimezone(timezone.utc)


class Operator(db.Model):
    """User 2 — a route owner. Only ~5 of these, provisioned manually, not self-registered."""

    __tablename__ = "operators"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = db.Column(db.String, nullable=False)
    pin_hash = db.Column(db.String, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=now_utc)

    routes = db.relationship("Route", back_populates="operator")

    def to_dict(self):
        return {"id": str(self.id), "name": self.name}


class Route(db.Model):
    """A route from Harare to a destination, owned by one operator."""

    __tablename__ = "routes"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    operator_id = db.Column(UUID(as_uuid=True), db.ForeignKey("operators.id"), nullable=False)
    name = db.Column(db.String)  # operator-given label, e.g. "Mashonaland Central trip"
    origin = db.Column(db.String, nullable=False, default="Harare")
    destination = db.Column(db.String, nullable=False)
    route_type = db.Column(db.String, nullable=False)  # 'local' or 'regional'
    waypoints = db.Column(JSONB)  # [{lat, lng, name}, ...]
    active_days = db.Column(ARRAY(db.String))  # ['mon', 'wed', 'fri']
    capacity = db.Column(db.Integer, default=1)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime(timezone=True), default=now_utc)

    operator = db.relationship("Operator", back_populates="routes")
    requests = db.relationship("RideRequest", back_populates="route")

    def to_dict(self):
        return {
            "id": str(self.id),
            "operator_id": str(self.operator_id),
            "name": self.name,
            "origin": self.origin,
            "destination": self.destination,
            "route_type": self.route_type,
            "waypoints": self.waypoints,
            "active_days": self.active_days,
            "capacity": self.capacity,
            "is_active": self.is_active,
        }


class Assistant(db.Model):
    """User 1 — anonymous device identity, no sign-in. Client generates and persists this UUID."""

    __tablename__ = "assistants"

    id = db.Column(UUID(as_uuid=True), primary_key=True)
    name = db.Column(db.String)
    phone = db.Column(db.String)
    whatsapp = db.Column(db.String, unique=True)  # normalized E.164 digits, e.g. "263771234567"
    first_seen = db.Column(db.DateTime(timezone=True), default=now_utc)
    history_reset_at = db.Column(db.DateTime(timezone=True), nullable=True)

    def to_dict(self):
        return {
            "id": str(self.id),
            "name": self.name,
            "phone": self.phone,
            "whatsapp": self.whatsapp,
            "history_reset_at": self.history_reset_at.isoformat() if self.history_reset_at else None,
        }

    @staticmethod
    def find_or_create_by_whatsapp(whatsapp_number):
        """The WhatsApp bot has no client-generated UUID to work with -- the
        phone number itself is the identity. First message from a new number
        creates the row; every message after that finds the same one."""
        assistant = Assistant.query.filter_by(whatsapp=whatsapp_number).first()
        if not assistant:
            assistant = Assistant(id=uuid.uuid4(), whatsapp=whatsapp_number)
            db.session.add(assistant)
            db.session.commit()
        return assistant


class SavedPickupPoint(db.Model):
    """Reusable pickup locations saved by an operator for a route."""

    __tablename__ = "saved_pickup_points"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    operator_id = db.Column(UUID(as_uuid=True), db.ForeignKey("operators.id"), nullable=False)
    route_id = db.Column(UUID(as_uuid=True), db.ForeignKey("routes.id"), nullable=False)
    description = db.Column(db.String, nullable=False)
    lat = db.Column(db.Float, nullable=True)
    lng = db.Column(db.Float, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=now_utc)
    last_used_at = db.Column(db.DateTime(timezone=True), default=now_utc)

    route = db.relationship("Route")

    def to_dict(self):
        return {
            "id": str(self.id),
            "route_id": str(self.route_id),
            "description": self.description,
            "lat": self.lat,
            "lng": self.lng,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_used_at": self.last_used_at.isoformat() if self.last_used_at else None,
        }


class RideRequest(db.Model):
    __tablename__ = "requests"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    assistant_id = db.Column(UUID(as_uuid=True), db.ForeignKey("assistants.id"), nullable=False)
    route_id = db.Column(UUID(as_uuid=True), db.ForeignKey("routes.id"), nullable=True)
    status = db.Column(db.String, default="pending")
    # pending -> matched -> in_transit -> delivered / cancelled
    pickup_point = db.Column(JSONB)  # {lat, lng, description} set on match
    matched_by = db.Column(UUID(as_uuid=True), db.ForeignKey("operators.id"))
    matched_at = db.Column(db.DateTime(timezone=True))
    delivered_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), default=now_utc)
    expires_at = db.Column(db.DateTime(timezone=True))

    route = db.relationship("Route", back_populates="requests")
    pings = db.relationship("LocationPing", back_populates="request", order_by="LocationPing.recorded_at.desc()")

    assistant = db.relationship("Assistant")

    def to_dict(self, include_route=False, include_assistant=False):
        data = {
            "id": str(self.id),
            "assistant_id": str(self.assistant_id),
            "route_id": str(self.route_id) if self.route_id else None,
            "status": self.status,
            "pickup_point": self.pickup_point,
            "matched_at": self.matched_at.isoformat() if self.matched_at else None,
            "delivered_at": self.delivered_at.isoformat() if self.delivered_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
        }
        if include_route and self.route:
            data["route"] = self.route.to_dict()
        if include_assistant and self.assistant:
            data["assistant"] = self.assistant.to_dict()
        return data


class LocationPing(db.Model):
    __tablename__ = "location_pings"

    id = db.Column(db.BigInteger, primary_key=True)
    request_id = db.Column(UUID(as_uuid=True), db.ForeignKey("requests.id"), nullable=False)
    lat = db.Column(db.Float, nullable=False)
    lng = db.Column(db.Float, nullable=False)
    recorded_at = db.Column(db.DateTime(timezone=True), default=now_utc)

    request = db.relationship("RideRequest", back_populates="pings")

    def to_dict(self):
        return {
            "lat": self.lat,
            "lng": self.lng,
            "recorded_at": self.recorded_at.isoformat(),
        }
