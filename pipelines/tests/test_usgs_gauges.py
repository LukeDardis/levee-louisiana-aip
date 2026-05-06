"""
Unit tests for pipelines/usgs_gauges.py
"""

import csv
import io
import sys
import unittest
from io import StringIO
from unittest.mock import patch

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent))

from usgs_gauges import (
    GAUGE_CONFIG,
    PLAUSIBLE_MAX_FT,
    USGSFetchError,
    enrich_reading,
    fetch_waterml_response,
    parse_waterml_response,
    run_pipeline,
    CSV_COLUMNS,
)


# ── Sample WaterML2 fixture ───────────────────────────────────────────────────
# Minimal but structurally valid WaterML2 response matching real USGS NWIS output.
# Values: Mississippi=4.5 ft, Pontchartrain=1.2 ft, IHNC=1.8 ft
# All well below their flood stages — the "normal operations" baseline.

SAMPLE_WATERML2_ALL_HEALTHY = """\
<?xml version="1.0" encoding="UTF-8"?>
<wml2:Collection
    xmlns:wml2="http://www.opengis.net/waterml/2.0"
    xmlns:gml="http://www.opengis.net/gml/3.2"
    xmlns:om="http://www.opengis.net/om/2.0"
    xmlns:xlink="http://www.w3.org/1999/xlink">
  <wml2:observationMember>
    <om:OM_Observation gml:id="obs.07374000.00065.00000">
      <om:observedProperty
          xlink:href="http://waterdata.usgs.gov/nwis?pcode=00065"
          xlink:title="Gage height, ft"/>
      <om:featureOfInterest>
        <wml2:MonitoringPoint gml:id="mp1">
          <gml:identifier codeSpace="https://waterdata.usgs.gov/nwis/site">07374000</gml:identifier>
          <gml:name>Mississippi River at New Orleans, LA</gml:name>
        </wml2:MonitoringPoint>
      </om:featureOfInterest>
      <om:result>
        <wml2:MeasurementTimeseries gml:id="ts1">
          <wml2:point>
            <wml2:MeasurementTVP>
              <wml2:time>2023-08-29T12:00:00+00:00</wml2:time>
              <wml2:value>4.5</wml2:value>
            </wml2:MeasurementTVP>
          </wml2:point>
        </wml2:MeasurementTimeseries>
      </om:result>
    </om:OM_Observation>
  </wml2:observationMember>
  <wml2:observationMember>
    <om:OM_Observation gml:id="obs.073745257.00065.00000">
      <om:observedProperty
          xlink:href="http://waterdata.usgs.gov/nwis?pcode=00065"
          xlink:title="Gage height, ft"/>
      <om:featureOfInterest>
        <wml2:MonitoringPoint gml:id="mp2">
          <gml:identifier codeSpace="https://waterdata.usgs.gov/nwis/site">073745257</gml:identifier>
          <gml:name>Lake Pontchartrain at Lakefront Airport, LA</gml:name>
        </wml2:MonitoringPoint>
      </om:featureOfInterest>
      <om:result>
        <wml2:MeasurementTimeseries gml:id="ts2">
          <wml2:point>
            <wml2:MeasurementTVP>
              <wml2:time>2023-08-29T12:00:00+00:00</wml2:time>
              <wml2:value>1.2</wml2:value>
            </wml2:MeasurementTVP>
          </wml2:point>
        </wml2:MeasurementTimeseries>
      </om:result>
    </om:OM_Observation>
  </wml2:observationMember>
  <wml2:observationMember>
    <om:OM_Observation gml:id="obs.07374525.00065.00000">
      <om:observedProperty
          xlink:href="http://waterdata.usgs.gov/nwis?pcode=00065"
          xlink:title="Gage height, ft"/>
      <om:featureOfInterest>
        <wml2:MonitoringPoint gml:id="mp3">
          <gml:identifier codeSpace="https://waterdata.usgs.gov/nwis/site">07374525</gml:identifier>
          <gml:name>Inner Harbor Navigation Canal at New Orleans, LA</gml:name>
        </wml2:MonitoringPoint>
      </om:featureOfInterest>
      <om:result>
        <wml2:MeasurementTimeseries gml:id="ts3">
          <wml2:point>
            <wml2:MeasurementTVP>
              <wml2:time>2023-08-29T12:00:00+00:00</wml2:time>
              <wml2:value>1.8</wml2:value>
            </wml2:MeasurementTVP>
          </wml2:point>
        </wml2:MeasurementTimeseries>
      </om:result>
    </om:OM_Observation>
  </wml2:observationMember>
</wml2:Collection>
"""

