/**
 * AIP Logic Function: Parish Risk Score
 *
 * Synthesizes four independent data streams into a single 0–100 composite
 * risk score for each parish, then maps the score to an actionable tier and
 * a recommended asset count.
 *
 * Weights (sum = 100):
 *   40% — Surge probability   (NHC cone overlap)
 *   25% — Levee vulnerability (USACE accreditation ratio)
 *   20% — Gauge reading       (fraction of flood stage)
 *   15% — Asset strain        (deployed / total in parish)
 */

// ── Types ─────────────────────────────────────────────────────────────────────

export type RiskTier = "NORMAL" | "ELEVATED" | "HIGH" | "CRITICAL";

export interface ParishRiskScoreInput {
  parishId:               string;   // "Orleans", "StBernard", etc.
  surgeProb:              number;   // 0–1 from SurgeProbability object
  leveeVulnerabilityScore: number;  // 0–1 from compute_vulnerability_scores
  gaugeHeightFt:          number;   // current reading (may be negative below MSL)
  floodStageFt:           number;   // gauge-specific flood threshold (> 0)
  deployedAssets:         number;   // assets currently active in this parish
  totalAssets:            number;   // total assets assigned to this parish
  forecastId:             string;   // FK to StormForecast that triggered this run
}

export interface ParishRiskScoreOutput {
  parishId:           string;
  compositeScore:     number;   // 0–100 integer
  tier:               RiskTier;
  recommendedAssets:  number;
  forecastId:         string;
  scoreBreakdown: {
    surgeComponent:  number;  // contribution from surge probability (0–40)
    leveeComponent:  number;  // contribution from levee vulnerability (0–25)
    gaugeComponent:  number;  // contribution from gauge reading (0–20)
    assetComponent:  number;  // contribution from asset strain (0–15)
  };
}

// ── Constants ─────────────────────────────────────────────────────────────────

export const WEIGHTS = {
  surge: 40,
  levee: 25,
  gauge: 20,
  asset: 15,
} as const;

// Tier lower bounds (inclusive). NORMAL is the default (score < 25).
export const TIER_THRESHOLDS: [number, RiskTier][] = [
  [75, "CRITICAL"],
  [50, "HIGH"],
  [25, "ELEVATED"],
  [0,  "NORMAL"],
];

export const TIER_RECOMMENDED_ASSETS: Record<RiskTier, number> = {
  NORMAL:   2,
  ELEVATED: 5,
  HIGH:     8,
  CRITICAL: 12,
};

// ── Sub-calculations (exported for unit testing) ──────────────────────────────

/** Normalises gauge height to 0–1 fraction of flood stage. */
export function normaliseGaugeReading(gaugeHeightFt: number, floodStageFt: number): number {
  if (floodStageFt <= 0) return 0;
  return Math.max(0, Math.min(1, gaugeHeightFt / floodStageFt));
}

/** Asset strain: fraction of assigned assets currently deployed. */
export function computeAssetStrain(deployedAssets: number, totalAssets: number): number {
  if (totalAssets <= 0) return 0;
  return Math.max(0, Math.min(1, deployedAssets / totalAssets));
}

/** Maps a 0–100 composite score to the appropriate risk tier. */
export function assignRiskTier(score: number): RiskTier {
  for (const [threshold, tier] of TIER_THRESHOLDS) {
    if (score >= threshold) return tier;
  }
  return "NORMAL";
}

// ── Main function ─────────────────────────────────────────────────────────────

export function computeParishRiskScore(input: ParishRiskScoreInput): ParishRiskScoreOutput {
  const gaugeScore  = normaliseGaugeReading(input.gaugeHeightFt, input.floodStageFt);
  const assetStrain = computeAssetStrain(input.deployedAssets, input.totalAssets);

  const surgeComponent = input.surgeProb              * WEIGHTS.surge;
  const leveeComponent = input.leveeVulnerabilityScore * WEIGHTS.levee;
  const gaugeComponent = gaugeScore                   * WEIGHTS.gauge;
  const assetComponent = assetStrain                  * WEIGHTS.asset;

  const compositeScore = Math.round(
    surgeComponent + leveeComponent + gaugeComponent + assetComponent
  );

  const tier = assignRiskTier(compositeScore);

  return {
    parishId:          input.parishId,
    compositeScore,
    tier,
    recommendedAssets: TIER_RECOMMENDED_ASSETS[tier],
    forecastId:        input.forecastId,
    scoreBreakdown: {
      surgeComponent: Math.round(surgeComponent * 100) / 100,
      leveeComponent: Math.round(leveeComponent * 100) / 100,
      gaugeComponent: Math.round(gaugeComponent * 100) / 100,
      assetComponent: Math.round(assetComponent * 100) / 100,
    },
  };
}
