"""
Pipeline 3: USACE National Levee Database Ingestion
Fetches levee segment status for the 5-parish New Orleans metro and computes
per-parish levee vulnerability scores for use in ParishRiskScore.
"""

import csv
import json
import sys
import uuid
from io import StringIO
from typing import Optional

import requests

# ── Configuration ─────────────────────────────────────────────────────────────

USACE_API_URL   = "https://levees.sec.usace.army.mil/api/v1/levees"
REQUEST_TIMEOUT = 20

METRO_BBOX = {"minLon": -90.55, "minLat": 28.85, "maxLon": -89.45, "maxLat": 30.65}

PARISHES: dict[str, dict] = {
    "Orleans":     {"bbox": (-90.14, 29.86, -89.93, 30.07), "fips": "22071"},
    "Jefferson":   {"bbox": (-90.50, 29.65, -90.01, 29.97), "fips": "22051"},
    "StBernard":   {"bbox": (-89.93, 29.75, -89.52, 30.00), "fips": "22087"},
    "Plaquemines": {"bbox": (-90.00, 28.90, -89.52, 29.87), "fips": "22075"},
    "StTammany":   {"bbox": (-90.10, 30.20, -89.52, 30.60), "fips": "22103"},
}

# Maps lowercase USACE accreditation status → LEVEE ontology enum
USACE_STATUS_MAP: dict[str, str] = {
    "accredited":               "Intact",
    "provisionally accredited": "Intact",
    "authorized":               "Intact",
    "not accredited":           "Compromised",
    "needs accreditation":      "Compromised",
    "de-accredited":            "Compromised",
    "revoked":                  "Compromised",
    "breached":                 "Breached",
    "overtopped":               "Overtopped",
}

SEGMENT_CSV_COLUMNS = [
    "segmentId", "segmentName", "systemId", "parishId",
    "designElevationFt", "status", "lastInspectionDate", "geometryJson",
]

VULNERABILITY_CSV_COLUMNS = [
    "parishId", "parishName", "leveeVulnerabilityScore",
    "totalSegments", "nonIntactSegments",
]

# ── Fallback dataset (8 key segments) ─────────────────────────────────────────
# Used when the USACE NLD API is unavailable. Coordinates are placed well
# inside each parish bounding box so map_to_parish always resolves correctly.

FALLBACK_SEGMENTS: list[dict] = [
    {
        "segmentId": "FB-001", "systemId": "7810-7810F",
        "segmentName": "Orleans IHNC East Bank Levee",
        "parishId": "Orleans", "designElevationFt": 14.0, "status": "Intact",
        "lastInspectionDate": "2023-06-01",
        "geometryJson": json.dumps({"type": "LineString",
            "coordinates": [[-90.025, 29.955], [-90.018, 29.975]]}),
    },
    {
        "segmentId": "FB-002", "systemId": "7810-7810G",
        "segmentName": "Orleans Lake Pontchartrain South Shore Levee",
        "parishId": "Orleans", "designElevationFt": 17.0, "status": "Intact",
        "lastInspectionDate": "2023-04-15",
        "geometryJson": json.dumps({"type": "LineString",
            "coordinates": [[-90.12, 30.02], [-90.00, 30.03]]}),
    },
    {
        "segmentId": "FB-003", "systemId": "7820-JEF-E",
        "segmentName": "Jefferson East Bank Levee",
        "parishId": "Jefferson", "designElevationFt": 15.0, "status": "Intact",
        "lastInspectionDate": "2023-03-10",
        "geometryJson": json.dumps({"type": "LineString",
            "coordinates": [[-90.20, 29.92], [-90.12, 29.93]]}),
    },
    {
        "segmentId": "FB-004", "systemId": "7820-JEF-W",
        "segmentName": "Jefferson West Bank Levee",
        "parishId": "Jefferson", "designElevationFt": 12.0, "status": "Intact",
        "lastInspectionDate": "2023-02-20",
        "geometryJson": json.dumps({"type": "LineString",
            "coordinates": [[-90.25, 29.76], [-90.15, 29.77]]}),
    },
    {
        # Compromised: historically damaged MRGO corridor — drives non-zero
        # vulnerability for St. Bernard in the fallback dataset.
        "segmentId": "FB-005", "systemId": "7830-STB-MRGO",
        "segmentName": "St. Bernard MRGO West Levee",
        "parishId": "StBernard", "designElevationFt": 11.5, "status": "Compromised",
        "lastInspectionDate": "2022-11-01",
        "geometryJson": json.dumps({"type": "LineString",
            "coordinates": [[-89.83, 29.86], [-89.80, 29.89]]}),
    },
    {
        "segmentId": "FB-006", "systemId": "7830-STB-LB",
        "segmentName": "St. Bernard Lake Borgne Surge Barrier",
        "parishId": "StBernard", "designElevationFt": 25.0, "status": "Intact",
        "lastInspectionDate": "2023-05-15",
        "geometryJson": json.dumps({"type": "LineString",
            "coordinates": [[-89.65, 29.84], [-89.60, 29.87]]}),
    },
    {
        "segmentId": "FB-007", "systemId": "7840-PLQ-E",
        "segmentName": "Plaquemines East Bank River Levee",
        "parishId": "Plaquemines", "designElevationFt": 18.0, "status": "Intact",
        "lastInspectionDate": "2023-01-05",
        "geometryJson": json.dumps({"type": "LineString",
            "coordinates": [[-89.76, 29.42], [-89.73, 29.55]]}),
    },
    {
        "segmentId": "FB-008", "systemId": "7850-STT-FB",
        "segmentName": "St. Tammany Fontainebleau Levee",
        "parishId": "StTammany", "designElevationFt": 8.0, "status": "Intact",
        "lastInspectionDate": "2022-09-20",
        "geometryJson": json.dumps({"type": "LineString",
            "coordinates": [[-89.85, 30.35], [-89.78, 30.37]]}),
    },
]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_prop(props: dict, *keys, default=""):
    """Returns the first non-None value found among the given property keys."""
    for key in keys:
        if key in props and props[key] is not None:
            return props[key]
    return default


