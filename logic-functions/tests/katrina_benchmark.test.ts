/**
 * Unit tests for logic-functions/katrina_benchmark.ts
 *
 * Key identity: Orleans at Katrina surge (20 ft) → 18,000 projected rescues
 * → ceil(18000 / 2250) = 8 SwiftWater teams.
 *
 * isKatrinaLevelEvent threshold: currentSurgeFt / katrinaSurgeFt ≥ 0.90
 */

import {
  computeKatrinaBenchmark,
  computeSurgeComparisonPct,
  projectRescues,
  teamsNeeded,
  KATRINA_REFERENCE,
  RESCUES_PER_SWIFT_WATER_TEAM,
  KATRINA_LEVEL_THRESHOLD,
} from "../katrina_benchmark";

// ── computeSurgeComparisonPct ─────────────────────────────────────────────────

describe("computeSurgeComparisonPct", () => {
  test("same as Katrina → 0%", () => {
    expect(computeSurgeComparisonPct(20.0, 20.0)).toBe(0);
  });

  test("50% of Katrina → -50%", () => {
    expect(computeSurgeComparisonPct(10.0, 20.0)).toBe(-50);
  });

  test("StBernard 28 ft vs 25 ft → +12%", () => {
    expect(computeSurgeComparisonPct(28.0, 25.0)).toBe(12);
  });

  test("Orleans 18 ft vs 20 ft → -10%", () => {
    expect(computeSurgeComparisonPct(18.0, 20.0)).toBe(-10);
  });

  test("zero katrina value returns 0 (no division by zero)", () => {
    expect(computeSurgeComparisonPct(5.0, 0.0)).toBe(0);
  });
});

// ── projectRescues ────────────────────────────────────────────────────────────

describe("projectRescues", () => {
  test("Orleans at Katrina level → 18,000 rescues", () => {
    expect(projectRescues(20.0, 20.0, 18_000)).toBe(18_000);
  });

  test("Orleans at 50% → 9,000 rescues", () => {
    expect(projectRescues(10.0, 20.0, 18_000)).toBe(9_000);
  });

  test("StBernard 28 ft vs 25 ft (112%) → 24,640 rescues", () => {
    // round(22000 × 28/25) = round(24640) = 24640
    expect(projectRescues(28.0, 25.0, 22_000)).toBe(24_640);
  });

  test("near-zero surge clamps to non-negative", () => {
    expect(projectRescues(0.0, 20.0, 18_000)).toBe(0);
  });

  test("katrinaFt = 0 returns 0 (guard)", () => {
    expect(projectRescues(5.0, 0.0, 18_000)).toBe(0);
  });
});

// ── teamsNeeded ───────────────────────────────────────────────────────────────

describe("teamsNeeded", () => {
  test("18,000 rescues → 8 teams (exact)", () => {
    // 18000 / 2250 = 8.0 exactly
    expect(teamsNeeded(18_000)).toBe(8);
  });

  test("9,000 rescues → 4 teams (exact)", () => {
    expect(teamsNeeded(9_000)).toBe(4);
  });

  test("24,640 rescues → 11 teams (ceil)", () => {
    // 24640 / 2250 = 10.951… → 11
    expect(teamsNeeded(24_640)).toBe(11);
  });

  test("1,000 rescues → 1 team (ceil)", () => {
    // 1000 / 2250 = 0.444… → 1
    expect(teamsNeeded(1_000)).toBe(1);
  });

  test("0 rescues → 0 teams", () => {
    expect(teamsNeeded(0)).toBe(0);
  });

  test("2,249 rescues → 1 team (not 0)", () => {
    expect(teamsNeeded(2_249)).toBe(1);
  });

  test("2,251 rescues → 2 teams", () => {
    expect(teamsNeeded(2_251)).toBe(2);
  });
});

// ── computeKatrinaBenchmark — full integration ────────────────────────────────

