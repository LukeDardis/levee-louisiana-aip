"""
Pipeline 2: USGS Stream Gauge Ingestion
Fetches real-time gauge readings from USGS NWIS for the New Orleans metro area.
"""

import csv
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from io import StringIO
from typing import Optional

import requests

# ── Configuration ─────────────────────────────────────────────────────────────

USGS_IV_URL             = "https://waterservices.usgs.gov/nwis/iv/"
PARAM_CODE_GAUGE_HEIGHT = "00065"
REQUEST_TIMEOUT         = 20   # seconds
PLAUSIBLE_MAX_FT        = 30.0 # readings above this are flagged as sensor errors

GAUGE_CONFIG: dict[str, dict] = {
    "07374000": {
        "flood_stage_ft": 17.0,
        "normal_avg_ft":  4.2,
        "parish_ids":     ["Orleans"],
        "display_name":   "Mississippi River at New Orleans",
    },
    "073745257": {
        "flood_stage_ft": 3.0,
        "normal_avg_ft":  0.8,
        "parish_ids":     ["Orleans", "StTammany"],
        "display_name":   "Lake Pontchartrain at Lakefront Airport",
    },
    "07374525": {
        "flood_stage_ft": 5.0,
        "normal_avg_ft":  1.1,
        "parish_ids":     ["Orleans", "StBernard"],
        "display_name":   "Inner Harbor Navigation Canal at New Orleans",
    },
}

SITE_CODES = list(GAUGE_CONFIG.keys())

# WaterML2 / OGC namespace map
NS = {
    "wml2":  "http://www.opengis.net/waterml/2.0",
    "gml":   "http://www.opengis.net/gml/3.2",
    "om":    "http://www.opengis.net/om/2.0",
    "xlink": "http://www.w3.org/1999/xlink",
}

CSV_COLUMNS = [
    "gaugeId", "siteCode", "siteName", "gaugeHeightFt",
    "floodStageExceeded", "deviationFromNormal", "parishIds",
    "measuredAt", "sensorError",
]


# ── API fetch ─────────────────────────────────────────────────────────────────

