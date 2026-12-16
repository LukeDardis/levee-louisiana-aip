"""
Unit tests for pipelines/army_corps_levee.py
"""

import csv
import io
import json
import sys
import unittest
from io import StringIO
from unittest.mock import patch

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent))

from army_corps_levee import (
    FALLBACK_SEGMENTS,
    PARISHES,
    SEGMENT_CSV_COLUMNS,
    VULNERABILITY_CSV_COLUMNS,
    USACEFetchError,
    compute_vulnerability_scores,
    map_to_parish,
    map_usace_status,
    parse_usace_features,
    run_pipeline,
    parishes_from_counties,
    fetch_usace_response,
    NLD_SYSTEM_ROUTES_URL,
)


# ── Sample API response fixture ───────────────────────────────────────────────
# Minimal but structurally representative GeoJSON FeatureCollection.
# Two segments: one Orleans (Intact), one St. Bernard (Needs Accreditation).

SAMPLE_USACE_RESPONSE = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "id": "test-001",
            "geometry": {
                "type": "LineString",
                "coordinates": [[-90.03, 29.96], [-90.01, 29.98]],
            },
            "properties": {
                "name":               "Orleans Test Levee",
                "systemId":           "TEST-001",
                "leveeStatus":        "Accredited",
                "designElevationFt":  14.0,
                "lastInspectionDate": "2023-01-15",
            },
        },
        {
            "type": "Feature",
            "id": "test-002",
            "geometry": {
                "type": "LineString",
                "coordinates": [[-89.82, 29.86], [-89.78, 29.90]],
            },
            "properties": {
                "name":               "St. Bernard Test Levee",
                "systemId":           "TEST-002",
                "leveeStatus":        "Needs Accreditation",
                "designElevationFt":  11.5,
                "lastInspectionDate": "2022-06-01",
            },
        },
    ],
}


# ── Test: status mapping ──────────────────────────────────────────────────────

class TestStatusMapping(unittest.TestCase):

    def test_accredited_maps_to_intact(self):
        self.assertEqual(map_usace_status("Accredited"), "Intact")

    def test_provisionally_accredited_maps_to_intact(self):
        self.assertEqual(map_usace_status("Provisionally Accredited"), "Intact")

    def test_needs_accreditation_maps_to_compromised(self):
        self.assertEqual(map_usace_status("Needs Accreditation"), "Compromised")

    def test_not_accredited_maps_to_compromised(self):
        self.assertEqual(map_usace_status("Not Accredited"), "Compromised")

    def test_de_accredited_maps_to_compromised(self):
        self.assertEqual(map_usace_status("De-Accredited"), "Compromised")

    def test_breached_maps_to_breached(self):
        self.assertEqual(map_usace_status("Breached"), "Breached")

    def test_overtopped_maps_to_overtopped(self):
        self.assertEqual(map_usace_status("Overtopped"), "Overtopped")

    def test_case_insensitive(self):
        self.assertEqual(map_usace_status("ACCREDITED"), "Intact")
        self.assertEqual(map_usace_status("needs accreditation"), "Compromised")

    def test_unknown_status_defaults_to_intact(self):
        self.assertEqual(map_usace_status("Some Unknown Status"), "Intact")

    def test_empty_string_defaults_to_intact(self):
        self.assertEqual(map_usace_status(""), "Intact")


# ── Test: parish mapping ──────────────────────────────────────────────────────

class TestMapToParish(unittest.TestCase):

    def test_point_inside_orleans_bbox(self):
        # (-90.03, 29.97) is well inside Orleans bbox
        self.assertEqual(map_to_parish(-90.03, 29.97), "Orleans")

    def test_point_inside_st_bernard_bbox(self):
        # (-89.80, 29.88) is well inside StBernard bbox
        self.assertEqual(map_to_parish(-89.80, 29.88), "StBernard")

    def test_point_inside_jefferson_bbox(self):
        # (-90.25, 29.80) is well inside Jefferson bbox
        self.assertEqual(map_to_parish(-90.25, 29.80), "Jefferson")

    def test_point_inside_plaquemines_bbox(self):
        # (-89.75, 29.40) is well inside Plaquemines bbox
        self.assertEqual(map_to_parish(-89.75, 29.40), "Plaquemines")

    def test_point_inside_st_tammany_bbox(self):
        # (-89.80, 30.40) is well inside StTammany bbox
        self.assertEqual(map_to_parish(-89.80, 30.40), "StTammany")

    def test_point_outside_all_bboxes_returns_nearest(self):
        # Far offshore: should not raise, returns something in PARISHES
        result = map_to_parish(-91.0, 29.0)
        self.assertIn(result, PARISHES)

    def test_segment_midpoint_maps_to_correct_parish(self):
        # Orleans feature midpoint from SAMPLE_USACE_RESPONSE: mid of [[-90.03,29.96],[-90.01,29.98]]
        # midpoint coord index 1//2=0 → (-90.03, 29.96) → inside Orleans
        self.assertEqual(map_to_parish(-90.03, 29.96), "Orleans")