describe("computeKatrinaBenchmark", () => {

  test("Orleans at Katrina level: canonical identity test", () => {
    const result = computeKatrinaBenchmark({ parishId: "Orleans", currentSurgeFt: 20.0 });
    expect(result.katrinaSurgeFt).toBe(20.0);
    expect(result.currentSurgeFt).toBe(20.0);
    expect(result.surgeComparisonPct).toBe(0);
    expect(result.katrinaRescueCount).toBe(18_000);
    expect(result.projectedRescues).toBe(18_000);
    expect(result.swiftWaterTeamsNeeded).toBe(8);
    expect(result.isKatrinaLevelEvent).toBe(true);
  });

  test("Orleans at 50% of Katrina", () => {
    const result = computeKatrinaBenchmark({ parishId: "Orleans", currentSurgeFt: 10.0 });
    expect(result.surgeComparisonPct).toBe(-50);
    expect(result.projectedRescues).toBe(9_000);
    expect(result.swiftWaterTeamsNeeded).toBe(4);
    expect(result.isKatrinaLevelEvent).toBe(false);
  });

  test("StBernard worse than Katrina (28 ft vs 25 ft)", () => {
    const result = computeKatrinaBenchmark({ parishId: "StBernard", currentSurgeFt: 28.0 });
    expect(result.surgeComparisonPct).toBe(12);
    expect(result.projectedRescues).toBe(24_640);
    expect(result.swiftWaterTeamsNeeded).toBe(11);
    expect(result.isKatrinaLevelEvent).toBe(true);
  });

  test("StTammany moderate surge (4 ft vs 6 ft)", () => {
    const result = computeKatrinaBenchmark({ parishId: "StTammany", currentSurgeFt: 4.0 });
    // ratio = 4/6 = 0.667 → -33%
    expect(result.surgeComparisonPct).toBe(-33);
    // round(1500 × 4/6) = round(1000) = 1000
    expect(result.projectedRescues).toBe(1_000);
    expect(result.swiftWaterTeamsNeeded).toBe(1);
    expect(result.isKatrinaLevelEvent).toBe(false);
  });

  test("Orleans near-zero surge: rescues > 0, teams = 1", () => {
    const result = computeKatrinaBenchmark({ parishId: "Orleans", currentSurgeFt: 1.0 });
    // round(18000 × 1/20) = 900
    expect(result.projectedRescues).toBe(900);
    expect(result.swiftWaterTeamsNeeded).toBe(1);
    expect(result.isKatrinaLevelEvent).toBe(false);
  });

  test("isKatrinaLevel threshold: 18 ft for Orleans = exactly 90% → true", () => {
    // 18/20 = 0.90 ≥ 0.90
    const result = computeKatrinaBenchmark({ parishId: "Orleans", currentSurgeFt: 18.0 });
    expect(result.isKatrinaLevelEvent).toBe(true);
    expect(result.surgeComparisonPct).toBe(-10);
  });

  test("isKatrinaLevel threshold: 17 ft for Orleans < 90% → false", () => {
    // 17/20 = 0.85 < 0.90
    const result = computeKatrinaBenchmark({ parishId: "Orleans", currentSurgeFt: 17.0 });
    expect(result.isKatrinaLevelEvent).toBe(false);
  });

  test("Jefferson at Katrina level: 15 ft → 8,000 rescues", () => {
    const result = computeKatrinaBenchmark({ parishId: "Jefferson", currentSurgeFt: 15.0 });
    expect(result.projectedRescues).toBe(8_000);
    expect(result.isKatrinaLevelEvent).toBe(true);
  });

  test("Plaquemines at Katrina level: 18 ft → 4,000 rescues", () => {
    const result = computeKatrinaBenchmark({ parishId: "Plaquemines", currentSurgeFt: 18.0 });
    expect(result.projectedRescues).toBe(4_000);
    expect(result.isKatrinaLevelEvent).toBe(true);
  });

  test("parishId passed through to output", () => {
    const result = computeKatrinaBenchmark({ parishId: "StBernard", currentSurgeFt: 10.0 });
    expect(result.parishId).toBe("StBernard");
    expect(result.katrinaRescueCount).toBe(22_000);
  });

  test("unknown parish throws", () => {
    expect(() => computeKatrinaBenchmark({ parishId: "Neverland", currentSurgeFt: 10.0 }))
      .toThrow("Unknown parish: Neverland");
  });

  test("Katrina-level warning message contains warning marker", () => {
    const result = computeKatrinaBenchmark({ parishId: "Orleans", currentSurgeFt: 20.0 });
    expect(result.warningMessage).toContain("KATRINA-LEVEL");
  });

  test("sub-Katrina warning message does not contain warning marker", () => {
    const result = computeKatrinaBenchmark({ parishId: "Orleans", currentSurgeFt: 5.0 });
    expect(result.warningMessage).not.toContain("KATRINA-LEVEL");
  });
});

// ── KATRINA_REFERENCE completeness ────────────────────────────────────────────

describe("KATRINA_REFERENCE", () => {
  const EXPECTED_PARISHES = ["Orleans", "Jefferson", "StBernard", "Plaquemines", "StTammany"];

  test("all five parishes are present", () => {
    for (const p of EXPECTED_PARISHES) {
      expect(KATRINA_REFERENCE[p]).toBeDefined();
    }
  });

  test("each parish has surgeFt > 0 and rescues > 0", () => {
    for (const p of EXPECTED_PARISHES) {
      expect(KATRINA_REFERENCE[p].surgeFt).toBeGreaterThan(0);
      expect(KATRINA_REFERENCE[p].rescues).toBeGreaterThan(0);
    }
  });

  test("StBernard has highest surge (MRGO channel amplification)", () => {
    const surges = Object.values(KATRINA_REFERENCE).map(r => r.surgeFt);
    expect(KATRINA_REFERENCE["StBernard"].surgeFt).toBe(Math.max(...surges));
  });

  test("StBernard has highest rescue count (total inundation)", () => {
    const rescues = Object.values(KATRINA_REFERENCE).map(r => r.rescues);
    expect(KATRINA_REFERENCE["StBernard"].rescues).toBe(Math.max(...rescues));
  });
});

// ── Constants sanity ──────────────────────────────────────────────────────────

describe("constants", () => {
  test("RESCUES_PER_SWIFT_WATER_TEAM = 2250", () => {
    expect(RESCUES_PER_SWIFT_WATER_TEAM).toBe(2250);
  });

  test("KATRINA_LEVEL_THRESHOLD = 0.90", () => {
    expect(KATRINA_LEVEL_THRESHOLD).toBe(0.90);
  });
});
