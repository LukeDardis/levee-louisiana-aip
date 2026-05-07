/**
 * Unit tests for logic-functions/compounding_storm_flag.ts
 *
 * Key scenario: Laura (Aug 27) / Delta (Oct 9) 2020 — 43-day gap, used to
 * validate the 90-day window and linear degradation model.
 *
 * linearDegradation = max(0, 1 − daysSince / 180)
 * riskMultiplier    = 1 + degradation × baselineVuln × currentSurgeProb
 *   (only applied when daysSince ≤ 90)
 */

import {
  checkCompoundingStorm,
  daysBetween,
  computeLinearDegradation,
  COMPOUND_WINDOW_DAYS,
  RECOVERY_DAYS,
} from "../compounding_storm_flag";

// ── daysBetween ───────────────────────────────────────────────────────────────

describe("daysBetween", () => {
  test("Laura to Delta: 43 days", () => {
    expect(daysBetween("2020-08-27", "2020-10-09")).toBe(43);
  });

  test("same day = 0", () => {
    expect(daysBetween("2021-01-01", "2021-01-01")).toBe(0);
  });

  test("one day apart = 1", () => {
    expect(daysBetween("2021-06-01", "2021-06-02")).toBe(1);
  });

  test("exactly 90 days (Jan 1 to Mar 31, 2020 leap year)", () => {
    // Jan(31) + Feb(29) + Mar(30) = 90
    expect(daysBetween("2020-01-01", "2020-03-31")).toBe(90);
  });

  test("exactly 91 days (Jan 1 to Apr 1, 2020)", () => {
    // Jan(31) + Feb(29) + Mar(31) = 91
    expect(daysBetween("2020-01-01", "2020-04-01")).toBe(91);
  });

  test("180 days (full recovery period)", () => {
    // 2020 is a leap year; Jan 1 + 180 = Jun 29
    expect(daysBetween("2020-01-01", "2020-06-29")).toBe(180);
  });
});

// ── computeLinearDegradation ──────────────────────────────────────────────────

describe("computeLinearDegradation", () => {
  test("day 0 = 1.0 (fresh damage)", () => {
    expect(computeLinearDegradation(0)).toBe(1.0);
  });

  test("day 90 = 0.5 (half recovered)", () => {
    expect(computeLinearDegradation(90)).toBeCloseTo(0.5, 6);
  });

  test("day 180 = 0.0 (fully recovered)", () => {
    expect(computeLinearDegradation(180)).toBe(0.0);
  });

  test("day 43: Laura/Delta degradation ≈ 0.7611", () => {
    // 1 - 43/180 = 137/180
    expect(computeLinearDegradation(43)).toBeCloseTo(137 / 180, 4);
  });

  test("day > 180 clamped to 0", () => {
    expect(computeLinearDegradation(200)).toBe(0.0);
  });
});

// ── checkCompoundingStorm — main function ─────────────────────────────────────