# Mississippi at 18.2 ft — above 17.0 ft flood stage
SAMPLE_WATERML2_MISSISSIPPI_FLOOD = SAMPLE_WATERML2_ALL_HEALTHY.replace(
    "<wml2:value>4.5</wml2:value>",
    "<wml2:value>18.2</wml2:value>",
)

# Mississippi at 45 ft — sensor error territory
SAMPLE_WATERML2_SENSOR_ERROR = SAMPLE_WATERML2_ALL_HEALTHY.replace(
    "<wml2:value>4.5</wml2:value>",
    "<wml2:value>45.0</wml2:value>",
)


# ── Test: WaterML2 parsing against hardcoded XML ──────────────────────────────

class TestWaterMLParsing(unittest.TestCase):

    def setUp(self):
        self.readings = parse_waterml_response(SAMPLE_WATERML2_ALL_HEALTHY)

    def test_parses_three_observations(self):
        self.assertEqual(len(self.readings), 3)

    def test_site_codes_extracted(self):
        codes = {r["site_code"] for r in self.readings}
        self.assertEqual(codes, {"07374000", "073745257", "07374525"})

    def test_mississippi_gauge_height(self):
        ms = next(r for r in self.readings if r["site_code"] == "07374000")
        self.assertEqual(ms["gauge_height_ft"], 4.5)

    def test_pontchartrain_gauge_height(self):
        pt = next(r for r in self.readings if r["site_code"] == "073745257")
        self.assertEqual(pt["gauge_height_ft"], 1.2)

    def test_ihnc_gauge_height(self):
        ihnc = next(r for r in self.readings if r["site_code"] == "07374525")
        self.assertEqual(ihnc["gauge_height_ft"], 1.8)

    def test_site_names_extracted(self):
        ms = next(r for r in self.readings if r["site_code"] == "07374000")
        self.assertIn("Mississippi", ms["site_name"])

    def test_measured_at_extracted(self):
        ms = next(r for r in self.readings if r["site_code"] == "07374000")
        self.assertEqual(ms["measured_at"], "2023-08-29T12:00:00+00:00")

    def test_param_code_is_00065(self):
        for r in self.readings:
            self.assertEqual(r["param_code"], "00065",
                             f"Expected 00065 for site {r['site_code']}")

    def test_malformed_xml_raises_usgs_fetch_error(self):
        with self.assertRaises(USGSFetchError) as ctx:
            parse_waterml_response("<unclosed>")
        self.assertIn("not well-formed", str(ctx.exception))

    def test_empty_features_returns_empty_list(self):
        empty_xml = """\
<?xml version="1.0" encoding="UTF-8"?>
<wml2:Collection xmlns:wml2="http://www.opengis.net/waterml/2.0"
                 xmlns:gml="http://www.opengis.net/gml/3.2"
                 xmlns:om="http://www.opengis.net/om/2.0"
                 xmlns:xlink="http://www.w3.org/1999/xlink">
</wml2:Collection>
"""
        result = parse_waterml_response(empty_xml)
        self.assertEqual(result, [])

    def test_observation_missing_monitoring_point_is_skipped(self):
        """An OM_Observation without a MonitoringPoint is skipped gracefully."""
        broken_xml = """\
<?xml version="1.0" encoding="UTF-8"?>
<wml2:Collection xmlns:wml2="http://www.opengis.net/waterml/2.0"
                 xmlns:gml="http://www.opengis.net/gml/3.2"
                 xmlns:om="http://www.opengis.net/om/2.0"
                 xmlns:xlink="http://www.w3.org/1999/xlink">
  <wml2:observationMember>
    <om:OM_Observation gml:id="obs.bad.00065.00000">
      <om:observedProperty xlink:href="http://waterdata.usgs.gov/nwis?pcode=00065"/>
      <om:result>
        <wml2:MeasurementTimeseries gml:id="ts.bad">
          <wml2:point>
            <wml2:MeasurementTVP>
              <wml2:time>2023-08-29T12:00:00+00:00</wml2:time>
              <wml2:value>5.0</wml2:value>
            </wml2:MeasurementTVP>
          </wml2:point>
        </wml2:MeasurementTimeseries>
      </om:result>
    </om:OM_Observation>
  </wml2:observationMember>
</wml2:Collection>
"""
        result = parse_waterml_response(broken_xml)
        self.assertEqual(result, [])

    def test_gml_id_fallback_extracts_param_code(self):
        """When xlink:href is absent, param code falls back to gml:id split."""
        xml_no_href = """\
<?xml version="1.0" encoding="UTF-8"?>
<wml2:Collection xmlns:wml2="http://www.opengis.net/waterml/2.0"
                 xmlns:gml="http://www.opengis.net/gml/3.2"
                 xmlns:om="http://www.opengis.net/om/2.0"
                 xmlns:xlink="http://www.w3.org/1999/xlink">
  <wml2:observationMember>
    <om:OM_Observation gml:id="obs.07374000.00065.00000">
      <om:featureOfInterest>
        <wml2:MonitoringPoint gml:id="mp1">
          <gml:identifier codeSpace="">07374000</gml:identifier>
          <gml:name>Mississippi River at New Orleans, LA</gml:name>
        </wml2:MonitoringPoint>
      </om:featureOfInterest>
      <om:result>
        <wml2:MeasurementTimeseries gml:id="ts1">
          <wml2:point>
            <wml2:MeasurementTVP>
              <wml2:time>2023-08-29T12:00:00+00:00</wml2:time>
              <wml2:value>3.1</wml2:value>
            </wml2:MeasurementTVP>
          </wml2:point>
        </wml2:MeasurementTimeseries>
      </om:result>
    </om:OM_Observation>
  </wml2:observationMember>
</wml2:Collection>
"""
        results = parse_waterml_response(xml_no_href)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["param_code"], "00065")

    def test_multiple_tvp_returns_latest(self):
        """When multiple time-value pairs exist, the last one is used."""
        multi_tvp_xml = """\
<?xml version="1.0" encoding="UTF-8"?>
<wml2:Collection xmlns:wml2="http://www.opengis.net/waterml/2.0"
                 xmlns:gml="http://www.opengis.net/gml/3.2"
                 xmlns:om="http://www.opengis.net/om/2.0"
                 xmlns:xlink="http://www.w3.org/1999/xlink">
  <wml2:observationMember>
    <om:OM_Observation gml:id="obs.07374000.00065.00000">
      <om:observedProperty xlink:href="http://waterdata.usgs.gov/nwis?pcode=00065"/>
      <om:featureOfInterest>
        <wml2:MonitoringPoint gml:id="mp1">
          <gml:identifier codeSpace="">07374000</gml:identifier>
          <gml:name>Mississippi River at New Orleans, LA</gml:name>
        </wml2:MonitoringPoint>
      </om:featureOfInterest>
      <om:result>
        <wml2:MeasurementTimeseries gml:id="ts1">
          <wml2:point>
            <wml2:MeasurementTVP>
              <wml2:time>2023-08-29T10:00:00+00:00</wml2:time>
              <wml2:value>4.1</wml2:value>
            </wml2:MeasurementTVP>
          </wml2:point>
          <wml2:point>
            <wml2:MeasurementTVP>
              <wml2:time>2023-08-29T11:00:00+00:00</wml2:time>
              <wml2:value>4.3</wml2:value>
            </wml2:MeasurementTVP>
          </wml2:point>
          <wml2:point>
            <wml2:MeasurementTVP>
              <wml2:time>2023-08-29T12:00:00+00:00</wml2:time>
              <wml2:value>4.6</wml2:value>
            </wml2:MeasurementTVP>
          </wml2:point>
        </wml2:MeasurementTimeseries>
      </om:result>
    </om:OM_Observation>
  </wml2:observationMember>
</wml2:Collection>
"""
        results = parse_waterml_response(multi_tvp_xml)
        self.assertEqual(results[0]["gauge_height_ft"], 4.6)
        self.assertEqual(results[0]["measured_at"], "2023-08-29T12:00:00+00:00")


