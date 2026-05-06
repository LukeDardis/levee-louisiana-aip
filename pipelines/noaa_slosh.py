"""
Pipeline 4: NOAA SLOSH Surge Forecast
Estimates maximum storm surge per parish using SLOSH lookup tables calibrated
to the NHC storm category and track. Uses NOAA CO-OPS real-time water levels
as a current-conditions baseline.
"""

import csv
import math
import sys
from io import StringIO
from typing import Optional

import requests

# ── Configuration ─────────────────────────────────────────────────────────────

COOPS_API_URL   = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
COOPS_STATION   = "8761927"  # New Orleans (IHNC) — primary baseline station
REQUEST_TIMEOUT = 15

PARISHES: dict[str, dict] = {
    "Orleans":     {"fips": "22071"},
    "Jefferson":   {"fips": "22051"},
    "StBernard":   {"fips": "22087"},
    "Plaquemines": {"fips": "22075"},
    "StTammany":   {"fips": "22103"},
}

# Bbox-derived centroids (lon, lat) for distance-to-track calculation
PARISH_CENTROIDS: dict[str, tuple[float, float]] = {
    "Orleans":     (-90.035, 29.965),
    "Jefferson":   (-90.255, 29.810),
    "StBernard":   (-89.725, 29.875),
    "Plaquemines": (-89.760, 29.385),
    "StTammany":   (-89.810, 30.400),
}

# ── SLOSH lookup table ────────────────────────────────────────────────────────
# Cat 1 direct-hit maximum surge in feet per parish (IPET / SLOSH MOM envelope,
# rounded to operationally useful whole-foot values).
SLOSH_CAT1_BASE: dict[str, float] = {
    "Orleans":     8.0,
    "Jefferson":   6.0,
    "StBernard":   10.0,
    "Plaquemines": 14.0,
    "StTammany":   4.0,
}

# Multipliers relative to Cat 1 (Cat 3 = Katrina baseline: ×1.6)
STORM_MULTIPLIERS: dict[int, float] = {
    1: 1.0,
    2: 1.3,
    3: 1.6,
    4: 2.0,
    5: 2.5,
}

INDIRECT_HIT_MULTIPLIER     = 0.4   # track > 50 miles from parish centroid
INDIRECT_HIT_DISTANCE_MILES = 50.0
DEGREES_TO_MILES             = 69.0  # approximate at 30°N

# Surge category thresholds in feet (lower bound inclusive)
SURGE_CATEGORY_BREAKPOINTS: list[tuple[float, str]] = [
    (14.0, "CATASTROPHIC"),
    (8.0,  "MAJOR"),
    (3.0,  "MODERATE"),
    (0.0,  "MINIMAL"),
]

SURGE_FORECAST_CSV_COLUMNS = [
    "parishId", "parishName", "maxSurgeFt", "surgeCategory",
    "stormCategory", "forecastId", "isDirectHit",
    "distanceToTrackMiles", "baselineWaterLevelFt",
]


# ── NOAA CO-OPS baseline fetch ────────────────────────────────────────────────

