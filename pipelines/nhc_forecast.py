"""
Pipeline 1: NHC Forecast Ingestion
Fetches the active NHC tropical cyclone advisory and outputs a StormForecast CSV row.
"""

import csv
import io
import json
import re
import sys
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from io import StringIO
from typing import Optional

import requests
from shapely.geometry import Point, Polygon, shape

# ── Parish definitions ────────────────────────────────────────────────────────
# Bounding box approximations (minLon, minLat, maxLon, maxLat).
# Replace with real GeoShape polygons in Foundry.
PARISHES = {
    "Orleans":     {"bbox": (-90.14, 29.86, -89.93, 30.07), "fips": "22071"},
    "Jefferson":   {"bbox": (-90.50, 29.65, -90.01, 29.97), "fips": "22051"},
    "StBernard":   {"bbox": (-89.93, 29.75, -89.52, 30.00), "fips": "22087"},
    "Plaquemines": {"bbox": (-90.00, 28.90, -89.52, 29.87), "fips": "22075"},
    "StTammany":   {"bbox": (-90.10, 30.20, -89.52, 30.60), "fips": "22103"},
}

# NHC's documented active-storm status feed. One object per active cyclone in
# the Atlantic and eastern/central Pacific; {"activeStorms": []} when quiet.
# Reference: https://www.nhc.noaa.gov/productexamples/NHC_Tropical_Cyclone_Status_JSON_File_Reference.pdf
NHC_ACTIVE_URL = "https://www.nhc.noaa.gov/CurrentStorms.json"
REQUEST_TIMEOUT = 15  # seconds

KNOTS_TO_MPH = 1.15078

# Centre of the five-parish metro, used to pick the most relevant storm when
# more than one Atlantic system is active.
METRO_CENTER = (-89.95, 29.95)  # (lon, lat)

# Surge probability thresholds
CATEGORY_THRESHOLDS = {
    "HIGH":    0.60,
    "MEDIUM":  0.40,
    "LOW":     0.20,
    "MINIMAL": 0.00,
}

CSV_COLUMNS = [
    "forecastId", "issuedAt", "stormName", "hoursToLandfall",
    "trackLandfallParishId", "maxWindsMph",
    "surgeProb_Orleans", "surgeProb_Jefferson", "surgeProb_StBernard",
    "surgeProb_Plaquemines", "surgeProb_StTammany",
    "nhcForecastUrl",
]


# ── Parish geometry helpers ───────────────────────────────────────────────────

def _parish_polygon(name: str) -> Polygon:
    minLon, minLat, maxLon, maxLat = PARISHES[name]["bbox"]
    return Polygon([
        (minLon, minLat), (maxLon, minLat),
        (maxLon, maxLat), (minLon, maxLat),
        (minLon, minLat),
    ])


def _parish_centroid(name: str) -> Point:
    return _parish_polygon(name).centroid


# ── Surge probability calculation ─────────────────────────────────────────────

def compute_surge_probabilities(cone_geojson: dict) -> dict[str, float]:
    """
    Intersects each parish with the NHC cone polygon and returns a
    probability value (0.0–1.0) per parish.

    The NHC cone GeoJSON contains nested probability contours encoded as
    separate features with a 'probability' property (e.g. 5, 10, 20, 40, 60).
    We find the highest contour whose polygon contains each parish centroid.

    If the GeoJSON has no probability contours, falls back to a binary
    containment check against the outer cone (probability = 0.5 if inside,
    0.0 if outside).
    """
    features = cone_geojson.get("features", [])

    # Build list of (probability_float, shapely_shape) sorted descending
    prob_contours: list[tuple[float, object]] = []
    for feat in features:
        props = feat.get("properties") or {}
        raw = props.get("probability") or props.get("PROBABILITY") or props.get("prob")
        geom = feat.get("geometry")
        if raw is not None and geom:
            try:
                prob_contours.append((float(raw) / 100.0, shape(geom)))
            except (ValueError, TypeError, AttributeError):
                continue

    prob_contours.sort(key=lambda x: x[0], reverse=True)

    # Outer cone fallback — only use features that have NO probability field.
    # Features with a probability field (even if malformed) are probability
    # contours and must not be double-counted as structural outer bounds.
    outer_cone = None
    for feat in features:
        props = feat.get("properties") or {}
        has_prob_field = any(k in props for k in ("probability", "PROBABILITY", "prob"))
        if has_prob_field:
            continue
        geom = feat.get("geometry")
        if geom and geom.get("type") in ("Polygon", "MultiPolygon"):
            try:
                outer_cone = shape(geom)
                break
            except Exception:
                continue

    results: dict[str, float] = {}
    for parish_name in PARISHES:
        centroid = _parish_centroid(parish_name)

        if prob_contours:
            # Highest contour that contains this centroid
            assigned = 0.0
            for prob, geom in prob_contours:
                try:
                    if geom.contains(centroid):
                        assigned = prob
                        break
                except Exception:
                    continue
            results[parish_name] = assigned
        elif outer_cone is not None:
            try:
                results[parish_name] = 0.5 if outer_cone.contains(centroid) else 0.0
            except Exception:
                results[parish_name] = 0.0
        else:
            results[parish_name] = 0.0

    return results