# ── Test: flood stage detection ───────────────────────────────────────────────

class TestFloodStageDetection(unittest.TestCase):

    def _raw(self, site_code: str, height: float) -> dict:
        return {
            "site_code":       site_code,
            "site_name":       "Test Site",
            "gauge_height_ft": height,
            "measured_at":     "2023-08-29T12:00:00+00:00",
            "param_code":      "00065",
        }

    def test_mississippi_below_flood_stage(self):
        row = enrich_reading(self._raw("07374000", 4.5))
        self.assertFalse(row["floodStageExceeded"])
        self.assertFalse(row["sensorError"])

    def test_mississippi_at_18_2_ft_exceeds_flood_stage(self):
        """18.2 ft > 17.0 ft flood stage for Mississippi."""
        row = enrich_reading(self._raw("07374000", 18.2))
        self.assertTrue(row["floodStageExceeded"])
        self.assertFalse(row["sensorError"])

    def test_mississippi_exactly_at_flood_stage_does_not_exceed(self):
        """17.0 ft == flood stage; exceeded requires strictly greater than."""
        row = enrich_reading(self._raw("07374000", 17.0))
        self.assertFalse(row["floodStageExceeded"])

    def test_pontchartrain_exceeds_flood_stage(self):
        """3.5 ft > 3.0 ft flood stage for Pontchartrain."""
        row = enrich_reading(self._raw("073745257", 3.5))
        self.assertTrue(row["floodStageExceeded"])

    def test_ihnc_exceeds_flood_stage(self):
        """6.2 ft > 5.0 ft flood stage for IHNC."""
        row = enrich_reading(self._raw("07374525", 6.2))
        self.assertTrue(row["floodStageExceeded"])

    def test_flood_stage_suppressed_on_sensor_error(self):
        """A physically implausible reading must not trigger flood stage alert."""
        row = enrich_reading(self._raw("07374000", 45.0))
        self.assertFalse(row["floodStageExceeded"])
        self.assertTrue(row["sensorError"])