# ── Test: parse_usace_features ────────────────────────────────────────────────

class TestParseUsaceFeatures(unittest.TestCase):

    def setUp(self):
        self.segments = parse_usace_features(SAMPLE_USACE_RESPONSE)

    def test_parses_two_segments(self):
        self.assertEqual(len(self.segments), 2)

    def test_orleans_segment_extracted(self):
        orleans = next(s for s in self.segments if s["parishId"] == "Orleans")
        self.assertEqual(orleans["segmentName"], "Orleans Test Levee")
        self.assertEqual(orleans["systemId"], "TEST-001")
        self.assertEqual(orleans["designElevationFt"], 14.0)
        self.assertEqual(orleans["status"], "Intact")
        self.assertEqual(orleans["lastInspectionDate"], "2023-01-15")

    def test_st_bernard_segment_maps_compromised(self):
        stb = next(s for s in self.segments if s["parishId"] == "StBernard")
        self.assertEqual(stb["status"], "Compromised")
        self.assertEqual(stb["designElevationFt"], 11.5)

    def test_geometry_stored_as_json_string(self):
        seg = self.segments[0]
        geom = json.loads(seg["geometryJson"])
        self.assertEqual(geom["type"], "LineString")
        self.assertIn("coordinates", geom)

    def test_segment_id_is_unique_uuid(self):
        import uuid as _uuid
        ids = [s["segmentId"] for s in self.segments]
        self.assertEqual(len(set(ids)), len(ids))
        for sid in ids:
            _uuid.UUID(sid)  # raises if not valid UUID

    def test_empty_features_returns_empty_list(self):
        self.assertEqual(parse_usace_features({"features": []}), [])

    def test_accepts_bare_feature_list(self):
        segs = parse_usace_features(SAMPLE_USACE_RESPONSE["features"])
        self.assertEqual(len(segs), 2)

    def test_accepts_results_wrapped_format(self):
        wrapped = {"results": SAMPLE_USACE_RESPONSE["features"]}
        segs = parse_usace_features(wrapped)
        self.assertEqual(len(segs), 2)

    def test_malformed_feature_skipped_gracefully(self):
        bad_data = {
            "features": [
                None,  # not a dict
                SAMPLE_USACE_RESPONSE["features"][0],  # valid
            ]
        }
        segs = parse_usace_features(bad_data)
        self.assertEqual(len(segs), 1)

    def test_alternate_field_names_extracted(self):
        """Parser handles LEVEE_NAME, LEVEE_STATUS, etc. from older NLD responses."""
        alt_format = {
            "features": [{
                "type": "Feature",
                "id": "alt-001",
                "geometry": {"type": "LineString",
                             "coordinates": [[-90.03, 29.96], [-90.01, 29.98]]},
                "properties": {
                    "LEVEE_NAME":          "Alt Name Levee",
                    "SYSTEM_ID":           "ALT-SYS",
                    "LEVEE_STATUS":        "De-Accredited",
                    "DESIGN_ELEVATION":    9.5,
                    "LAST_INSP_DATE":      "2021-03-01",
                },
            }]
        }
        segs = parse_usace_features(alt_format)
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0]["segmentName"], "Alt Name Levee")
        self.assertEqual(segs[0]["status"], "Compromised")
        self.assertEqual(segs[0]["designElevationFt"], 9.5)


# ── Test: vulnerability scoring ───────────────────────────────────────────────

