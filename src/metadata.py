"""Metadata extraction and subfolder resolution."""

import io
import logging
import ssl
import threading
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Optional

import certifi
from geopy.geocoders import Nominatim
from PIL import Image
from PIL.ExifTags import GPSTAGS, TAGS

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Geolocator — built once, shared across threads
# ---------------------------------------------------------------------------

_ssl_ctx = ssl.create_default_context(cafile=certifi.where())
_geolocator = Nominatim(user_agent="icloud-archiver/1.0", ssl_context=_ssl_ctx)

# ---------------------------------------------------------------------------
# Rate-limit state — serialises all geocode network calls across threads
# ---------------------------------------------------------------------------

# Nominatim allows max 1 request/second. The lock guarantees that even with
# multiple parallel download threads, geocode calls are queued and go out
# one at a time with the required gap between them.
_GEOCODE_MIN_INTERVAL = 1.1  # slightly over 1 s for safety
_geocode_lock = threading.Lock()
_last_geocode_call: float = 0.0


def get_subfolder(
    photo_data: bytes,
    filename: str,
    folder_mode: str,
    taken_at: Optional[datetime],
) -> str:
    """Return a relative subfolder path for this photo.

    folder_mode options:
      "event"  — GPS reverse-geocode → "YYYY/City, Country" (falls back to "YYYY/YYYY-MM")
      "month"  — always "YYYY/YYYY-MM"
      "day"    — always "YYYY/YYYY-MM-DD"
    """
    date, location = _extract_exif_metadata(photo_data, filename)

    if date is None:
        date = taken_at or datetime.now()

    year = date.strftime("%Y")

    if folder_mode == "event":
        if location:
            safe = _safe_name(location)
            return f"{year}/{safe}"
        # No GPS — fall back to month
        return f"{year}/{date.strftime('%Y-%m')}"

    if folder_mode == "day":
        return f"{year}/{date.strftime('%Y-%m-%d')}"

    # month (default)
    return f"{year}/{date.strftime('%Y-%m')}"


# ---------------------------------------------------------------------------
# EXIF extraction
# ---------------------------------------------------------------------------


def _extract_exif_metadata(
    data: bytes, filename: str
) -> tuple[Optional[datetime], Optional[str]]:
    """Extract (DateTimeOriginal, location_name) from EXIF.

    location_name comes from GPS reverse geocoding: "City, Country".
    Returns (None, None) on any failure.
    """
    if Path(filename).suffix.lower() in {".mp4", ".mov", ".m4v"}:
        return None, None

    try:
        img = Image.open(io.BytesIO(data))
        raw_exif = img._getexif()  # type: ignore[attr-defined]
        if not raw_exif:
            return None, None
    except Exception as exc:
        logger.debug("Could not read EXIF from %s: %s", filename, exc)
        return None, None

    exif: dict = {TAGS.get(k, k): v for k, v in raw_exif.items()}

    # --- Date ---
    date: Optional[datetime] = None
    for date_tag in ("DateTimeOriginal", "DateTimeDigitized", "DateTime"):
        raw = exif.get(date_tag)
        if raw:
            try:
                date = datetime.strptime(str(raw), "%Y:%m:%d %H:%M:%S")
                break
            except ValueError:
                pass

    # --- GPS → location name ---
    location: Optional[str] = None
    gps_raw = exif.get("GPSInfo")
    if gps_raw and isinstance(gps_raw, dict):
        gps = {GPSTAGS.get(k, k): v for k, v in gps_raw.items()}
        coords = _gps_to_decimal(gps)
        if coords:
            # Round to ~1 km before hitting the cache so nearby photos share entries
            lat = round(coords[0], 2)
            lon = round(coords[1], 2)
            location = _reverse_geocode(lat, lon)

    return date, location


def _gps_to_decimal(gps: dict) -> Optional[tuple[float, float]]:
    """Convert raw EXIF GPSInfo dict to (lat, lon) decimal degrees."""
    try:
        lat_raw = gps.get("GPSLatitude")
        lat_ref = gps.get("GPSLatitudeRef", "N")
        lon_raw = gps.get("GPSLongitude")
        lon_ref = gps.get("GPSLongitudeRef", "E")

        if not lat_raw or not lon_raw:
            return None

        lat = _dms_to_decimal(lat_raw)
        lon = _dms_to_decimal(lon_raw)

        if lat_ref == "S":
            lat = -lat
        if lon_ref == "W":
            lon = -lon

        return lat, lon
    except Exception as exc:
        logger.debug("GPS conversion failed: %s", exc)
        return None


def _dms_to_decimal(dms) -> float:
    """Convert degrees/minutes/seconds (IFDRational or numeric tuples) to decimal."""
    d, m, s = dms
    return float(d) + float(m) / 60 + float(s) / 3600


# ---------------------------------------------------------------------------
# Reverse geocoding — cached + serialised
# ---------------------------------------------------------------------------


@lru_cache(maxsize=512)
def _reverse_geocode(lat: float, lon: float) -> Optional[str]:
    """Return "City, Country" for (lat, lon), or None on failure.

    The LRU cache means identical rounded coords never make a second network
    call. The actual HTTP request goes through _do_geocode which holds the
    rate-limit lock, so parallel threads queue up rather than firing at once.
    """
    return _do_geocode(lat, lon)


def _do_geocode(lat: float, lon: float) -> Optional[str]:
    """Serialised, rate-limited Nominatim call.

    The HTTP request runs *inside* the lock so the next thread cannot start
    its own request until the current one has fully completed and the
    minimum interval has been recorded.
    """
    global _last_geocode_call

    with _geocode_lock:
        # Wait for the minimum gap since the last request.
        elapsed = time.monotonic() - _last_geocode_call
        if elapsed < _GEOCODE_MIN_INTERVAL:
            time.sleep(_GEOCODE_MIN_INTERVAL - elapsed)

        # Record the timestamp and make the HTTP call while still holding
        # the lock — this is what prevents concurrent requests.
        _last_geocode_call = time.monotonic()
        try:
            result = _geolocator.reverse((lat, lon), language="en", timeout=10)
        except Exception as exc:
            logger.debug("Reverse geocode failed for (%.4f, %.4f): %s", lat, lon, exc)
            return None

    # Parse the result outside the lock — pure CPU work, no need to block others.
    if not result:
        return None

    addr = result.raw.get("address", {})
    city = (
        addr.get("city")
        or addr.get("town")
        or addr.get("village")
        or addr.get("municipality")
        or addr.get("county")
    )
    country = addr.get("country")

    if city and country:
        return f"{city}, {country}"
    return city or country or None


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def _safe_name(name: str) -> str:
    """Strip characters that are unsafe in directory names on any OS.

    Forbidden on Windows: \\ / : * ? " < > |
    Forbidden on macOS/Linux: /
    Also strips leading/trailing dots and spaces (Windows device-name edge cases).
    """
    forbidden = set('\\/:*?"<>|')
    sanitised = "".join("_" if c in forbidden or ord(c) < 32 else c for c in name)
    return sanitised[:60].strip(". ") or "unknown"