def _segment_midpoint(geometry: dict) -> tuple[float, float]:
    """Returns the middle coordinate of a GeoJSON LineString."""
    coords = geometry.get("coordinates", [])
    if not coords:
        return (0.0, 0.0)
    mid = coords[len(coords) // 2]
    return (float(mid[0]), float(mid[1]))


def map_to_parish(lon: float, lat: float) -> str:
    """
    Maps a geographic point to the most relevant parish.
    First checks bounding box containment; falls back to nearest centroid.
    """
    for name, config in PARISHES.items():
        minLon, minLat, maxLon, maxLat = config["bbox"]
        if minLon <= lon <= maxLon and minLat <= lat <= maxLat:
            return name

    def centroid_dist(name: str) -> float:
        minLon, minLat, maxLon, maxLat = PARISHES[name]["bbox"]
        return (((minLon + maxLon) / 2) - lon) ** 2 + (((minLat + maxLat) / 2) - lat) ** 2

    return min(PARISHES.keys(), key=centroid_dist)


def map_usace_status(raw_status: str) -> str:
    """
    Maps a USACE NLD accreditation status string to the LEVEE ontology enum.
    Unknown statuses default to 'Intact' (conservative — do not trigger alerts
    based on missing data).
    """
    return USACE_STATUS_MAP.get(raw_status.lower().strip(), "Intact")


# ── API fetch ─────────────────────────────────────────────────────────────────

def fetch_usace_response() -> dict:
    """Calls the USACE NLD API and returns the parsed JSON response."""
    bbox = (
        f"{METRO_BBOX['minLon']},{METRO_BBOX['minLat']},"
        f"{METRO_BBOX['maxLon']},{METRO_BBOX['maxLat']}"
    )
    params = {"in_bbox": bbox, "state": "LA", "format": "json"}
    try:
        resp = requests.get(USACE_API_URL, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.exceptions.Timeout:
        raise USACEFetchError(
            f"USACE NLD API timed out after {REQUEST_TIMEOUT}s. "
            "Check https://levees.sec.usace.army.mil/ or retry in 60 seconds."
        )
    except requests.exceptions.RequestException as exc:
        raise USACEFetchError(f"USACE NLD request failed: {exc}")
    try:
        return resp.json()
    except Exception as exc:
        raise USACEFetchError(f"USACE NLD response is not valid JSON: {exc}")


# ── Parser ────────────────────────────────────────────────────────────────────

def parse_usace_features(data) -> list[dict]:
    """
    Converts USACE NLD GeoJSON API response to a list of segment dicts.
    Handles FeatureCollection, bare feature list, and results-wrapped formats.
    """
    if isinstance(data, list):
        features = data
    elif isinstance(data, dict):
        features = (
            data.get("features")
            or data.get("results")
            or data.get("data")
            or []
        )
    else:
        features = []

    segments = []
    for feat in features:
        try:
            props    = feat.get("properties") or {}
            geometry = feat.get("geometry")   or {}

            raw_name = str(_get_prop(
                props,
                "name", "segmentName", "LEVEE_NAME", "NAME",
                default="Unknown Segment",
            ))
            system_id = str(_get_prop(
                props,
                "systemId", "system_id", "SYSTEM_ID",
                default=str(feat.get("id", "")),
            ))
            raw_status = str(_get_prop(
                props,
                "leveeStatus", "status", "accreditation_status",
                "ACCREDITATION_STATUS", "LEVEE_STATUS",
                default="",
            ))
            design_elev_raw = _get_prop(
                props,
                "designElevationFt", "design_elevation_ft",
                "DESIGN_ELEVATION", "designElevation",
                default=None,
            )
            design_elev = float(design_elev_raw) if design_elev_raw is not None else 0.0

            inspection_date = str(_get_prop(
                props,
                "lastInspectionDate", "inspection_date",
                "LAST_INSP_DATE", "inspectionDate",
                default="",
            ))

            midLon, midLat = _segment_midpoint(geometry)
            parish = map_to_parish(midLon, midLat)
            status = map_usace_status(raw_status)

            segments.append({
                "segmentId":          str(uuid.uuid4()),
                "segmentName":        raw_name,
                "systemId":           system_id,
                "parishId":           parish,
                "designElevationFt":  design_elev,
                "status":             status,
                "lastInspectionDate": inspection_date,
                "geometryJson":       json.dumps(geometry) if geometry else "",
            })
        except Exception as exc:
            print(f"WARNING: Skipping malformed USACE feature: {exc}", file=sys.stderr)

    return segments


# ── Vulnerability scoring ─────────────────────────────────────────────────────

def compute_vulnerability_scores(segments: list[dict]) -> list[dict]:
    """
    Returns one row per parish with leveeVulnerabilityScore = non-Intact / total.
    Parishes with no segments receive a score of 0.0.
    """
    counts: dict[str, dict] = {p: {"total": 0, "non_intact": 0} for p in PARISHES}

    for seg in segments:
        parish = seg.get("parishId", "")
        if parish in counts:
            counts[parish]["total"] += 1
            if seg.get("status") != "Intact":
                counts[parish]["non_intact"] += 1

    rows = []
    for parish in sorted(counts):
        total      = counts[parish]["total"]
        non_intact = counts[parish]["non_intact"]
        rows.append({
            "parishId":                PARISHES[parish]["fips"],
            "parishName":              parish,
            "leveeVulnerabilityScore": round(non_intact / total, 4) if total > 0 else 0.0,
            "totalSegments":           total,
            "nonIntactSegments":       non_intact,
        })

    return rows


# ── Pipeline ──────────────────────────────────────────────────────────────────

def run_pipeline(
    segments_out=None,
    vuln_out=None,
) -> tuple[list[dict], list[dict]]:
    """
    Full pipeline: fetch → parse → score → write two CSVs.
    Falls back to FALLBACK_SEGMENTS if the USACE API is unavailable or empty.
    Returns (segments, vulnerability_rows).
    """
    try:
        data     = fetch_usace_response()
        segments = parse_usace_features(data)
        if not segments:
            print(
                "WARNING: USACE API returned 0 segments — using fallback data.",
                file=sys.stderr,
            )
            segments = FALLBACK_SEGMENTS
    except USACEFetchError as exc:
        print(f"WARNING: USACE API unavailable ({exc}) — using fallback data.", file=sys.stderr)
        segments = FALLBACK_SEGMENTS

    vuln_rows = compute_vulnerability_scores(segments)
    _write_csv(segments,  SEGMENT_CSV_COLUMNS,       segments_out)
    _write_csv(vuln_rows, VULNERABILITY_CSV_COLUMNS, vuln_out)

    return segments, vuln_rows


def _write_csv(rows: list[dict], columns: list[str], out=None) -> None:
    if out is None:
        out = sys.stdout
    writer = csv.DictWriter(
        out, fieldnames=columns, lineterminator="\n", extrasaction="ignore"
    )
    if hasattr(out, "tell") and out.tell() == 0:
        writer.writeheader()
    for row in rows:
        writer.writerow(row)


# ── Exception ─────────────────────────────────────────────────────────────────

class USACEFetchError(Exception):
    """Raised when the USACE NLD API cannot be reached or returns unusable data."""


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    try:
        segs, vuln = run_pipeline()
        print(
            f"Pipeline completed: {len(segs)} segments, {len(vuln)} parish vulnerability rows.",
            file=sys.stderr,
        )
    except Exception as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