class TestVulnerabilityScoring(unittest.TestCase):

    def _segs(self, parish_statuses: list[tuple[str, str]]) -> list[dict]:
        return [
            {"parishId": p, "status": s}
            for p, s in parish_statuses
        ]

    def test_all_intact_scores_zero(self):
        segs = self._segs([("Orleans", "Intact"), ("Orleans", "Intact")])
        rows = compute_vulnerability_scores(segs)
        orleans_row = next(r for r in rows if r["parishName"] == "Orleans")
        self.assertEqual(orleans_row["leveeVulnerabilityScore"], 0.0)

    def test_all_breached_scores_one(self):
        segs = self._segs([
            ("Jefferson", "Breached"),
            ("Jefferson", "Breached"),
        ])
        rows = compute_vulnerability_scores(segs)
        jeff = next(r for r in rows if r["parishName"] == "Jefferson")
        self.assertEqual(jeff["leveeVulnerabilityScore"], 1.0)

    def test_half_compromised_scores_half(self):
        segs = self._segs([
            ("StBernard", "Intact"),
            ("StBernard", "Compromised"),
        ])
        rows = compute_vulnerability_scores(segs)
        stb = next(r for r in rows if r["parishName"] == "StBernard")
        self.assertAlmostEqual(stb["leveeVulnerabilityScore"], 0.5, places=4)

    def test_one_of_three_scores_third(self):
        segs = self._segs([
            ("Orleans", "Intact"),
            ("Orleans", "Intact"),
            ("Orleans", "Breached"),
        ])
        rows = compute_vulnerability_scores(segs)
        o = next(r for r in rows if r["parishName"] == "Orleans")
        self.assertAlmostEqual(o["leveeVulnerabilityScore"], 1 / 3, places=4)

    def test_parish_with_no_segments_scores_zero(self):
        rows = compute_vulnerability_scores([])
        for row in rows:
            self.assertEqual(row["leveeVulnerabilityScore"], 0.0)

    def test_all_five_parishes_always_present(self):
        rows = compute_vulnerability_scores([])
        parish_names = {r["parishName"] for r in rows}
        self.assertEqual(parish_names, set(PARISHES.keys()))

    def test_sample_response_scores(self):
        """Orleans=Intact, StBernard=Compromised → 0.0 and 1.0 respectively."""
        segs = parse_usace_features(SAMPLE_USACE_RESPONSE)
        rows = compute_vulnerability_scores(segs)
        by_name = {r["parishName"]: r for r in rows}

        self.assertEqual(by_name["Orleans"]["leveeVulnerabilityScore"], 0.0)
        self.assertEqual(by_name["StBernard"]["leveeVulnerabilityScore"], 1.0)
        self.assertEqual(by_name["Orleans"]["totalSegments"], 1)
        self.assertEqual(by_name["StBernard"]["nonIntactSegments"], 1)

    def test_overtopped_counts_as_non_intact(self):
        segs = self._segs([("Plaquemines", "Overtopped")])
        rows = compute_vulnerability_scores(segs)
        plaq = next(r for r in rows if r["parishName"] == "Plaquemines")
        self.assertEqual(plaq["leveeVulnerabilityScore"], 1.0)


# ── Test: fallback dataset ────────────────────────────────────────────────────

class TestFallbackDataset(unittest.TestCase):

    def test_fallback_has_eight_segments(self):
        self.assertEqual(len(FALLBACK_SEGMENTS), 8)

    def test_fallback_covers_all_five_parishes(self):
        parishes_covered = {s["parishId"] for s in FALLBACK_SEGMENTS}
        self.assertEqual(parishes_covered, set(PARISHES.keys()))

    def test_fallback_geometry_is_valid_json_linestring(self):
        for seg in FALLBACK_SEGMENTS:
            geom = json.loads(seg["geometryJson"])
            self.assertEqual(geom["type"], "LineString")
            self.assertIsInstance(geom["coordinates"], list)
            self.assertGreater(len(geom["coordinates"]), 0)

    def test_fallback_st_bernard_has_compromised_segment(self):
        stb_segs = [s for s in FALLBACK_SEGMENTS if s["parishId"] == "StBernard"]
        statuses = [s["status"] for s in stb_segs]
        self.assertIn("Compromised", statuses)

    def test_fallback_vulnerability_non_zero_for_st_bernard(self):
        rows = compute_vulnerability_scores(FALLBACK_SEGMENTS)
        stb = next(r for r in rows if r["parishName"] == "StBernard")
        self.assertGreater(stb["leveeVulnerabilityScore"], 0.0)


# ── Test: run_pipeline integration ───────────────────────────────────────────