# ── Test: sensor error flagging ───────────────────────────────────────────────

class TestSensorError(unittest.TestCase):

    def _raw(self, site_code: str, height: float) -> dict:
        return {
            "site_code":       site_code,
            "site_name":       "Test Site",
            "gauge_height_ft": height,
            "measured_at":     "2023-08-29T12:00:00+00:00",
            "param_code":      "00065",
        }

    def test_45_ft_flagged_as_sensor_error(self):
        with patch("sys.stderr", io.StringIO()):
            row = enrich_reading(self._raw("07374000", 45.0))
        self.assertTrue(row["sensorError"])

    def test_exactly_30_ft_is_not_an_error(self):
        """30.0 ft is the threshold; the flag triggers strictly above it."""
        row = enrich_reading(self._raw("07374000", PLAUSIBLE_MAX_FT))
        self.assertFalse(row["sensorError"])

    def test_30_1_ft_is_sensor_error(self):
        with patch("sys.stderr", io.StringIO()):
            row = enrich_reading(self._raw("07374000", 30.1))
        self.assertTrue(row["sensorError"])

    def test_sensor_error_emits_warning_to_stderr(self):
        captured = io.StringIO()
        with patch("sys.stderr", captured):
            enrich_reading(self._raw("07374525", 45.0))
        captured.seek(0)
        self.assertIn("WARNING", captured.read())

    def test_normal_reading_no_stderr_output(self):
        captured = io.StringIO()
        with patch("sys.stderr", captured):
            enrich_reading(self._raw("07374000", 4.5))
        captured.seek(0)
        self.assertEqual(captured.read(), "")


