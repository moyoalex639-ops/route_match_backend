import time
import requests
from flask import Blueprint, request, jsonify

from app.auth import require_operator_auth

geocode_bp = Blueprint("geocode_bp", __name__, url_prefix="/geocode")

NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
PHOTON_SEARCH_URL = "https://photon.komoot.io/api/"
# Nominatim's usage policy requires a real identifying User-Agent -- update the
# contact email before going live: https://operations.osmfoundation.org/policies/nominatim/
HEADERS = {"User-Agent": "RouteMatchApp/1.0 (student project, contact: you@example.com)"}


@geocode_bp.get("/reverse")
@require_operator_auth
def reverse_geocode():
    """Tap-on-map -> city name. Only operators call this, when building a route.
    Nominatim is a free shared service and occasionally times out or rate-limits
    under load -- one retry clears most of those. If it still fails, we fall
    back to showing the raw coordinates instead of blocking the operator
    entirely; they can rename the point by hand."""
    lat = request.args.get("lat", type=float)
    lng = request.args.get("lng", type=float)
    if lat is None or lng is None:
        return jsonify({"error": "lat and lng query params are required"}), 400

    data = None
    last_error = None
    for attempt in range(2):
        try:
            resp = requests.get(
                NOMINATIM_URL,
                params={"lat": lat, "lon": lng, "format": "json", "zoom": 10},
                headers=HEADERS,
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            break
        except requests.RequestException as e:
            last_error = e
            if attempt == 0:
                time.sleep(1)

    if data is None:
        print(f"[geocode] Nominatim unreachable after retry: {last_error}")
        fallback_name = f"{lat:.4f}, {lng:.4f}"
        return jsonify({"name": fallback_name, "province": None, "lat": lat, "lng": lng, "fallback": True})

    address = data.get("address", {})
    # Nominatim splits places inconsistently -- fall back through likely city-ish fields
    city_name = (
        address.get("city")
        or address.get("town")
        or address.get("village")
        or address.get("county")
        or data.get("display_name", "Unknown location")
    )
    # Zimbabwe's provinces come back in Nominatim's "state" field, e.g. "Harare
    # Province", "Mashonaland East" -- used as the default name for drop-off
    # points, since routes are organized by province rather than exact address.
    province = address.get("state")

    return jsonify({"name": city_name, "province": province, "lat": lat, "lng": lng})

@geocode_bp.get("/search")
@require_operator_auth
def search_geocode():
    """Search-bar -> list of place candidates, backed by Photon (not
    Nominatim) because this fires on every keystroke as the operator types,
    which Nominatim's usage policy disallows on its public server. Photon is
    built for exactly this live-search use case and shares the same
    OpenStreetMap data underneath."""
    query = (request.args.get("q") or "").strip()
    if len(query) < 2:
        return jsonify([])

    data = None
    last_error = None
    for attempt in range(2):
        try:
            resp = requests.get(
                PHOTON_SEARCH_URL,
                params={
                    "q": query,
                    "limit": 12,
                    "lang": "en",
                    # Bias toward Zimbabwe's rough center so ambiguous names
                    # (e.g. "Harare") rank local results first.
                    "lat": -19.0154,
                    "lon": 29.1549,
                },
                headers=HEADERS,
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            break
        except requests.RequestException as e:
            last_error = e
            if attempt == 0:
                time.sleep(1)

    if data is None:
        print(f"[geocode] Photon search unreachable after retry: {last_error}")
        return jsonify([])

    results = []
    for feature in data.get("features", []):
        props = feature.get("properties", {})
        # Photon doesn't support a server-side country filter on the public
        # instance, so filter client-side instead.
        if props.get("countrycode") != "ZW":
            continue
        osm_value = (props.get("osm_value") or "").lower()
        if osm_value not in {"city", "town", "village", "municipality"}:
            continue
        city_name = (
            props.get("city")
            or props.get("town")
            or props.get("village")
            or props.get("name")
            or "Unknown location"
        )
        province = props.get("state")
        try:
            # GeoJSON coordinates are [lon, lat], not [lat, lon].
            lng, lat = feature["geometry"]["coordinates"]
        except (KeyError, ValueError, TypeError):
            continue
        results.append({"name": city_name, "province": province, "lat": lat, "lng": lng})

    return jsonify(results)