class TestRunPipeline(unittest.TestCase):

    @patch("army_corps_levee.fetch_usace_response")
    def test_normal_api_response_produces_segments(self, mock_fetch):
        mock_fetch.return_value = SAMPLE_USACE_RESPONSE
        segs_out, vuln_out = StringIO(), StringIO()
        segments, vuln = run_pipeline(segs_out, vuln_out)

        self.assertEqual(len(segments), 2)
        self.assertEqual(len(vuln), 5)  # one row per parish

    @patch("army_corps_levee.fetch_usace_response")
    def test_api_failure_uses_fallback(self, mock_fetch):
        mock_fetch.side_effect = USACEFetchError("connection refused")
        with patch("sys.stderr", io.StringIO()):
            segs, vuln = run_pipeline(StringIO(), StringIO())

        self.assertEqual(len(segs), len(FALLBACK_SEGMENTS))

    @patch("army_corps_levee.fetch_usace_response")
    def test_api_returns_empty_features_uses_fallback(self, mock_fetch):
        mock_fetch.return_value = {"features": []}
        with patch("sys.stderr", io.StringIO()):
            segs, vuln = run_pipeline(StringIO(), StringIO())

        self.assertEqual(len(segs), len(FALLBACK_SEGMENTS))

    @patch("army_corps_levee.fetch_usace_response")
    def test_segment_csv_has_correct_columns(self, mock_fetch):
        mock_fetch.return_value = SAMPLE_USACE_RESPONSE
        segs_out = StringIO()
        run_pipeline(segs_out, StringIO())

        segs_out.seek(0)
        reader = csv.DictReader(segs_out)
        rows = list(reader)
        self.assertEqual(len(rows), 2)
        for col in SEGMENT_CSV_COLUMNS:
            self.assertIn(col, rows[0], f"Missing segment CSV column: {col}")

    @patch("army_corps_levee.fetch_usace_response")
    def test_vulnerability_csv_has_all_five_parishes(self, mock_fetch):
        mock_fetch.return_value = SAMPLE_USACE_RESPONSE
        vuln_out = StringIO()
        run_pipeline(StringIO(), vuln_out)

        vuln_out.seek(0)
        reader = csv.DictReader(vuln_out)
        rows = list(reader)
        self.assertEqual(len(rows), 5)
        for col in VULNERABILITY_CSV_COLUMNS:
            self.assertIn(col, rows[0], f"Missing vulnerability CSV column: {col}")
        parish_names = {r["parishName"] for r in rows}
        self.assertEqual(parish_names, set(PARISHES.keys()))

    @patch("army_corps_levee.fetch_usace_response")
    def test_fallback_warning_written_to_stderr(self, mock_fetch):
        mock_fetch.side_effect = USACEFetchError("timeout")
        captured = io.StringIO()
        with patch("sys.stderr", captured):
            run_pipeline(StringIO(), StringIO())
        captured.seek(0)
        self.assertIn("WARNING", captured.read())


# ── Test: real National Levee Database fields (snapshot 2026-12-16) ──────────

NLD_FIXTURE = (
    __import__("pathlib").Path(__file__).parent
    / "fixtures" / "nld_system_routes_metro_2026-12-16.json"
)


class TestNationalLeveeDatabase(unittest.TestCase):

    def setUp(self):
        self.data = json.loads(NLD_FIXTURE.read_text())

    def test_fema_ratings_map_to_ontology_status(self):
        self.assertEqual(map_usace_status("Accredited Levee System"), "Intact")
        self.assertEqual(
            map_usace_status("Provisionally Accredited Levee (PAL) System"), "Intact"
        )
        self.assertEqual(map_usace_status("Non-Accredited Levee System"), "Compromised")

    def test_counties_field_maps_to_metro_parishes(self):
        self.assertEqual(
            parishes_from_counties("Jefferson, Orleans, Plaquemines, St. Charles"),
            ["Jefferson", "Orleans", "Plaquemines"],
        )

    def test_county_outside_louisiana_is_ignored(self):
        self.assertEqual(parishes_from_counties("Jefferson, Lincoln", "Arkansas"), [])

    def test_snapshot_counts_systems_per_parish(self):
        rows = {r["parishName"]: r for r in compute_vulnerability_scores(
            parse_usace_features(self.data))}
        self.assertEqual(rows["Jefferson"]["totalSegments"], 9)
        self.assertEqual(rows["Jefferson"]["nonIntactSegments"], 6)
        self.assertEqual(rows["Plaquemines"]["nonIntactSegments"], 7)
        self.assertEqual(rows["Orleans"]["leveeVulnerabilityScore"], 0.2)

    def test_height_uses_average_then_maximum(self):
        segs = parse_usace_features(self.data)
        east_bank = next(s for s in segs if s["segmentName"] == "New Orleans East Bank")
        self.assertEqual(east_bank["designElevationFt"], 26.0)

    def test_multi_parish_system_counted_in_each_parish(self):
        segs = parse_usace_features(self.data)
        parishes = {s["parishId"] for s in segs if s["segmentName"] == "New Orleans East Bank"}
        self.assertEqual(parishes, {"Jefferson", "Orleans", "Plaquemines", "StBernard"})

    @patch("army_corps_levee.requests.get")
    def test_fetch_queries_nld_layer_as_geojson(self, mock_get):
        mock_get.return_value.json.return_value = {"features": []}
        fetch_usace_response()
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], NLD_SYSTEM_ROUTES_URL)
        self.assertEqual(kwargs["params"]["f"], "geojson")
        self.assertIn("FEMA_ACCREDITATION_RATING", kwargs["params"]["outFields"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
