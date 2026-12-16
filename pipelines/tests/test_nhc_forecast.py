"""
Unit tests for pipelines/nhc_forecast.py
"""

import json
import sys
import unittest
from datetime import datetime, timezone, timedelta
from io import StringIO
from unittest.mock import MagicMock, patch

# Allow import from parent directory without an installed package
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent))

from nhc_forecast import (
    NHCFetchError,
    build_baseline_row,
    compute_surge_probabilities,
    fetch_active_storm,
    hours_to_landfall,
    nearest_parish,
    run_pipeline,
    probability_to_category,
    PARISHES,
    fetch_cone_geojson,
    normalize_storm,
    parse_cone_kmz,
    select_storm,
    parse_forecast_advisory,
    estimate_landfall,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_cone_geojson(
    prob_contours: list[tuple[float, list[tuple[float, float]]]] | None = None,
    outer_ring: list[tuple[float, float]] | None = None,
) -> dict:
    """
    Builds a minimal NHC-style cone GeoJSON.

    prob_contours: list of (probability_pct, list_of_ring_coords)
    outer_ring: fallback polygon when no probability contours provided
    """
    features = []
    if prob_contours:
        for prob, coords in prob_contours:
            closed = coords if coords[0] == coords[-1] else coords + [coords[0]]
            features.append({
                "type": "Feature",
                "properties": {"probability": prob},
                "geometry": {"type": "Polygon", "coordinates": [closed]},
            })
    if outer_ring:
        closed = outer_ring if outer_ring[0] == outer_ring[-1] else outer_ring + [outer_ring[0]]
        features.append({
            "type": "Feature",
            "properties": {},
            "geometry": {"type": "Polygon", "coordinates": [closed]},
        })
    return {"type": "FeatureCollection", "features": features}


def _box(minLon, minLat, maxLon, maxLat):
    """Returns a ring of coordinates for a bounding-box polygon."""
    return [
        (minLon, minLat), (maxLon, minLat),
        (maxLon, maxLat), (minLon, maxLat),
        (minLon, minLat),
    ]


def _active_product(**overrides) -> dict:
    base = {
        "name": "Test Storm",
        "id": "al092023",
        "advisoryNumber": "15",
        "issuedAt": "2023-08-29T12:00:00Z",
        "maxWindsMph": 120,
        "url": "https://www.nhc.noaa.gov/text/refresh/MIATCPAT3+shtml/",
    }
    base.update(overrides)
    return base


# ── Test: hoursToLandfall ─────────────────────────────────────────────────────

class TestHoursToLandfall(unittest.TestCase):

    def test_48_hours_ahead(self):
        issued = datetime(2023, 8, 27, 0, 0, 0, tzinfo=timezone.utc)
        landfall_iso = "2023-08-29T00:00:00Z"
        self.assertEqual(hours_to_landfall(landfall_iso, issued), 48)

    def test_fractional_rounds_down(self):
        issued = datetime(2023, 8, 27, 0, 0, 0, tzinfo=timezone.utc)
        landfall_iso = "2023-08-29T01:30:00Z"
        # 49.5 hours → int truncates to 49
        self.assertEqual(hours_to_landfall(landfall_iso, issued), 49)

    def test_landfall_in_past_returns_zero(self):
        issued = datetime(2023, 8, 29, 6, 0, 0, tzinfo=timezone.utc)
        landfall_iso = "2023-08-29T00:00:00Z"
        self.assertEqual(hours_to_landfall(landfall_iso, issued), 0)

    def test_72_hours(self):
        issued = datetime(2023, 8, 26, 12, 0, 0, tzinfo=timezone.utc)
        landfall_iso = "2023-08-29T12:00:00Z"
        self.assertEqual(hours_to_landfall(landfall_iso, issued), 72)

    def test_naive_issued_at_treated_as_utc(self):
        issued = datetime(2023, 8, 27, 0, 0, 0)  # no tzinfo
        landfall_iso = "2023-08-29T00:00:00Z"
        self.assertEqual(hours_to_landfall(landfall_iso, issued), 48)


# ── Test: nearestParish ───────────────────────────────────────────────────────

class TestNearestParish(unittest.TestCase):

    def test_point_in_orleans(self):
        # French Quarter: -90.07, 29.96
        self.assertEqual(nearest_parish(-90.07, 29.96), "Orleans")

    def test_point_in_st_tammany(self):
        # Covington area: -90.10, 30.47
        self.assertEqual(nearest_parish(-90.10, 30.47), "StTammany")

    def test_point_in_plaquemines(self):
        # Venice, LA: -89.80, 29.27
        self.assertEqual(nearest_parish(-89.80, 29.27), "Plaquemines")

    def test_point_in_jefferson(self):
        # Marrero/Harvey area: well inside Jefferson bbox (-90.50–-90.01, 29.65–29.97)
        self.assertEqual(nearest_parish(-90.30, 29.80), "Jefferson")


# ── Test: surgeProbabilities — cone intersection ──────────────────────────────

class TestComputeSurgeProbabilities(unittest.TestCase):

    def test_storm_over_orleans_assigns_high_to_orleans(self):
        """A cone centered on Orleans should give Orleans HIGH and St. Tammany MINIMAL."""
        # 60% contour covers Orleans
        cone_60 = _box(-90.20, 29.80, -89.85, 30.15)
        geojson = _make_cone_geojson(prob_contours=[(60, cone_60)])

        probs = compute_surge_probabilities(geojson)

        self.assertGreaterEqual(probs["Orleans"], 0.60)
        self.assertLess(probs["StTammany"], 0.20)
        self.assertEqual(probability_to_category(probs["Orleans"]), "HIGH")
        self.assertEqual(probability_to_category(probs["StTammany"]), "MINIMAL")

    def test_storm_over_st_bernard_direct_track(self):
        """Category 3 making landfall near St. Bernard — St. Bernard gets HIGH, StTammany MINIMAL."""
        # Large 60% cone covering St. Bernard and spilling into Orleans/Plaquemines
        cone_60 = _box(-90.05, 29.60, -89.40, 30.10)
        geojson = _make_cone_geojson(prob_contours=[(60, cone_60)])

        probs = compute_surge_probabilities(geojson)

        self.assertGreaterEqual(probs["StBernard"], 0.60)
        self.assertLess(probs["StTammany"], 0.20)

    def test_no_active_storm_all_zeros(self):
        """Empty GeoJSON produces zero probabilities for all parishes."""
        geojson = {"features": []}
        probs = compute_surge_probabilities(geojson)

        for parish in PARISHES:
            self.assertEqual(probs[parish], 0.0)

    def test_outer_cone_fallback(self):
        """When no probability contours exist, containment in outer cone gives 0.5."""
        # Outer cone covering Orleans only
        outer = _box(-90.15, 29.85, -89.92, 30.08)
        geojson = _make_cone_geojson(outer_ring=outer)

        probs = compute_surge_probabilities(geojson)

        self.assertEqual(probs["Orleans"], 0.5)
        self.assertEqual(probs["StTammany"], 0.0)

    def test_nested_contours_highest_wins(self):
        """Parish inside both 20% and 60% contours should get probability 0.60."""
        # 60% small box over Orleans centroid
        cone_60 = _box(-90.10, 29.90, -90.00, 30.05)
        # 20% larger box also over Orleans
        cone_20 = _box(-90.20, 29.80, -89.85, 30.15)
        # Higher probability contour listed second — sort must handle this
        geojson = _make_cone_geojson(prob_contours=[(20, cone_20), (60, cone_60)])

        probs = compute_surge_probabilities(geojson)

        self.assertEqual(probs["Orleans"], 0.60)

    def test_malformed_geojson_returns_zeros(self):
        """GeoJSON missing 'features' key produces zero probabilities."""
        geojson = {"type": "FeatureCollection"}  # no 'features' key
        probs = compute_surge_probabilities(geojson)

        for parish in PARISHES:
            self.assertEqual(probs[parish], 0.0)

    def test_feature_with_bad_probability_skipped(self):
        """Feature with non-numeric probability is silently skipped."""
        geojson = {
            "features": [{
                "type": "Feature",
                "properties": {"probability": "not-a-number"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [_box(-90.15, 29.85, -89.92, 30.08)],
                },
            }]
        }
        probs = compute_surge_probabilities(geojson)
        # No crash, falls through to outer_cone=None path
        for parish in PARISHES:
            self.assertEqual(probs[parish], 0.0)


# ── Test: probabilityToCategory ───────────────────────────────────────────────

class TestProbabilityToCategory(unittest.TestCase):

    def test_boundaries(self):
        self.assertEqual(probability_to_category(0.60), "HIGH")
        self.assertEqual(probability_to_category(0.80), "HIGH")
        self.assertEqual(probability_to_category(0.59), "MEDIUM")
        self.assertEqual(probability_to_category(0.40), "MEDIUM")
        self.assertEqual(probability_to_category(0.39), "LOW")
        self.assertEqual(probability_to_category(0.20), "LOW")
        self.assertEqual(probability_to_category(0.19), "MINIMAL")
        self.assertEqual(probability_to_category(0.00), "MINIMAL")


# ── Test: baseline row ────────────────────────────────────────────────────────

class TestBaselineRow(unittest.TestCase):

    def test_no_active_storm_structure(self):
        now = datetime(2023, 8, 29, 12, 0, 0, tzinfo=timezone.utc)
        row = build_baseline_row(now)

        self.assertEqual(row["stormName"], "No Active Storm")
        self.assertEqual(row["hoursToLandfall"], -1)
        self.assertEqual(row["maxWindsMph"], 0)
        for parish in ["Orleans", "Jefferson", "StBernard", "Plaquemines", "StTammany"]:
            self.assertEqual(row[f"surgeProb_{parish}"], 0.0)
        self.assertIn("forecastId", row)
        self.assertTrue(len(row["forecastId"]) > 0)

    def test_forecast_id_is_uuid(self):
        import uuid
        now = datetime.now(timezone.utc)
        row = build_baseline_row(now)
        # Should not raise
        uuid.UUID(row["forecastId"])


# ── Test: run_pipeline integration ───────────────────────────────────────────

class TestRunPipeline(unittest.TestCase):

    def _cone_over_st_bernard(self) -> dict:
        cone_60 = _box(-90.05, 29.60, -89.40, 30.10)
        return _make_cone_geojson(prob_contours=[(60, cone_60)])

    @patch("nhc_forecast.fetch_cone_geojson")
    @patch("nhc_forecast.fetch_active_storm")
    def test_active_cat3_near_st_bernard(self, mock_storm, mock_cone):
        """Active Category 3 making landfall near St. Bernard produces correct row."""
        mock_storm.return_value = _active_product(
            name="Katrina",
            maxWindsMph=120,
            issuedAt="2023-08-27T12:00:00Z",
        )
        mock_cone.return_value = self._cone_over_st_bernard()

        out = StringIO()
        row = run_pipeline(out)

        self.assertEqual(row["stormName"], "Katrina")
        self.assertEqual(row["maxWindsMph"], 120)
        self.assertGreaterEqual(row["surgeProb_StBernard"], 0.60)
        self.assertLess(row["surgeProb_StTammany"], 0.20)

    @patch("nhc_forecast.fetch_active_storm")
    def test_no_active_storm_returns_baseline(self, mock_storm):
        """No active storm produces a baseline row with zeros."""
        mock_storm.return_value = None

        out = StringIO()
        row = run_pipeline(out)

        self.assertEqual(row["stormName"], "No Active Storm")
        self.assertEqual(row["surgeProb_Orleans"], 0.0)
        self.assertEqual(row["hoursToLandfall"], -1)

        # CSV should have been written
        out.seek(0)
        content = out.read()
        self.assertIn("No Active Storm", content)

    @patch("nhc_forecast.fetch_active_storm")
    def test_api_timeout_raises_nhc_fetch_error(self, mock_storm):
        """API timeout propagates as NHCFetchError with retry guidance."""
        mock_storm.side_effect = NHCFetchError(
            "NHC API timed out after 15s. Check network connectivity or retry in 60 seconds."
        )

        with self.assertRaises(NHCFetchError) as ctx:
            run_pipeline()

        self.assertIn("retry", str(ctx.exception).lower())

    @patch("nhc_forecast.fetch_cone_geojson")
    @patch("nhc_forecast.fetch_active_storm")
    def test_malformed_cone_geojson_degrades_gracefully(self, mock_storm, mock_cone):
        """Malformed cone GeoJSON → warning on stderr, zero surge probabilities, no crash."""
        mock_storm.return_value = _active_product()
        mock_cone.return_value = {"not": "valid geojson"}  # missing 'features'

        import io
        captured_stderr = io.StringIO()
        with patch("sys.stderr", captured_stderr):
            out = StringIO()
            row = run_pipeline(out)

        self.assertEqual(row["surgeProb_Orleans"], 0.0)
        captured_stderr.seek(0)
        self.assertIn("WARNING", captured_stderr.read())

    @patch("nhc_forecast.fetch_cone_geojson")
    @patch("nhc_forecast.fetch_active_storm")
    def test_csv_output_has_correct_columns(self, mock_storm, mock_cone):
        """CSV output contains all required StormForecast columns."""
        from nhc_forecast import CSV_COLUMNS
        mock_storm.return_value = _active_product()
        mock_cone.return_value = _make_cone_geojson()

        out = StringIO()
        run_pipeline(out)

        out.seek(0)
        import csv as csv_module
        reader = csv_module.DictReader(out)
        rows = list(reader)
        self.assertEqual(len(rows), 1)
        for col in CSV_COLUMNS:
            self.assertIn(col, rows[0], f"Missing column: {col}")

    @patch("nhc_forecast.fetch_cone_geojson")
    @patch("nhc_forecast.fetch_active_storm")
    def test_forecast_id_unique_across_runs(self, mock_storm, mock_cone):
        """Each pipeline run produces a distinct forecastId."""
        mock_storm.return_value = _active_product()
        mock_cone.return_value = _make_cone_geojson()

        row1 = run_pipeline(StringIO())
        row2 = run_pipeline(StringIO())

        self.assertNotEqual(row1["forecastId"], row2["forecastId"])

    @patch("nhc_forecast.fetch_cone_geojson")
    @patch("nhc_forecast.fetch_active_storm")
    def test_cone_fetch_failure_degrades_not_crashes(self, mock_storm, mock_cone):
        """If cone GeoJSON fetch fails, pipeline completes with zero surge probs."""
        mock_storm.return_value = _active_product()
        mock_cone.side_effect = NHCFetchError("cone fetch failed")

        import io
        with patch("sys.stderr", io.StringIO()):
            row = run_pipeline(StringIO())

        self.assertEqual(row["stormName"], "Test Storm")
        self.assertEqual(row["surgeProb_Orleans"], 0.0)


# ── Test: NHC CurrentStorms.json feed and cone KMZ ───────────────────────────

def _current_storm(**overrides) -> dict:
    """One storm object shaped like NHC's CurrentStorms.json (documented fields)."""
    base = {
        "id": "al092021",
        "binNumber": "AT4",
        "name": "Ida",
        "classification": "HU",
        "intensity": "130",
        "pressure": "933",
        "latitude": "28.5N",
        "longitude": "89.6W",
        "latitudeNumeric": 28.5,
        "longitudeNumeric": -89.6,
        "lastUpdate": "2021-08-29T12:00:00.000Z",
        "publicAdvisory": {
            "advNum": "015",
            "issuance": "2021-08-29T12:00:00.000Z",
            "url": "https://www.nhc.noaa.gov/text/MIATCPAT4.shtml",
        },
        "trackCone": {
            "advNum": "015",
            "issuance": "2021-08-29T12:00:00.000Z",
            "zipFile": "https://www.nhc.noaa.gov/example_cone.zip",
            "kmzFile": "https://www.nhc.noaa.gov/example_cone.kmz",
        },
    }
    base.update(overrides)
    return base


def _kmz(polygon_ring: list[tuple[float, float]]) -> bytes:
    """Builds an in-memory KMZ holding one KML Polygon."""
    import io
    import zipfile
    coords = " ".join(f"{lon},{lat},0" for lon, lat in polygon_ring)
    kml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark>'
        "<Polygon><outerBoundaryIs><LinearRing><coordinates>"
        f"{coords}"
        "</coordinates></LinearRing></outerBoundaryIs></Polygon>"
        "</Placemark></Document></kml>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("cone.kml", kml)
    return buf.getvalue()


class TestCurrentStormsFeed(unittest.TestCase):

    def test_normalize_converts_knots_to_mph(self):
        row = normalize_storm(_current_storm(intensity="130"))
        self.assertEqual(row["maxWindsMph"], 150)  # 130 kt ≈ 149.6 mph

    def test_normalize_reads_advisory_and_cone_link(self):
        row = normalize_storm(_current_storm())
        self.assertEqual(row["name"], "Ida")
        self.assertEqual(row["advisoryNumber"], "015")
        self.assertEqual(row["issuedAt"], "2021-08-29T12:00:00.000Z")
        self.assertTrue(row["coneKmzUrl"].endswith(".kmz"))

    def test_select_ignores_pacific_storms(self):
        pacific = _current_storm(id="ep052021", binNumber="EP1")
        self.assertIsNone(select_storm([pacific]))

    def test_select_picks_atlantic_storm_nearest_metro(self):
        far = _current_storm(name="Far", latitudeNumeric=35.0, longitudeNumeric=-60.0)
        near = _current_storm(name="Near")
        self.assertEqual(select_storm([far, near])["name"], "Near")

    def test_select_falls_back_to_lat_lon_strings(self):
        storm = _current_storm()
        del storm["latitudeNumeric"], storm["longitudeNumeric"]
        self.assertEqual(select_storm([storm])["name"], "Ida")

    @patch("nhc_forecast.requests.get")
    def test_fetch_returns_none_when_no_active_storms(self, mock_get):
        mock_get.return_value = MagicMock(status_code=200)
        mock_get.return_value.json.return_value = {"activeStorms": []}
        self.assertIsNone(fetch_active_storm())

    @patch("nhc_forecast.requests.get")
    def test_fetch_rejects_unexpected_payload(self, mock_get):
        mock_get.return_value = MagicMock(status_code=200)
        mock_get.return_value.json.return_value = {"products": []}
        with self.assertRaises(NHCFetchError):
            fetch_active_storm()

    @patch("nhc_forecast.requests.get")
    def test_fetch_returns_normalized_atlantic_storm(self, mock_get):
        mock_get.return_value = MagicMock(status_code=200)
        mock_get.return_value.json.return_value = {"activeStorms": [_current_storm()]}
        row = fetch_active_storm()
        self.assertEqual(row["id"], "al092021")
        self.assertEqual(row["maxWindsMph"], 150)


class TestConeKmz(unittest.TestCase):

    def test_parse_kmz_returns_polygon_without_probability(self):
        cone = parse_cone_kmz(_kmz(_box(-90.05, 29.60, -89.40, 30.10)))
        self.assertEqual(len(cone["features"]), 1)
        self.assertEqual(cone["features"][0]["geometry"]["type"], "Polygon")
        self.assertNotIn("probability", cone["features"][0]["properties"])

    def test_real_cone_gives_binary_inside_outside(self):
        cone = parse_cone_kmz(_kmz(_box(-90.05, 29.60, -89.40, 30.10)))
        probs = compute_surge_probabilities(cone)
        self.assertEqual(probs["StBernard"], 0.5)
        self.assertEqual(probs["StTammany"], 0.0)

    def test_bad_kmz_raises(self):
        with self.assertRaises(NHCFetchError):
            parse_cone_kmz(b"not a zip file")

    def test_missing_kmz_link_raises(self):
        with self.assertRaises(NHCFetchError):
            fetch_cone_geojson("al092021", "015", "")


# ── Test: forecast advisory track → landfall (real Katrina advisory 16) ──────

KATRINA_ADV16 = (
    __import__("pathlib").Path(__file__).parent
    / "fixtures" / "katrina_2005_fstadv_016_excerpt.txt"
).read_text()


class TestForecastAdvisoryLandfall(unittest.TestCase):

    def test_parses_issue_time_and_track(self):
        adv = parse_forecast_advisory(KATRINA_ADV16)
        self.assertEqual(adv["issuedAt"], datetime(2005, 8, 27, 9, 0, tzinfo=timezone.utc))
        self.assertEqual(len(adv["points"]), 8)  # current + 5 forecast + 2 outlook
        self.assertEqual(adv["points"][0]["kind"], "CURRENT")
        self.assertEqual(adv["points"][4]["lon"], -89.9)

    def test_inland_flag_read(self):
        adv = parse_forecast_advisory(KATRINA_ADV16)
        self.assertFalse(adv["points"][4]["inland"])
        self.assertTrue(adv["points"][5]["inland"])

    def test_valid_time_rolls_into_next_month(self):
        adv = parse_forecast_advisory(KATRINA_ADV16)
        self.assertEqual(adv["points"][-1]["validAt"],
                         datetime(2005, 9, 1, 6, 0, tzinfo=timezone.utc))

    def test_katrina_adv16_predicts_plaquemines_about_53h_out(self):
        # Katrina made landfall near Buras, Plaquemines Parish, on the morning
        # of 29 Aug 2005, about 50 h after this advisory was issued.
        parish, hours = estimate_landfall(parse_forecast_advisory(KATRINA_ADV16))
        self.assertEqual(parish, "Plaquemines")
        self.assertEqual(hours, 53)

    def test_track_missing_metro_returns_no_landfall(self):
        text = KATRINA_ADV16.replace("89.9W", "80.9W").replace("90.0W", "81.0W")
        self.assertEqual(estimate_landfall(parse_forecast_advisory(text)), ("", -1))

    def test_unreadable_advisory_raises(self):
        with self.assertRaises(NHCFetchError):
            parse_forecast_advisory("no advisory here")

    def test_normalize_reads_forecast_advisory_link(self):
        storm = _current_storm(forecastAdvisory={
            "advNum": "015", "issuance": "2021-08-29T12:00:00.000Z",
            "url": "https://www.nhc.noaa.gov/text/MIATCMAT4.shtml"})
        self.assertTrue(normalize_storm(storm)["forecastAdvisoryUrl"].endswith("MIATCMAT4.shtml"))

    @patch("nhc_forecast.fetch_forecast_advisory")
    @patch("nhc_forecast.fetch_cone_geojson")
    @patch("nhc_forecast.fetch_active_storm")
    def test_pipeline_fills_landfall_from_advisory(self, mock_storm, mock_cone, mock_adv):
        mock_storm.return_value = _active_product(
            name="Katrina", forecastAdvisoryUrl="https://example.invalid/tcm")
        mock_cone.return_value = {"type": "FeatureCollection", "features": []}
        mock_adv.return_value = KATRINA_ADV16
        row = run_pipeline(StringIO())
        self.assertEqual(row["trackLandfallParishId"], "Plaquemines")
        self.assertEqual(row["hoursToLandfall"], 53)


if __name__ == "__main__":
    unittest.main(verbosity=2)