def probability_to_category(prob: float) -> str:
    if prob >= CATEGORY_THRESHOLDS["HIGH"]:
        return "HIGH"
    if prob >= CATEGORY_THRESHOLDS["MEDIUM"]:
        return "MEDIUM"
    if prob >= CATEGORY_THRESHOLDS["LOW"]:
        return "LOW"
    return "MINIMAL"


# ── Landfall helpers ──────────────────────────────────────────────────────────

def hours_to_landfall(landfall_iso: str, issued_at: datetime) -> int:
    """Returns hours from issued_at to the projected landfall timestamp."""
    landfall_dt = datetime.fromisoformat(landfall_iso.replace("Z", "+00:00"))
    if landfall_dt.tzinfo is None:
        landfall_dt = landfall_dt.replace(tzinfo=timezone.utc)
    issued_utc = issued_at.replace(tzinfo=timezone.utc) if issued_at.tzinfo is None else issued_at
    delta = landfall_dt - issued_utc
    return max(0, int(delta.total_seconds() / 3600))


def nearest_parish(lon: float, lat: float) -> str:
    """Returns the parish name whose centroid is closest to (lon, lat)."""
    point = Point(lon, lat)
    return min(
        PARISHES.keys(),
        key=lambda p: _parish_centroid(p).distance(point),
    )


# ── NHC API fetch ─────────────────────────────────────────────────────────────