# ── Test: deviation from normal ───────────────────────────────────────────────

class TestDeviationFromNormal(unittest.TestCase):

    def _raw(self, site_code: str, height: float) -> dict:
        return {
            "site_code":       site_code,
            "site_name":       "Test",
            "gauge_height_ft": height,
            "measured_at":     "2023-08-29T12:00:00+00:00",
            "param_code":      "00065",
        }

    def test_mississippi_deviation(self):
        # normal avg = 4.2 ft; reading = 4.5 ft → deviation = +0.3
        row = enrich_reading(self._raw("07374000", 4.5))
        self.assertAlmostEqual(row["deviationFromNormal"], 0.3, places=2)

    def test_pontchartrain_deviation(self):
        # normal avg = 0.8 ft; reading = 1.2 ft → deviation = +0.4
        row = enrich_reading(self._raw("073745257", 1.2))
        self.assertAlmostEqual(row["deviationFromNormal"], 0.4, places=2)

    def test_ihnc_deviation(self):
        # normal avg = 1.1 ft; reading = 1.8 ft → deviation = +0.7
        row = enrich_reading(self._raw("07374525", 1.8))
        self.assertAlmostEqual(row["deviationFromNormal"], 0.7, places=2)

    def test_negative_deviation(self):
        # below normal: Mississippi at 3.0 ft → deviation = -1.2
        row = enrich_reading(self._raw("07374000", 3.0))
        self.assertAlmostEqual(row["deviationFromNormal"], -1.2, places=2)

    def test_flood_deviation(self):
        # Mississippi at 18.2 ft → deviation = +14.0
        row = enrich_reading(self._raw("07374000", 18.2))
        self.assertAlmostEqual(row["deviationFromNormal"], 14.0, places=2)


# ── Test: parish mapping ──────────────────────────────────────────────────────

class TestParishMapping(unittest.TestCase):

    def _raw(self, site_code: str) -> dict:
        return {
            "site_code":       site_code,
            "site_name":       "Test",
            "gauge_height_ft": 2.0,
            "measured_at":     "2023-08-29T12:00:00+00:00",
            "param_code":      "00065",
        }

    def test_mississippi_maps_to_orleans(self):
        row = enrich_reading(self._raw("07374000"))
        self.assertEqual(row["parishIds"], "Orleans")

    def test_pontchartrain_maps_to_orleans_and_st_tammany(self):
        row = enrich_reading(self._raw("073745257"))
        self.assertEqual(row["parishIds"], "Orleans|StTammany")

    def test_ihnc_maps_to_orleans_and_st_bernard(self):
        row = enrich_reading(self._raw("07374525"))
        self.assertEqual(row["parishIds"], "Orleans|StBernard")

    def test_unknown_site_has_empty_parish_ids(self):
        raw = {
            "site_code": "99999999", "site_name": "Unknown",
            "gauge_height_ft": 2.0, "measured_at": "2023-08-29T00:00:00+00:00",
            "param_code": "00065",
        }
        row = enrich_reading(raw)
        self.assertEqual(row["parishIds"], "")


# ── Test: run_pipeline integration ───────────────────────────────────────────

