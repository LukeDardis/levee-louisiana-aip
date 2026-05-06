/**
 * Unit tests for logic-functions/parish_risk_score.ts
 *
 * All expected values are pre-computed by hand from the published formula:
 *   compositeScore = round(surgeProb×40 + leveeVuln×25 + gaugeScore×20 + assetStrain×15)
 *   gaugeScore     = max(0, min(1, gaugeHeightFt / floodStageFt))
 *   assetStrain    = deployedAssets / totalAssets  (0 when totalAssets = 0)
 */

import {
  computeParishRiskScore,
  normaliseGaugeReading,
  computeAssetStrain,
  assignRiskTier,
  WEIGHTS,
  TIER_THRESHOLDS,
  TIER_RECOMMENDED_ASSETS,
} from "../parish_risk_score";

// ── Helpers ───────────────────────────────────────────────────────────────────

function makeInput(overrides: Partial<Parameters<typeof computeParishRiskScore>[0]>) {
  return {
    parishId:                "Orleans",
    surgeProb:               0.0,
    leveeVulnerabilityScore: 0.0,
    gaugeHeightFt:           0.0,
    floodStageFt:            17.0,
    deployedAssets:          0,
    totalAssets:             8,
    forecastId:              "fc-test",
    ...overrides,
  };
}

// ── normaliseGaugeReading ─────────────────────────────────────────────────────

describe("normaliseGaugeReading", () => {
  test("mid-range reading", () => {
    // 8 / 17 = 0.47059…
    expect(normaliseGaugeReading(8.0, 17.0)).toBeCloseTo(0.4706, 3);
  });

  test("reading at exactly flood stage = 1.0", () => {
    expect(normaliseGaugeReading(17.0, 17.0)).toBe(1.0);
  });

  test("reading above flood stage clamped to 1.0", () => {
    expect(normaliseGaugeReading(25.0, 17.0)).toBe(1.0);
  });

  test("negative reading clamped to 0.0", () => {
    expect(normaliseGaugeReading(-2.0, 17.0)).toBe(0.0);
  });

  test("zero flood stage returns 0 (no division by zero)", () => {
    expect(normaliseGaugeReading(5.0, 0.0)).toBe(0.0);
  });

  test("negative flood stage returns 0", () => {
    expect(normaliseGaugeReading(5.0, -3.0)).toBe(0.0);
  });
});

// ── computeAssetStrain ────────────────────────────────────────────────────────

describe("computeAssetStrain", () => {
  test("no assets deployed = 0", () => {
    expect(computeAssetStrain(0, 8)).toBe(0);
  });

  test("all assets deployed = 1.0", () => {
    expect(computeAssetStrain(8, 8)).toBe(1.0);
  });

  test("partial deployment", () => {
    // 2 / 8 = 0.25
    expect(computeAssetStrain(2, 8)).toBeCloseTo(0.25, 6);
  });

  test("total assets = 0 returns 0 (guard against division by zero)", () => {
    expect(computeAssetStrain(0, 0)).toBe(0);
  });
});

// ── assignRiskTier ────────────────────────────────────────────────────────────

describe("assignRiskTier", () => {
  test("score 0 → NORMAL", ()    => expect(assignRiskTier(0)).toBe("NORMAL"));
  test("score 24 → NORMAL", ()   => expect(assignRiskTier(24)).toBe("NORMAL"));
  test("score 25 → ELEVATED", () => expect(assignRiskTier(25)).toBe("ELEVATED"));
  test("score 49 → ELEVATED", () => expect(assignRiskTier(49)).toBe("ELEVATED"));
  test("score 50 → HIGH", ()     => expect(assignRiskTier(50)).toBe("HIGH"));
  test("score 74 → HIGH", ()     => expect(assignRiskTier(74)).toBe("HIGH"));
  test("score 75 → CRITICAL", () => expect(assignRiskTier(75)).toBe("CRITICAL"));
  test("score 100 → CRITICAL", ()=> expect(assignRiskTier(100)).toBe("CRITICAL"));
});