describe("checkCompoundingStorm", () => {

  test("null priorStormDate → no compounding risk", () => {
    const result = checkCompoundingStorm({
      parishId: "Orleans",
      priorStormDate: null,
      priorStormCategory: 0,
      currentDate: "2021-08-29",
      baselineVulnerabilityScore: 0.5,
      currentSurgeProb: 0.8,
    });
    expect(result.hasCompoundingRisk).toBe(false);
    expect(result.riskMultiplier).toBe(1.0);
    expect(result.daysSincePriorStorm).toBeNull();
    expect(result.linearDegradation).toBe(0);
  });

  test("Laura/Delta (43 days): hasCompoundingRisk = true", () => {
    const result = checkCompoundingStorm({
      parishId: "StBernard",
      priorStormDate: "2020-08-27",
      priorStormCategory: 4,
      currentDate: "2020-10-09",
      baselineVulnerabilityScore: 0.5,
      currentSurgeProb: 0.8,
    });
    expect(result.hasCompoundingRisk).toBe(true);
    expect(result.daysSincePriorStorm).toBe(43);
  });

  test("Laura/Delta: linearDegradation ≈ 0.7611", () => {
    const result = checkCompoundingStorm({
      parishId: "StBernard",
      priorStormDate: "2020-08-27",
      priorStormCategory: 4,
      currentDate: "2020-10-09",
      baselineVulnerabilityScore: 0.5,
      currentSurgeProb: 0.8,
    });
    expect(result.linearDegradation).toBeCloseTo(137 / 180, 3);
  });

  test("Laura/Delta: riskMultiplier ≈ 1.3044", () => {
    // 1 + (137/180) × 0.5 × 0.8 = 1 + 54.8/180 = 1 + 0.30444
    const result = checkCompoundingStorm({
      parishId: "StBernard",
      priorStormDate: "2020-08-27",
      priorStormCategory: 4,
      currentDate: "2020-10-09",
      baselineVulnerabilityScore: 0.5,
      currentSurgeProb: 0.8,
    });
    const expected = 1 + (137 / 180) * 0.5 * 0.8;
    expect(result.riskMultiplier).toBeCloseTo(expected, 3);
  });

  test("95-day gap: outside 90-day window → no compounding", () => {
    // Aug 27 → Nov 30: 4+30+31+30 = 95 days
    const result = checkCompoundingStorm({
      parishId: "Orleans",
      priorStormDate: "2020-08-27",
      priorStormCategory: 4,
      currentDate: "2020-11-30",
      baselineVulnerabilityScore: 0.5,
      currentSurgeProb: 0.8,
    });
    expect(result.daysSincePriorStorm).toBe(95);
    expect(result.hasCompoundingRisk).toBe(false);
    expect(result.riskMultiplier).toBe(1.0);
  });

  test("exactly 90-day boundary: hasCompoundingRisk = true", () => {
    const result = checkCompoundingStorm({
      parishId: "Jefferson",
      priorStormDate: "2020-01-01",
      priorStormCategory: 3,
      currentDate: "2020-03-31",  // 90 days later (leap year: Jan31+Feb29+Mar30)
      baselineVulnerabilityScore: 0.4,
      currentSurgeProb: 0.6,
    });
    expect(result.daysSincePriorStorm).toBe(90);
    expect(result.hasCompoundingRisk).toBe(true);
    // riskMultiplier = 1 + 0.5×0.4×0.6 = 1.12
    expect(result.riskMultiplier).toBeCloseTo(1.12, 4);
  });

  test("exactly 91-day boundary: hasCompoundingRisk = false", () => {
    const result = checkCompoundingStorm({
      parishId: "Jefferson",
      priorStormDate: "2020-01-01",
      priorStormCategory: 3,
      currentDate: "2020-04-01",  // 91 days later (Jan31+Feb29+Mar31)
      baselineVulnerabilityScore: 0.4,
      currentSurgeProb: 0.6,
    });
    expect(result.daysSincePriorStorm).toBe(91);
    expect(result.hasCompoundingRisk).toBe(false);
    expect(result.riskMultiplier).toBe(1.0);
  });

  test("fresh storm (1 day): near-maximum degradation", () => {
    const result = checkCompoundingStorm({
      parishId: "Plaquemines",
      priorStormDate: "2021-09-01",
      priorStormCategory: 2,
      currentDate: "2021-09-02",
      baselineVulnerabilityScore: 0.6,
      currentSurgeProb: 0.7,
    });
    expect(result.daysSincePriorStorm).toBe(1);
    expect(result.hasCompoundingRisk).toBe(true);
    // degradation ≈ 179/180
    const deg = 179 / 180;
    expect(result.linearDegradation).toBeCloseTo(deg, 3);
    expect(result.riskMultiplier).toBeCloseTo(1 + deg * 0.6 * 0.7, 3);
  });

  test("high vulnerability + high surge: large multiplier", () => {
    // Ida scenario: 17 days ago
    const result = checkCompoundingStorm({
      parishId: "StBernard",
      priorStormDate: "2021-08-29",
      priorStormCategory: 4,
      currentDate: "2021-09-15",  // 17 days after Ida
      baselineVulnerabilityScore: 0.9,
      currentSurgeProb: 0.9,
    });
    const deg = 1 - 17 / 180;  // 163/180 ≈ 0.9056
    const expected = 1 + deg * 0.9 * 0.9;
    expect(result.riskMultiplier).toBeCloseTo(expected, 3);
    expect(result.hasCompoundingRisk).toBe(true);
  });

  test("riskMultiplier = 1.0 when vuln = 0 even inside window", () => {
    const result = checkCompoundingStorm({
      parishId: "StTammany",
      priorStormDate: "2021-06-01",
      priorStormCategory: 1,
      currentDate: "2021-07-01",  // 30 days
      baselineVulnerabilityScore: 0.0,
      currentSurgeProb: 0.9,
    });
    expect(result.hasCompoundingRisk).toBe(true);
    expect(result.riskMultiplier).toBe(1.0);
  });

  test("riskMultiplier = 1.0 when surgeProb = 0 even inside window", () => {
    const result = checkCompoundingStorm({
      parishId: "StTammany",
      priorStormDate: "2021-06-01",
      priorStormCategory: 1,
      currentDate: "2021-07-01",
      baselineVulnerabilityScore: 0.8,
      currentSurgeProb: 0.0,
    });
    expect(result.riskMultiplier).toBe(1.0);
  });

  test("parishId is passed through to output", () => {
    const result = checkCompoundingStorm({
      parishId: "Plaquemines",
      priorStormDate: "2021-09-01",
      priorStormCategory: 3,
      currentDate: "2021-09-15",
      baselineVulnerabilityScore: 0.4,
      currentSurgeProb: 0.5,
    });
    expect(result.parishId).toBe("Plaquemines");
  });

  test("warning message contains COMPOUNDING RISK when inside window", () => {
    const result = checkCompoundingStorm({
      parishId: "Orleans",
      priorStormDate: "2020-08-27",
      priorStormCategory: 4,
      currentDate: "2020-10-09",
      baselineVulnerabilityScore: 0.5,
      currentSurgeProb: 0.8,
    });
    expect(result.warningMessage).toContain("COMPOUNDING RISK");
  });

  test("warning message does not contain COMPOUNDING RISK when outside window", () => {
    const result = checkCompoundingStorm({
      parishId: "Orleans",
      priorStormDate: "2020-08-27",
      priorStormCategory: 4,
      currentDate: "2020-11-30",
      baselineVulnerabilityScore: 0.5,
      currentSurgeProb: 0.8,
    });
    expect(result.warningMessage).not.toContain("COMPOUNDING RISK");
  });
});

// ── Constants sanity ──────────────────────────────────────────────────────────

describe("constants", () => {
  test("COMPOUND_WINDOW_DAYS = 90", () => {
    expect(COMPOUND_WINDOW_DAYS).toBe(90);
  });

  test("RECOVERY_DAYS = 180", () => {
    expect(RECOVERY_DAYS).toBe(180);
  });

  test("RECOVERY_DAYS is twice COMPOUND_WINDOW_DAYS", () => {
    expect(RECOVERY_DAYS).toBe(COMPOUND_WINDOW_DAYS * 2);
  });
});