def _num(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _storm_lon_lat(storm: dict) -> Optional[tuple[float, float]]:
    """Reads the storm centre. The feed gives numeric fields and 'N'/'W' strings."""
    lat = _num(storm.get("latitudeNumeric", storm.get("latitude_numeric")))
    lon = _num(storm.get("longitudeNumeric", storm.get("longitude_numeric")))
    if lat is None or lon is None:
        try:
            lat_s, lon_s = str(storm["latitude"]), str(storm["longitude"])
            lat = float(lat_s[:-1]) * (-1 if lat_s.endswith("S") else 1)
            lon = float(lon_s[:-1]) * (-1 if lon_s.endswith("W") else 1)
        except (KeyError, ValueError, IndexError):
            return None
    return (lon, lat)


def select_storm(active_storms: list[dict]) -> Optional[dict]:
    """
    Picks the Atlantic-basin storm closest to the New Orleans metro.
    Eastern/central Pacific storms (binNumber 'EP…'/'CP…') are ignored.
    """
    atlantic = [
        s for s in active_storms
        if str(s.get("binNumber", "")).upper().startswith("AT")
        or str(s.get("id", "")).lower().startswith("al")
    ]
    if not atlantic:
        return None

    def distance(storm: dict) -> float:
        pos = _storm_lon_lat(storm)
        if pos is None:
            return float("inf")
        return Point(pos).distance(Point(METRO_CENTER))

    return min(atlantic, key=distance)


def normalize_storm(storm: dict) -> dict:
    """
    Maps one CurrentStorms.json storm object onto the fields run_pipeline uses.
    Intensity in the feed is in knots; LEVEE stores mph.
    """
    public_adv = storm.get("publicAdvisory") or {}
    cone       = storm.get("trackCone") or {}
    knots      = _num(storm.get("intensity")) or 0.0
    return {
        "name":           storm.get("name") or "Unknown",
        "id":             storm.get("id") or "",
        "advisoryNumber": public_adv.get("advNum") or cone.get("advNum") or "",
        "issuedAt":       public_adv.get("issuance") or storm.get("lastUpdate") or "",
        "maxWindsMph":    int(round(knots * KNOTS_TO_MPH)),
        "url":            public_adv.get("url") or NHC_ACTIVE_URL,
        "coneKmzUrl":     cone.get("kmzFile") or "",
        "forecastAdvisoryUrl": (storm.get("forecastAdvisory") or {}).get("url") or "",
    }


def fetch_active_storm() -> Optional[dict]:
    """
    Reads NHC's CurrentStorms.json and returns the normalized record for the
    Atlantic storm nearest the metro, or None when no Atlantic storm is active.
    Raises NHCFetchError on network or parse failure.
    """
    try:
        resp = requests.get(NHC_ACTIVE_URL, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.exceptions.Timeout:
        raise NHCFetchError(
            f"NHC status feed timed out after {REQUEST_TIMEOUT}s. "
            "Check network connectivity or retry in 60 seconds."
        )
    except requests.exceptions.RequestException as exc:
        raise NHCFetchError(f"NHC status feed request failed: {exc}")

    try:
        data = resp.json()
    except json.JSONDecodeError as exc:
        raise NHCFetchError(f"NHC status feed returned non-JSON response: {exc}")

    if not isinstance(data, dict) or "activeStorms" not in data:
        raise NHCFetchError("NHC status feed is missing the 'activeStorms' list.")

    storm = select_storm(data.get("activeStorms") or [])
    return normalize_storm(storm) if storm else None


def parse_cone_kmz(kmz_bytes: bytes) -> dict:
    """
    Converts NHC's track-cone KMZ into a GeoJSON FeatureCollection of polygons.
    The cone carries no probability contours, so its features have no
    'probability' property and compute_surge_probabilities treats them as the
    outer cone (inside = 0.5, outside = 0.0).
    """
    try:
        with zipfile.ZipFile(io.BytesIO(kmz_bytes)) as zf:
            kml_name = next(n for n in zf.namelist() if n.lower().endswith(".kml"))
            root = ET.fromstring(zf.read(kml_name))
    except (zipfile.BadZipFile, StopIteration, ET.ParseError) as exc:
        raise NHCFetchError(f"NHC cone KMZ could not be read: {exc}")

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def ring(el) -> list[list[float]]:
        coords = []
        for chunk in (el.text or "").split():
            parts = chunk.split(",")
            if len(parts) >= 2:
                coords.append([float(parts[0]), float(parts[1])])
        return coords

    features = []
    for poly in (e for e in root.iter() if local(e.tag) == "Polygon"):
        outer, holes = None, []
        for boundary in poly:
            coords_el = next((e for e in boundary.iter() if local(e.tag) == "coordinates"), None)
            if coords_el is None:
                continue
            if local(boundary.tag) == "outerBoundaryIs":
                outer = ring(coords_el)
            elif local(boundary.tag) == "innerBoundaryIs":
                holes.append(ring(coords_el))
        if outer and len(outer) >= 4:
            features.append({
                "type": "Feature",
                "properties": {"source": "NHC trackCone KMZ"},
                "geometry": {"type": "Polygon", "coordinates": [outer] + holes},
            })

    return {"type": "FeatureCollection", "features": features}


def fetch_cone_geojson(storm_id: str, advisory_number: str, kmz_url: str = "") -> dict:
    """
    Downloads the forecast cone for a storm and returns it as GeoJSON.
    NHC publishes the cone as KMZ/shapefile (not GeoJSON); the KMZ link comes
    from the storm's 'trackCone.kmzFile' field in CurrentStorms.json.
    """
    if not kmz_url:
        raise NHCFetchError(
            f"No cone KMZ link for {storm_id or 'storm'} advisory {advisory_number or '?'}."
        )
    try:
        resp = requests.get(kmz_url, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.exceptions.Timeout:
        raise NHCFetchError(
            f"NHC cone KMZ timed out after {REQUEST_TIMEOUT}s — retry in 60 seconds."
        )
    except requests.exceptions.RequestException as exc:
        raise NHCFetchError(f"NHC cone KMZ fetch failed: {exc}")
    return parse_cone_kmz(resp.content)


# ── Forecast advisory (TCM) parsing → landfall estimate ───────────────────────
# The cone carries no landfall marker, but every NHC forecast advisory lists the
# forecast centre position for each valid time, flagging points over land with
# "...INLAND". Format checked against Katrina advisory 16 (27 Aug 2005).

_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}

_ISSUE_RE = re.compile(r"\b(\d{4})Z\s+[A-Z]{3}\s+([A-Z]{3})\s+(\d{1,2})\s+(\d{4})\b")
_CURRENT_RE = re.compile(
    r"CENTER LOCATED NEAR\s+(\d+(?:\.\d+)?)([NS])\s+(\d+(?:\.\d+)?)([EW])\s+AT\s+(\d{2})/(\d{4})Z")
_POINT_RE = re.compile(
    r"(FORECAST|OUTLOOK) VALID\s+(\d{2})/(\d{4})Z\s+(\d+(?:\.\d+)?)([NS])\s+(\d+(?:\.\d+)?)([EW])([^\n]*)"
    r"(?:\s*\n\s*MAX WIND\s+(\d+)\s*KT)?")


def _signed(value: str, hemi: str) -> float:
    return float(value) * (-1 if hemi in ("S", "W") else 1)


def _valid_time(issued: datetime, day: int, hhmm: str) -> datetime:
    """Builds a datetime from a DD/HHMMZ stamp, rolling into the next month."""
    hour, minute = int(hhmm[:2]), int(hhmm[2:])
    year, month = issued.year, issued.month
    if day < issued.day - 7:  # e.g. issued AUG 31, valid 01/0600Z = SEP 1
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def parse_forecast_advisory(text: str) -> dict:
    """
    Parses an NHC forecast/advisory (TCM) into
    {"issuedAt": datetime, "points": [{"validAt", "lon", "lat", "maxWindKt", "inland", "kind"}]}.
    The current position is the first point. Raises NHCFetchError if unreadable.
    """
    issue = _ISSUE_RE.search(text or "")
    if not issue or issue.group(2) not in _MONTHS:
        raise NHCFetchError("Forecast advisory has no recognisable issue time.")
    hhmm, mon, day, year = issue.groups()
    issued = datetime(int(year), _MONTHS[mon], int(day), int(hhmm[:2]), int(hhmm[2:]),
                      tzinfo=timezone.utc)

    points: list[dict] = []
    cur = _CURRENT_RE.search(text)
    if cur:
        points.append({
            "validAt": _valid_time(issued, int(cur.group(5)), cur.group(6)),
            "lat": _signed(cur.group(1), cur.group(2)),
            "lon": _signed(cur.group(3), cur.group(4)),
            "maxWindKt": None, "inland": False, "kind": "CURRENT",
        })
    for m in _POINT_RE.finditer(text):
        kind, day_s, hhmm_s, lat, ns, lon, ew, tail, wind = m.groups()
        points.append({
            "validAt": _valid_time(issued, int(day_s), hhmm_s),
            "lat": _signed(lat, ns),
            "lon": _signed(lon, ew),
            "maxWindKt": int(wind) if wind else None,
            "inland": "INLAND" in tail.upper(),
            "kind": kind,
        })
    if len(points) < 2:
        raise NHCFetchError("Forecast advisory has fewer than two track points.")
    return {"issuedAt": issued, "points": points}


def estimate_landfall(advisory: dict, steps_per_segment: int = 60) -> tuple[str, int]:
    """
    Walks the forecast track (linear between points) and returns the first
    metro parish whose box the track enters, with whole hours from issuance.
    Returns ("", -1) when the forecast track never enters the metro.
    """
    pts = advisory["points"]
    issued = advisory["issuedAt"]
    for a, b in zip(pts, pts[1:]):
        for i in range(steps_per_segment + 1):
            f = i / steps_per_segment
            lon = a["lon"] + (b["lon"] - a["lon"]) * f
            lat = a["lat"] + (b["lat"] - a["lat"]) * f
            for name, cfg in PARISHES.items():
                minLon, minLat, maxLon, maxLat = cfg["bbox"]
                if minLon <= lon <= maxLon and minLat <= lat <= maxLat:
                    when = a["validAt"] + (b["validAt"] - a["validAt"]) * f
                    return name, max(0, int((when - issued).total_seconds() // 3600))
    return "", -1


def fetch_forecast_advisory(url: str) -> str:
    """Downloads the forecast advisory text named in CurrentStorms.json."""
    if not url:
        raise NHCFetchError("No forecast advisory link for this storm.")
    try:
        resp = requests.get(url, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.exceptions.RequestException as exc:
        raise NHCFetchError(f"NHC forecast advisory fetch failed: {exc}")
    return resp.text


# ── Baseline row ──────────────────────────────────────────────────────────────

def build_baseline_row(issued_at: datetime) -> dict:
    """Returned when no active storm is present."""
    return {
        "forecastId":            str(uuid.uuid4()),
        "issuedAt":              issued_at.isoformat(),
        "stormName":             "No Active Storm",
        "hoursToLandfall":       -1,
        "trackLandfallParishId": "",
        "maxWindsMph":           0,
        "surgeProb_Orleans":     0.0,
        "surgeProb_Jefferson":   0.0,
        "surgeProb_StBernard":   0.0,
        "surgeProb_Plaquemines": 0.0,
        "surgeProb_StTammany":   0.0,
        "nhcForecastUrl":        "",
    }


# ── Main pipeline function ────────────────────────────────────────────────────

def run_pipeline(out: StringIO = None) -> dict:
    """
    Executes the full NHC ingestion pipeline.

    Returns the output row as a dict and writes a CSV row to `out` if provided.
    Raises NHCFetchError for unrecoverable API failures.
    """
    now = datetime.now(timezone.utc)

    # 1. Fetch active storm
    try:
        product = fetch_active_storm()
    except NHCFetchError:
        raise

    if product is None:
        row = build_baseline_row(now)
        _write_csv(row, out)
        return row

    # 2. Extract top-level fields from the advisory product
    storm_name       = product.get("name") or product.get("stormName") or "Unknown"
    storm_id         = product.get("id") or product.get("stormId") or ""
    advisory_number  = str(product.get("advisoryNumber") or product.get("number") or "1")
    issued_str       = product.get("issuedAt") or product.get("issueTime") or now.isoformat()
    max_winds        = int(product.get("maxWindsMph") or product.get("maxSustainedWind") or 0)
    forecast_url     = product.get("url") or product.get("forecastUrl") or NHC_ACTIVE_URL

    try:
        issued_at = datetime.fromisoformat(issued_str.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        issued_at = now

    # 3. Fetch cone GeoJSON
    try:
        cone_geojson = fetch_cone_geojson(
            storm_id, advisory_number, product.get("coneKmzUrl", "")
        )
    except NHCFetchError as exc:
        # Degraded mode: record what we have, zero out surge probabilities
        print(f"WARNING: Could not fetch cone GeoJSON: {exc}", file=sys.stderr)
        cone_geojson = {"features": []}

    # Validate basic GeoJSON structure
    if not isinstance(cone_geojson, dict) or "features" not in cone_geojson:
        print("WARNING: Malformed cone GeoJSON — surge probabilities set to 0.", file=sys.stderr)
        cone_geojson = {"features": []}

    # 4. Compute surge probabilities
    surge_probs = compute_surge_probabilities(cone_geojson)

    # 5. Determine landfall parish from forecast track points
    landfall_parish = ""
    landfall_hours  = -1
    for feat in cone_geojson.get("features", []):
        props = feat.get("properties") or {}
        geom  = feat.get("geometry") or {}
        # Look for a track point marked as landfall
        if geom.get("type") == "Point" and (
            props.get("type") == "LANDFALL"
            or props.get("isLandfall")
            or "landfall" in str(props.get("label", "")).lower()
        ):
            coords = geom.get("coordinates", [])
            if len(coords) >= 2:
                landfall_parish = nearest_parish(coords[0], coords[1])
            landfall_time_str = props.get("validTime") or props.get("dtg") or ""
            if landfall_time_str:
                try:
                    landfall_hours = hours_to_landfall(landfall_time_str, issued_at)
                except (ValueError, TypeError):
                    pass
            break

    # 5b. The official cone has no landfall marker: read the forecast track
    #     from the forecast advisory instead.
    if not landfall_parish and product.get("forecastAdvisoryUrl"):
        try:
            advisory = parse_forecast_advisory(
                fetch_forecast_advisory(product["forecastAdvisoryUrl"])
            )
            landfall_parish, landfall_hours = estimate_landfall(advisory)
        except NHCFetchError as exc:
            print(f"WARNING: Could not read forecast track: {exc}", file=sys.stderr)

    # 6. Assemble output row
    row = {
        "forecastId":            str(uuid.uuid4()),
        "issuedAt":              issued_at.isoformat(),
        "stormName":             storm_name,
        "hoursToLandfall":       landfall_hours,
        "trackLandfallParishId": landfall_parish,
        "maxWindsMph":           max_winds,
        "surgeProb_Orleans":     surge_probs.get("Orleans", 0.0),
        "surgeProb_Jefferson":   surge_probs.get("Jefferson", 0.0),
        "surgeProb_StBernard":   surge_probs.get("StBernard", 0.0),
        "surgeProb_Plaquemines": surge_probs.get("Plaquemines", 0.0),
        "surgeProb_StTammany":   surge_probs.get("StTammany", 0.0),
        "nhcForecastUrl":        forecast_url,
    }

    _write_csv(row, out)
    return row


def _write_csv(row: dict, out: Optional[StringIO]) -> None:
    if out is None:
        out = sys.stdout
    writer = csv.DictWriter(out, fieldnames=CSV_COLUMNS, lineterminator="\n")
    if hasattr(out, "tell") and out.tell() == 0:
        writer.writeheader()
    writer.writerow(row)


# ── Custom exception ──────────────────────────────────────────────────────────

class NHCFetchError(Exception):
    """Raised when the NHC API cannot be reached or returns unusable data."""


# ── CLI entrypoint ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    try:
        result = run_pipeline()
        print(f"Pipeline completed. Storm: {result['stormName']}", file=sys.stderr)
    except NHCFetchError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
