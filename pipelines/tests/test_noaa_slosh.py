"""
Unit tests for pipelines/noaa_slosh.py
"""

import csv
import io
import sys
import unittest
from io import StringIO
from unittest.mock import patch

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent))

from noaa_slosh import (
    INDIRECT_HIT_DISTANCE_MILES,
    PARISHES,
    SLOSH_CAT1_BASE,
    STORM_MULTIPLIERS,
    SURGE_FORECAST_CSV_COLUMNS,
    assign_surge_category,
    distance_to_track_miles,
    estimate_surge_ft,
    fetch_baseline_water_level,
    run_pipeline,
)

# ── Landfall fixtures ─────────────────────────────────────────────────────────
# Buras, LA: near Plaquemines/StBernard — used for direct-hit tests.
# All parishes except StTammany fall within 50 miles of this point.
LANDFALL_BURAS_LON = -89.6
LANDFALL_BURAS_LAT = 29.6

# Far from all parishes (Mobile, AL area) — forces indirect hit for all.
LANDFALL_MOBILE_LON = -88.0
LANDFALL_MOBILE_LAT = 30.7

# ── Sample NOAA CO-OPS fixture ────────────────────────────────────────────────
SAMPLE_COOPS_RESPONSE = {
    "metadata": {"id": "8761927", "name": "New Orleans"},
    "data": [
        {"t": "2023-08-29 11:54", "v": "0.33"},
        {"t": "2023-08-29 12:00", "v": "0.38"},
    ],
}

SAMPLE_COOPS_EMPTY = {
    "metadata": {"id": "8761927", "name": "New Orleans"},
    "data": [],
}

SAMPLE_COOPS_ERROR = {
    "error": {"message": "No data was found. This product may not be offered at this station."},
}


# ── Test: distance_to_track_miles ─────────────────────────────────────────────

class TestDistanceToTrackMiles(unittest.TestCase):

    def test_landfall_at_parish_centroid_is_zero(self):
        from noaa_slosh import PARISH_CENTROIDS
        lon, lat = PARISH_CENTROIDS["Orleans"]
        dist = distance_to_track_miles("Orleans", lon, lat)
        self.assertAlmostEqual(dist, 0.0, places=1)

    def test_buras_landfall_stbernard_is_direct(self):
        dist = distance_to_track_miles("StBernard", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT)
        self.assertLess(dist, INDIRECT_HIT_DISTANCE_MILES)

    def test_buras_landfall_sttammany_is_indirect(self):
        dist = distance_to_track_miles("StTammany", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT)
        self.assertGreater(dist, INDIRECT_HIT_DISTANCE_MILES)

    def test_mobile_landfall_all_parishes_indirect(self):
        for parish in PARISHES:
            dist = distance_to_track_miles(parish, LANDFALL_MOBILE_LON, LANDFALL_MOBILE_LAT)
            self.assertGreater(dist, INDIRECT_HIT_DISTANCE_MILES,
                               msg=f"{parish} should be indirect from Mobile")

    def test_returns_float(self):
        result = distance_to_track_miles("Orleans", -90.0, 30.0)
        self.assertIsInstance(result, float)


# ── Test: estimate_surge_ft ───────────────────────────────────────────────────

