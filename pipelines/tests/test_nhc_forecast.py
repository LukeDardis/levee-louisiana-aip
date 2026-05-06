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


if __name__ == "__main__":
    unittest.main(verbosity=2)
