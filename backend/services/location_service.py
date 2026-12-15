"""Verified location resolution without ever fabricating coordinates."""

from backend.models import Device, LoginChallenge


def build_google_maps_url(latitude: float, longitude: float) -> str:
    """Format exact Google Maps link from verified latitude and longitude."""
    return f"https://www.google.com/maps?q={latitude:.6f},{longitude:.6f}"


def is_valid_coordinates(lat: float | None, lon: float | None) -> bool:
    """Validate geographic latitude (-90..90) and longitude (-180..180)."""
    if lat is None or lon is None:
        return False
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0


def resolve_incident_location(device: Device, challenge: LoginChallenge | None) -> dict:
    """
    Resolve verified location in strict priority order:
      1. Explicit browser geolocation captured during the active scan challenge.
      2. Admin-configured fixed locker installation coordinates.
      3. Honest UNAVAILABLE status (never invent coordinates).
    """
    if challenge and is_valid_coordinates(
        challenge.browser_latitude, challenge.browser_longitude
    ):
        lat = float(challenge.browser_latitude)
        lon = float(challenge.browser_longitude)
        return {
            "latitude": lat,
            "longitude": lon,
            "location_source": "BROWSER_GPS",
            "location_timestamp": challenge.browser_location_ts or challenge.created_at,
            "maps_url": build_google_maps_url(lat, lon),
        }

    if is_valid_coordinates(device.site_latitude, device.site_longitude):
        lat = float(device.site_latitude)
        lon = float(device.site_longitude)
        return {
            "latitude": lat,
            "longitude": lon,
            "location_source": "FIXED_SITE_CONFIG",
            "location_timestamp": device.site_location_updated_at or device.created_at,
            "maps_url": build_google_maps_url(lat, lon),
        }

    return {
        "latitude": None,
        "longitude": None,
        "location_source": "UNAVAILABLE",
        "location_timestamp": "",
        "maps_url": "",
    }