def fetch_waterml_response(site_codes: list[str] = None) -> str:
    """Calls USGS NWIS IV endpoint and returns raw WaterML2 XML text."""
    if site_codes is None:
        site_codes = SITE_CODES
    params = {
        "sites":       ",".join(site_codes),
        "parameterCd": PARAM_CODE_GAUGE_HEIGHT,
        "format":      "waterml,2.0",
    }
    try:
        resp = requests.get(USGS_IV_URL, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.exceptions.Timeout:
        raise USGSFetchError(
            f"USGS NWIS API timed out after {REQUEST_TIMEOUT}s. "
            "Check https://waterservices.usgs.gov/ for service status "
            "or retry in 60 seconds."
        )
    except requests.exceptions.RequestException as exc:
        raise USGSFetchError(f"USGS NWIS request failed: {exc}")
    return resp.text


# ── WaterML2 parser ───────────────────────────────────────────────────────────

def parse_waterml_response(xml_text: str) -> list[dict]:
    """
    Parses a WaterML2 XML response and returns a list of raw reading dicts.
    Raises USGSFetchError if the XML is not well-formed.
    Logs warnings and skips individual observations that are missing required fields.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise USGSFetchError(f"WaterML2 XML is not well-formed: {exc}")

    results = []
    for obs in root.findall(".//om:OM_Observation", NS):
        try:
            row = _parse_observation(obs)
            if row is not None:
                results.append(row)
        except Exception as exc:
            print(f"WARNING: Skipping malformed WaterML observation: {exc}", file=sys.stderr)

    return results


def _parse_observation(obs: ET.Element) -> Optional[dict]:
    # ── Parameter code ────────────────────────────────────────────────────────
    # Primary: extract from om:observedProperty xlink:href (e.g. ?pcode=00065)
    param_code = ""
    observed_prop = obs.find("om:observedProperty", NS)
    if observed_prop is not None:
        href = observed_prop.get("{http://www.w3.org/1999/xlink}href") or ""
        m = re.search(r"pcode=(\d+)", href)
        if m:
            param_code = m.group(1)

    # Fallback: gml:id attribute has format "obs.SITECODE.PARAMCODE.STATCODE"
    if not param_code:
        gml_id = (
            obs.get("{http://www.opengis.net/gml/3.2}id")
            or obs.get("id")
            or ""
        )
        parts = gml_id.split(".")
        param_code = parts[2] if len(parts) > 2 else ""

    # ── Site code and name ────────────────────────────────────────────────────
    mp = obs.find(".//wml2:MonitoringPoint", NS)
    if mp is None:
        return None

    id_el   = mp.find("gml:identifier", NS)
    name_el = mp.find("gml:name", NS)
    site_code = id_el.text.strip()   if id_el   is not None and id_el.text   else ""
    site_name = name_el.text.strip() if name_el is not None and name_el.text else ""

    if not site_code:
        return None

    # ── Latest measurement TVP ────────────────────────────────────────────────
    tvps = obs.findall(".//wml2:MeasurementTVP", NS)
    if not tvps:
        print(f"WARNING: No measurement data for site {site_code}", file=sys.stderr)
        return None

    latest  = tvps[-1]
    time_el = latest.find("wml2:time",  NS)
    val_el  = latest.find("wml2:value", NS)

    measured_at = time_el.text.strip() if time_el is not None and time_el.text else ""

    if val_el is None or not val_el.text:
        print(f"WARNING: Missing gauge value for site {site_code}", file=sys.stderr)
        return None

    try:
        gauge_height = float(val_el.text)
    except (TypeError, ValueError):
        print(f"WARNING: Non-numeric gauge value for site {site_code}: {val_el.text!r}", file=sys.stderr)
        return None

    return {
        "site_code":       site_code,
        "site_name":       site_name,
        "gauge_height_ft": gauge_height,
        "measured_at":     measured_at,
        "param_code":      param_code,
    }


# ── Enrichment ────────────────────────────────────────────────────────────────

def enrich_reading(raw: dict) -> dict:
    """
    Applies LEVEE business logic to a raw parsed reading:
    flood stage check, deviation from 30-day normal, sensor error flag.
    """
    site_code    = raw["site_code"]
    config       = GAUGE_CONFIG.get(site_code, {})
    gauge_height = raw["gauge_height_ft"]
    flood_stage  = config.get("flood_stage_ft", 0.0)
    normal_avg   = config.get("normal_avg_ft",  0.0)
    parish_ids   = config.get("parish_ids",     [])

    sensor_error = gauge_height > PLAUSIBLE_MAX_FT
    if sensor_error:
        print(
            f"WARNING: Site {site_code} reported {gauge_height} ft — "
            f"exceeds plausible maximum of {PLAUSIBLE_MAX_FT} ft. "
            "Flagged as sensor error; floodStageExceeded suppressed.",
            file=sys.stderr,
        )

    return {
        "gaugeId":             str(uuid.uuid4()),
        "siteCode":            site_code,
        "siteName":            raw["site_name"],
        "gaugeHeightFt":       gauge_height,
        "floodStageExceeded":  (not sensor_error) and (gauge_height > flood_stage),
        "deviationFromNormal": round(gauge_height - normal_avg, 2),
        "parishIds":           "|".join(parish_ids),
        "measuredAt":          raw["measured_at"],
        "sensorError":         sensor_error,
    }


# ── Pipeline ──────────────────────────────────────────────────────────────────

def run_pipeline(out=None) -> list[dict]:
    """
    Full pipeline: fetch → parse → enrich → write CSV.
    Returns enriched rows as a list of dicts.
    Raises USGSFetchError for unrecoverable failures.
    """
    xml_text     = fetch_waterml_response()
    raw_readings = parse_waterml_response(xml_text)
    rows         = [enrich_reading(r) for r in raw_readings]
    _write_csv(rows, out)
    return rows


def _write_csv(rows: list[dict], out=None) -> None:
    if out is None:
        out = sys.stdout
    writer = csv.DictWriter(out, fieldnames=CSV_COLUMNS, lineterminator="\n")
    if hasattr(out, "tell") and out.tell() == 0:
        writer.writeheader()
    for row in rows:
        writer.writerow(row)


# ── Exception ─────────────────────────────────────────────────────────────────

class USGSFetchError(Exception):
    """Raised when the USGS NWIS API cannot be reached or returns unusable data."""


# ── CLI entrypoint ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    try:
        rows = run_pipeline()
        print(f"Pipeline completed. {len(rows)} gauge reading(s) written.", file=sys.stderr)
    except USGSFetchError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