class TestRunPipeline(unittest.TestCase):

    @patch("usgs_gauges.fetch_waterml_response")
    def test_normal_three_gauges_healthy(self, mock_fetch):
        """All 3 gauges healthy: 3 rows, correct values, no flood, no sensor errors."""
        mock_fetch.return_value = SAMPLE_WATERML2_ALL_HEALTHY
        out = StringIO()
        rows = run_pipeline(out)

        self.assertEqual(len(rows), 3)
        ms = next(r for r in rows if r["siteCode"] == "07374000")
        self.assertEqual(ms["gaugeHeightFt"], 4.5)
        self.assertFalse(ms["floodStageExceeded"])
        self.assertFalse(ms["sensorError"])
        self.assertAlmostEqual(ms["deviationFromNormal"], 0.3, places=2)

    @patch("usgs_gauges.fetch_waterml_response")
    def test_mississippi_flood_stage_exceeded(self, mock_fetch):
        """Mississippi at 18.2 ft triggers floodStageExceeded for that gauge only."""
        mock_fetch.return_value = SAMPLE_WATERML2_MISSISSIPPI_FLOOD
        rows = run_pipeline(StringIO())

        ms = next(r for r in rows if r["siteCode"] == "07374000")
        pt = next(r for r in rows if r["siteCode"] == "073745257")

        self.assertTrue(ms["floodStageExceeded"])
        self.assertFalse(ms["sensorError"])
        self.assertFalse(pt["floodStageExceeded"])  # Pontchartrain unaffected

    @patch("usgs_gauges.fetch_waterml_response")
    def test_sensor_error_45_ft(self, mock_fetch):
        """Mississippi at 45 ft: sensorError=True, floodStageExceeded=False."""
        mock_fetch.return_value = SAMPLE_WATERML2_SENSOR_ERROR
        with patch("sys.stderr", io.StringIO()):
            rows = run_pipeline(StringIO())

        ms = next(r for r in rows if r["siteCode"] == "07374000")
        self.assertTrue(ms["sensorError"])
        self.assertFalse(ms["floodStageExceeded"])
        self.assertEqual(ms["gaugeHeightFt"], 45.0)

    @patch("usgs_gauges.fetch_waterml_response")
    def test_api_unavailability_raises_error_with_retry_guidance(self, mock_fetch):
        """API unavailability propagates as USGSFetchError with retry guidance."""
        mock_fetch.side_effect = USGSFetchError(
            "USGS NWIS API timed out after 20s. "
            "Check https://waterservices.usgs.gov/ for service status "
            "or retry in 60 seconds."
        )
        with self.assertRaises(USGSFetchError) as ctx:
            run_pipeline()
        self.assertIn("retry", str(ctx.exception).lower())

    @patch("usgs_gauges.fetch_waterml_response")
    def test_csv_has_all_required_columns(self, mock_fetch):
        """CSV output header matches the full CSV_COLUMNS specification."""
        mock_fetch.return_value = SAMPLE_WATERML2_ALL_HEALTHY
        out = StringIO()
        run_pipeline(out)
        out.seek(0)

        reader = csv.DictReader(out)
        rows = list(reader)
        self.assertEqual(len(rows), 3)
        for col in CSV_COLUMNS:
            self.assertIn(col, rows[0], f"Missing CSV column: {col}")

    @patch("usgs_gauges.fetch_waterml_response")
    def test_gauge_ids_are_unique(self, mock_fetch):
        """Each row gets a distinct gaugeId UUID."""
        import uuid as _uuid
        mock_fetch.return_value = SAMPLE_WATERML2_ALL_HEALTHY
        rows = run_pipeline(StringIO())

        ids = [r["gaugeId"] for r in rows]
        self.assertEqual(len(ids), len(set(ids)))
        for gid in ids:
            _uuid.UUID(gid)  # raises if not a valid UUID

    @patch("usgs_gauges.fetch_waterml_response")
    def test_malformed_xml_raises_usgs_fetch_error(self, mock_fetch):
        """A completely malformed API response raises USGSFetchError."""
        mock_fetch.return_value = "this is not xml <<<"
        with self.assertRaises(USGSFetchError):
            run_pipeline()


if __name__ == "__main__":
    unittest.main(verbosity=2)