def fetch_baseline_water_level() -> float:
    """
    Returns the most recent observed water level (ft NAVD88) at the New Orleans
    IHNC gauge (station 8761927). Returns 0.0 on any API failure so that the
    SLOSH surge estimate is still produced.
    """
    params = {
        "station":   COOPS_STATION,
        "product":   "water_level",
        "datum":     "NAVD",
        "time_zone": "gmt",
        "units":     "english",
        "format":    "json",
        "range":     "1",  # last 1 hour of observations
    }
    try:
        resp = requests.get(COOPS_API_URL, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
    except requests.exceptions.Timeout:
        print(
            f"WARNING: NOAA CO-OPS timed out after {REQUEST_TIMEOUT}s — "
            "baseline water level set to 0.0 ft.",
            file=sys.stderr,
        )
        return 0.0
    except Exception as exc:
        print(f"WARNING: NOAA CO-OPS fetch failed ({exc}) — baseline set to 0.0 ft.",
              file=sys.stderr)
        return 0.0

    # Check for API-level error response
    if "error" in payload:
        print(
            f"WARNING: NOAA CO-OPS returned error: {payload['error'].get('message','')} "
            "— baseline set to 0.0 ft.",
            file=sys.stderr,
        )
        return 0.0

    readings = payload.get("data", [])
    if not readings:
        print("WARNING: NOAA CO-OPS returned empty data — baseline set to 0.0 ft.",
              file=sys.stderr)
        return 0.0

    try:
        return float(readings[-1]["v"])
    except (KeyError, ValueError, TypeError):
        print("WARNING: NOAA CO-OPS value unparseable — baseline set to 0.0 ft.",
              file=sys.stderr)
        return 0.0


# ── SLOSH calculation ─────────────────────────────────────────────────────────

def distance_to_track_miles(parish: str, landfall_lon: float, landfall_lat: float) -> float:
    """
    Great-circle approximation: Euclidean distance in decimal degrees × 69 mi/deg.
    Sufficient precision for direct-vs-indirect classification at the 50-mile threshold.
    """
    cent_lon, cent_lat = PARISH_CENTROIDS[parish]
    deg = math.sqrt((cent_lon - landfall_lon) ** 2 + (cent_lat - landfall_lat) ** 2)
    return round(deg * DEGREES_TO_MILES, 1)


def estimate_surge_ft(
    parish: str,
    storm_category: int,
    landfall_lon: float,
    landfall_lat: float,
) -> tuple[float, bool, float]:
    """
    Returns (maxSurgeFt, isDirectHit, distanceMiles) for a single parish.
    Clamps storm_category to the valid range [1, 5].
    """
    category = max(1, min(5, storm_category))
    base      = SLOSH_CAT1_BASE[parish]
    multiplier = STORM_MULTIPLIERS[category]
    dist_miles = distance_to_track_miles(parish, landfall_lon, landfall_lat)

    is_direct  = dist_miles <= INDIRECT_HIT_DISTANCE_MILES
    surge = base * multiplier * (1.0 if is_direct else INDIRECT_HIT_MULTIPLIER)
    return round(surge, 2), is_direct, dist_miles


def assign_surge_category(surge_ft: float) -> str:
    """Maps a surge depth in feet to the LEVEE categorical label."""
    for threshold, label in SURGE_CATEGORY_BREAKPOINTS:
        if surge_ft >= threshold:
            return label
    return "MINIMAL"


# ── Pipeline ──────────────────────────────────────────────────────────────────

def run_pipeline(
    storm_category: int,
    forecast_id: str,
    landfall_lon: float = -89.6,
    landfall_lat: float = 29.6,
    out=None,
) -> list[dict]:
    """
    Full pipeline: fetch CO-OPS baseline → apply SLOSH lookup → write CSV.
    Returns list of parish surge forecast rows.

    storm_category: 1–5 (Saffir-Simpson)
    forecast_id:    FK to the StormForecast that drove this run
    landfall_lon/lat: NHC projected landfall point
    """
    baseline_ft = fetch_baseline_water_level()

    rows = []
    for parish, config in PARISHES.items():
        surge_ft, is_direct, dist_miles = estimate_surge_ft(
            parish, storm_category, landfall_lon, landfall_lat
        )
        rows.append({
            "parishId":              config["fips"],
            "parishName":            parish,
            "maxSurgeFt":            surge_ft,
            "surgeCategory":         assign_surge_category(surge_ft),
            "stormCategory":         storm_category,
            "forecastId":            forecast_id,
            "isDirectHit":           is_direct,
            "distanceToTrackMiles":  dist_miles,
            "baselineWaterLevelFt":  baseline_ft,
        })

    _write_csv(rows, out)
    return rows


def _write_csv(rows: list[dict], out=None) -> None:
    if out is None:
        out = sys.stdout
    writer = csv.DictWriter(
        out, fieldnames=SURGE_FORECAST_CSV_COLUMNS, lineterminator="\n"
    )
    if hasattr(out, "tell") and out.tell() == 0:
        writer.writeheader()
    for row in rows:
        writer.writerow(row)


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="LEVEE NOAA SLOSH surge forecast pipeline")
    parser.add_argument("--category",     type=int,   required=True,        help="Storm category 1-5")
    parser.add_argument("--forecast_id",  type=str,   default="",           help="FK to StormForecast")
    parser.add_argument("--landfall_lon", type=float, default=-89.6,        help="Landfall longitude")
    parser.add_argument("--landfall_lat", type=float, default=29.6,         help="Landfall latitude")
    args = parser.parse_args()

    rows = run_pipeline(
        storm_category=args.category,
        forecast_id=args.forecast_id,
        landfall_lon=args.landfall_lon,
        landfall_lat=args.landfall_lat,
    )
    print(
        f"Pipeline completed: {len(rows)} parish surge estimates (Cat {args.category}).",
        file=sys.stderr,
    )