// ── computeParishRiskScore — composite score ──────────────────────────────────

describe("computeParishRiskScore — composite score", () => {

  test("NORMAL: no storm, no levee damage, low gauge", () => {
    // 0.05×40 + 0×25 + (2/17)×20 + 0×15 = 2.0 + 0 + 2.353 + 0 = 4.353 → 4
    const result = computeParishRiskScore(makeInput({
      surgeProb: 0.05, leveeVulnerabilityScore: 0.0,
      gaugeHeightFt: 2.0, floodStageFt: 17.0,
      deployedAssets: 0, totalAssets: 8,
    }));
    expect(result.compositeScore).toBe(4);
    expect(result.tier).toBe("NORMAL");
    expect(result.recommendedAssets).toBe(2);
  });

  test("ELEVATED: moderate threat", () => {
    // 0.55×40 + 0.20×25 + (8/17)×20 + (2/8)×15 = 22 + 5 + 9.412 + 3.75 = 40.16 → 40
    const result = computeParishRiskScore(makeInput({
      surgeProb: 0.55, leveeVulnerabilityScore: 0.20,
      gaugeHeightFt: 8.0, floodStageFt: 17.0,
      deployedAssets: 2, totalAssets: 8,
    }));
    expect(result.compositeScore).toBe(40);
    expect(result.tier).toBe("ELEVATED");
    expect(result.recommendedAssets).toBe(5);
  });

  test("HIGH: serious threat", () => {
    // 0.80×40 + 0.40×25 + (12/17)×20 + (4/10)×15 = 32 + 10 + 14.118 + 6 = 62.12 → 62
    const result = computeParishRiskScore(makeInput({
      surgeProb: 0.80, leveeVulnerabilityScore: 0.40,
      gaugeHeightFt: 12.0, floodStageFt: 17.0,
      deployedAssets: 4, totalAssets: 10,
    }));
    expect(result.compositeScore).toBe(62);
    expect(result.tier).toBe("HIGH");
    expect(result.recommendedAssets).toBe(8);
  });

  test("CRITICAL: Katrina-level event", () => {
    // 0.95×40 + 0.80×25 + (17/17)×20 + (0/10)×15 = 38 + 20 + 20 + 0 = 78
    const result = computeParishRiskScore(makeInput({
      surgeProb: 0.95, leveeVulnerabilityScore: 0.80,
      gaugeHeightFt: 17.0, floodStageFt: 17.0,
      deployedAssets: 0, totalAssets: 10,
    }));
    expect(result.compositeScore).toBe(78);
    expect(result.tier).toBe("CRITICAL");
    expect(result.recommendedAssets).toBe(12);
  });

  test("score exactly 75 → CRITICAL (boundary)", () => {
    // 1.0×40 + 1.0×25 + (8.5/17)×20 + 0×15 = 40 + 25 + 10 + 0 = 75
    const result = computeParishRiskScore(makeInput({
      surgeProb: 1.0, leveeVulnerabilityScore: 1.0,
      gaugeHeightFt: 8.5, floodStageFt: 17.0,
      deployedAssets: 0, totalAssets: 1,
    }));
    expect(result.compositeScore).toBe(75);
    expect(result.tier).toBe("CRITICAL");
  });

  test("gauge above flood stage clamped: only 20 points from gauge", () => {
    // 0×40 + 0×25 + min(1, 25/17)×20 + 0×15 = 20
    const result = computeParishRiskScore(makeInput({
      surgeProb: 0.0, leveeVulnerabilityScore: 0.0,
      gaugeHeightFt: 25.0, floodStageFt: 17.0,
      deployedAssets: 0, totalAssets: 5,
    }));
    expect(result.compositeScore).toBe(20);
    expect(result.tier).toBe("NORMAL");
  });

  test("gauge below 0 ft (sub-MSL) clamped to 0", () => {
    const result = computeParishRiskScore(makeInput({
      surgeProb: 0.0, leveeVulnerabilityScore: 0.0,
      gaugeHeightFt: -2.0, floodStageFt: 17.0,
      deployedAssets: 0, totalAssets: 5,
    }));
    expect(result.compositeScore).toBe(0);
  });

  test("all assets deployed adds full 15-point asset component", () => {
    // 0.30×40 + 0.15×25 + (5/15)×20 + (8/8)×15 = 12 + 3.75 + 6.667 + 15 = 37.42 → 37
    const result = computeParishRiskScore(makeInput({
      surgeProb: 0.30, leveeVulnerabilityScore: 0.15,
      gaugeHeightFt: 5.0, floodStageFt: 15.0,
      deployedAssets: 8, totalAssets: 8,
    }));
    expect(result.compositeScore).toBe(37);
    expect(result.tier).toBe("ELEVATED");
  });

  test("totalAssets = 0 does not throw and treats strain as 0", () => {
    // 0.50×40 + 0.30×25 + (8/17)×20 + 0×15 = 20 + 7.5 + 9.412 + 0 = 36.91 → 37
    const result = computeParishRiskScore(makeInput({
      surgeProb: 0.50, leveeVulnerabilityScore: 0.30,
      gaugeHeightFt: 8.0, floodStageFt: 17.0,
      deployedAssets: 0, totalAssets: 0,
    }));
    expect(result.compositeScore).toBe(37);
    expect(result.tier).toBe("ELEVATED");
  });
});