class TestEstimateSurgeFt(unittest.TestCase):

    def test_cat1_direct_hit_orleans(self):
        surge, is_direct, _ = estimate_surge_ft(
            "Orleans", 1, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertAlmostEqual(surge, 8.0, places=2)
        self.assertTrue(is_direct)

    def test_cat1_direct_hit_st_bernard(self):
        surge, is_direct, _ = estimate_surge_ft(
            "StBernard", 1, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertAlmostEqual(surge, 10.0, places=2)
        self.assertTrue(is_direct)

    def test_cat1_direct_hit_plaquemines(self):
        surge, is_direct, _ = estimate_surge_ft(
            "Plaquemines", 1, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertAlmostEqual(surge, 14.0, places=2)
        self.assertTrue(is_direct)

    def test_cat3_direct_hit_orleans_katrina_baseline(self):
        # Cat 3 multiplier = 1.6 → 8.0 × 1.6 = 12.8
        surge, _, _ = estimate_surge_ft(
            "Orleans", 3, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertAlmostEqual(surge, 12.8, places=2)

    def test_cat3_direct_hit_st_bernard(self):
        # 10.0 × 1.6 = 16.0
        surge, _, _ = estimate_surge_ft(
            "StBernard", 3, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertAlmostEqual(surge, 16.0, places=2)

    def test_cat3_direct_hit_plaquemines(self):
        # 14.0 × 1.6 = 22.4
        surge, _, _ = estimate_surge_ft(
            "Plaquemines", 3, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertAlmostEqual(surge, 22.4, places=2)

    def test_cat5_direct_hit_plaquemines_worst_case(self):
        # 14.0 × 2.5 = 35.0
        surge, _, _ = estimate_surge_ft(
            "Plaquemines", 5, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertAlmostEqual(surge, 35.0, places=2)

    def test_cat2_multiplier(self):
        # Orleans: 8.0 × 1.3 = 10.4
        surge, _, _ = estimate_surge_ft(
            "Orleans", 2, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertAlmostEqual(surge, 10.4, places=2)

    def test_indirect_hit_applies_multiplier(self):
        # StTammany with Buras landfall: indirect → 4.0 × cat_mult × 0.4
        surge_direct, is_d, _ = estimate_surge_ft(
            "StTammany", 1, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertFalse(is_d)
        self.assertAlmostEqual(surge_direct, 4.0 * 1.0 * 0.4, places=2)

    def test_indirect_hit_cat3_st_tammany(self):
        # 4.0 × 1.6 × 0.4 = 2.56
        surge, is_d, _ = estimate_surge_ft(
            "StTammany", 3, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT
        )
        self.assertFalse(is_d)
        self.assertAlmostEqual(surge, 2.56, places=2)

    def test_all_indirect_from_mobile(self):
        for parish in PARISHES:
            surge, is_d, _ = estimate_surge_ft(
                parish, 3, LANDFALL_MOBILE_LON, LANDFALL_MOBILE_LAT
            )
            self.assertFalse(is_d, msg=f"{parish} should be indirect from Mobile")
            # Verify indirect multiplier applied vs direct
            base = SLOSH_CAT1_BASE[parish]
            expected = base * STORM_MULTIPLIERS[3] * 0.4
            self.assertAlmostEqual(surge, round(expected, 2), places=2)

    def test_storm_category_clamped_below(self):
        # Category 0 treated as 1
        surge_0, _, _ = estimate_surge_ft("Orleans", 0, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT)
        surge_1, _, _ = estimate_surge_ft("Orleans", 1, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT)
        self.assertEqual(surge_0, surge_1)

    def test_storm_category_clamped_above(self):
        # Category 9 treated as 5
        surge_9, _, _ = estimate_surge_ft("Orleans", 9, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT)
        surge_5, _, _ = estimate_surge_ft("Orleans", 5, LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT)
        self.assertEqual(surge_9, surge_5)


# ── Test: assign_surge_category ───────────────────────────────────────────────

class TestAssignSurgeCategory(unittest.TestCase):

    def test_zero_is_minimal(self):
        self.assertEqual(assign_surge_category(0.0), "MINIMAL")

    def test_just_below_moderate_is_minimal(self):
        self.assertEqual(assign_surge_category(2.99), "MINIMAL")

    def test_exactly_3_is_moderate(self):
        self.assertEqual(assign_surge_category(3.0), "MODERATE")

    def test_mid_moderate(self):
        self.assertEqual(assign_surge_category(5.0), "MODERATE")

    def test_exactly_8_is_major(self):
        self.assertEqual(assign_surge_category(8.0), "MAJOR")

    def test_cat1_orleans_is_major(self):
        # 8.0 ft → MAJOR
        self.assertEqual(assign_surge_category(8.0), "MAJOR")

    def test_exactly_14_is_catastrophic(self):
        self.assertEqual(assign_surge_category(14.0), "CATASTROPHIC")

    def test_cat3_stbernard_is_catastrophic(self):
        # 10.0 × 1.6 = 16.0 ft
        self.assertEqual(assign_surge_category(16.0), "CATASTROPHIC")

    def test_cat5_plaquemines_is_catastrophic(self):
        # 14.0 × 2.5 = 35.0 ft
        self.assertEqual(assign_surge_category(35.0), "CATASTROPHIC")

    def test_indirect_st_tammany_cat3_is_minimal(self):
        # 4.0 × 1.6 × 0.4 = 2.56 ft
        self.assertEqual(assign_surge_category(2.56), "MINIMAL")


# ── Test: fetch_baseline_water_level ─────────────────────────────────────────

class TestFetchBaselineWaterLevel(unittest.TestCase):

    @patch("noaa_slosh.requests.get")
    def test_returns_latest_reading(self, mock_get):
        mock_get.return_value.status_code = 200
        mock_get.return_value.raise_for_status = lambda: None
        mock_get.return_value.json.return_value = SAMPLE_COOPS_RESPONSE

        result = fetch_baseline_water_level()
        self.assertAlmostEqual(result, 0.38, places=2)

    @patch("noaa_slosh.requests.get")
    def test_empty_data_returns_zero(self, mock_get):
        mock_get.return_value.status_code = 200
        mock_get.return_value.raise_for_status = lambda: None
        mock_get.return_value.json.return_value = SAMPLE_COOPS_EMPTY

        with patch("sys.stderr", io.StringIO()):
            result = fetch_baseline_water_level()
        self.assertEqual(result, 0.0)

    @patch("noaa_slosh.requests.get")
    def test_api_error_response_returns_zero(self, mock_get):
        mock_get.return_value.status_code = 200
        mock_get.return_value.raise_for_status = lambda: None
        mock_get.return_value.json.return_value = SAMPLE_COOPS_ERROR

        with patch("sys.stderr", io.StringIO()):
            result = fetch_baseline_water_level()
        self.assertEqual(result, 0.0)

    @patch("noaa_slosh.requests.get")
    def test_network_timeout_returns_zero(self, mock_get):
        import requests as req
        mock_get.side_effect = req.exceptions.Timeout

        with patch("sys.stderr", io.StringIO()):
            result = fetch_baseline_water_level()
        self.assertEqual(result, 0.0)

    @patch("noaa_slosh.requests.get")
    def test_network_error_returns_zero_no_exception(self, mock_get):
        import requests as req
        mock_get.side_effect = req.exceptions.ConnectionError("refused")

        with patch("sys.stderr", io.StringIO()):
            result = fetch_baseline_water_level()
        self.assertEqual(result, 0.0)


# ── Test: run_pipeline ────────────────────────────────────────────────────────

class TestRunPipeline(unittest.TestCase):

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_produces_five_parish_rows(self, mock_baseline):
        mock_baseline.return_value = 0.38
        rows = run_pipeline(3, "TEST-FORECAST-001",
                            LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, StringIO())
        self.assertEqual(len(rows), 5)

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_all_parish_ids_present(self, mock_baseline):
        mock_baseline.return_value = 0.0
        rows = run_pipeline(3, "", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, StringIO())
        parish_ids = {r["parishId"] for r in rows}
        expected   = {v["fips"] for v in PARISHES.values()}
        self.assertEqual(parish_ids, expected)

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_csv_has_all_required_columns(self, mock_baseline):
        mock_baseline.return_value = 0.0
        out = StringIO()
        run_pipeline(1, "FC-001", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, out)
        out.seek(0)
        reader = csv.DictReader(out)
        rows = list(reader)
        self.assertEqual(len(rows), 5)
        for col in SURGE_FORECAST_CSV_COLUMNS:
            self.assertIn(col, rows[0], f"Missing CSV column: {col}")

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_cat3_st_bernard_is_catastrophic(self, mock_baseline):
        mock_baseline.return_value = 0.0
        rows = run_pipeline(3, "", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, StringIO())
        stb = next(r for r in rows if r["parishName"] == "StBernard")
        self.assertAlmostEqual(stb["maxSurgeFt"], 16.0, places=2)
        self.assertEqual(stb["surgeCategory"], "CATASTROPHIC")

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_cat1_orleans_direct_is_major(self, mock_baseline):
        mock_baseline.return_value = 0.0
        rows = run_pipeline(1, "", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, StringIO())
        orleans = next(r for r in rows if r["parishName"] == "Orleans")
        self.assertAlmostEqual(orleans["maxSurgeFt"], 8.0, places=2)
        self.assertEqual(orleans["surgeCategory"], "MAJOR")

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_st_tammany_is_indirect_from_buras(self, mock_baseline):
        mock_baseline.return_value = 0.0
        rows = run_pipeline(3, "", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, StringIO())
        stt = next(r for r in rows if r["parishName"] == "StTammany")
        self.assertFalse(stt["isDirectHit"])
        self.assertAlmostEqual(stt["maxSurgeFt"], 2.56, places=2)
        self.assertEqual(stt["surgeCategory"], "MINIMAL")

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_all_indirect_from_mobile(self, mock_baseline):
        mock_baseline.return_value = 0.0
        rows = run_pipeline(3, "", LANDFALL_MOBILE_LON, LANDFALL_MOBILE_LAT, StringIO())
        for row in rows:
            self.assertFalse(row["isDirectHit"],
                             msg=f"{row['parishName']} should be indirect from Mobile")

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_baseline_water_level_included_in_output(self, mock_baseline):
        mock_baseline.return_value = 0.38
        rows = run_pipeline(1, "", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, StringIO())
        for row in rows:
            self.assertAlmostEqual(row["baselineWaterLevelFt"], 0.38, places=2)

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_coops_unavailable_still_produces_output(self, mock_baseline):
        """If CO-OPS fails (returns 0.0 baseline), the pipeline still runs."""
        mock_baseline.return_value = 0.0
        rows = run_pipeline(3, "FC-002", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, StringIO())
        self.assertEqual(len(rows), 5)

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_forecast_id_threaded_through_all_rows(self, mock_baseline):
        mock_baseline.return_value = 0.0
        rows = run_pipeline(2, "AL142024_ADV015",
                            LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, StringIO())
        for row in rows:
            self.assertEqual(row["forecastId"], "AL142024_ADV015")

    @patch("noaa_slosh.fetch_baseline_water_level")
    def test_storm_category_recorded_in_output(self, mock_baseline):
        mock_baseline.return_value = 0.0
        rows = run_pipeline(4, "", LANDFALL_BURAS_LON, LANDFALL_BURAS_LAT, StringIO())
        for row in rows:
            self.assertEqual(row["stormCategory"], 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