// ── computeParishRiskScore — output fields ────────────────────────────────────

describe("computeParishRiskScore — output fields", () => {

  test("parishId and forecastId are passed through", () => {
    const result = computeParishRiskScore(makeInput({
      parishId: "StBernard", forecastId: "fc-abc-123",
    }));
    expect(result.parishId).toBe("StBernard");
    expect(result.forecastId).toBe("fc-abc-123");
  });

  test("scoreBreakdown components sum to compositeScore (within rounding)", () => {
    const result = computeParishRiskScore(makeInput({
      surgeProb: 0.60, leveeVulnerabilityScore: 0.30,
      gaugeHeightFt: 10.0, floodStageFt: 17.0,
      deployedAssets: 3, totalAssets: 8,
    }));
    const { surgeComponent, leveeComponent, gaugeComponent, assetComponent } = result.scoreBreakdown;
    const rawSum = surgeComponent + leveeComponent + gaugeComponent + assetComponent;
    expect(result.compositeScore).toBe(Math.round(rawSum));
  });

  test("scoreBreakdown surge component = surgeProb × 40", () => {
    const result = computeParishRiskScore(makeInput({ surgeProb: 0.75 }));
    expect(result.scoreBreakdown.surgeComponent).toBeCloseTo(30.0, 2);
  });

  test("scoreBreakdown levee component = leveeVuln × 25", () => {
    const result = computeParishRiskScore(makeInput({ leveeVulnerabilityScore: 0.40 }));
    expect(result.scoreBreakdown.leveeComponent).toBeCloseTo(10.0, 2);
  });
});

// ── Constants sanity ──────────────────────────────────────────────────────────

describe("constants", () => {
  test("weights sum to 100", () => {
    expect(WEIGHTS.surge + WEIGHTS.levee + WEIGHTS.gauge + WEIGHTS.asset).toBe(100);
  });

  test("tier thresholds are in descending order", () => {
    for (let i = 1; i < TIER_THRESHOLDS.length; i++) {
      expect(TIER_THRESHOLDS[i - 1][0]).toBeGreaterThan(TIER_THRESHOLDS[i][0]);
    }
  });

  test("all four tiers have recommended asset counts", () => {
    const expected: Parameters<typeof assignRiskTier>[0][] = [0, 25, 50, 75];
    for (const score of expected) {
      const tier = assignRiskTier(score);
      expect(TIER_RECOMMENDED_ASSETS[tier]).toBeGreaterThanOrEqual(2);
    }
  });
});
