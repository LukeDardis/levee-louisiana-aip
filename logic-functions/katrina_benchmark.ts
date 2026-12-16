/**
 * AIP Logic Function: Katrina Benchmark
 *
 * Compares current storm surge projections against Katrina 2005 peak values
 * for each parish, then projects rescue demand and required SwiftWater teams.
 *
 * Rescue projection assumes rescues scale proportionally with peak surge depth
 * (a simplifying assumption grounded in the IPET finding that flood depth was
 * the dominant predictor of trapped-survivor density in the 2005 response).
 *
 * RESCUES_PER_SWIFT_WATER_TEAM = 2250 is a planning assumption, not a figure
 * from the 2005 after-action record. Read as ~60 teams it implies ~135,000
 * rescues, more than twice GAO's estimate of 60,000 people stranded
 * (GAO-06-903). Recalibrate before relying on team counts.
 *
 * isKatrinaLevelEvent: current surge ≥ 90% of Katrina peak for that parish.
 * The 10% buffer prevents false negatives from forecast uncertainty bands.
 */

// ── Types ─────────────────────────────────────────────────────────────────────

export interface KatrinaBenchmarkInput {
  parishId:       string;  // "Orleans" | "Jefferson" | "StBernard" | "Plaquemines" | "StTammany"
  currentSurgeFt: number;  // projected maximum surge from SLOSH pipeline
}

export interface KatrinaBenchmarkResult {
  parishId:              string;
  katrinaSurgeFt:        number;
  currentSurgeFt:        number;
  surgeComparisonPct:    number;   // integer: 0 = same as Katrina, +12 = 12% worse, -50 = half
  katrinaRescueCount:    number;
  projectedRescues:      number;
  swiftWaterTeamsNeeded: number;
  isKatrinaLevelEvent:   boolean;  // current / katrina >= 0.90
  warningMessage:        string;
}

// ── Reference data ────────────────────────────────────────────────────────────

export const RESCUES_PER_SWIFT_WATER_TEAM = 2250;

// Peak surge in feet (IPET/NWS survey) and estimated rescue counts from the
// 2005 post-event FEMA Situation Reports, rounded to operational increments.
export const KATRINA_REFERENCE: Record<string, { surgeFt: number; rescues: number }> = {
  Orleans:     { surgeFt: 20.0, rescues: 18_000 },
  Jefferson:   { surgeFt: 15.0, rescues:  8_000 },
  StBernard:   { surgeFt: 25.0, rescues: 22_000 },
  Plaquemines: { surgeFt: 18.0, rescues:  4_000 },
  StTammany:   { surgeFt:  6.0, rescues:  1_500 },
};

// 10% below Katrina peak still qualifies as a Katrina-level event (accounts
// for forecast uncertainty in NHC cone products).
export const KATRINA_LEVEL_THRESHOLD = 0.90;

// ── Helpers (exported for unit testing) ───────────────────────────────────────

export function computeSurgeComparisonPct(currentFt: number, katrinaFt: number): number {
  if (katrinaFt <= 0) return 0;
  return Math.round((currentFt / katrinaFt - 1) * 100);
}

export function projectRescues(currentFt: number, katrinaFt: number, katrinaRescues: number): number {
  if (katrinaFt <= 0) return 0;
  return Math.max(0, Math.round(katrinaRescues * (currentFt / katrinaFt)));
}

export function teamsNeeded(rescues: number): number {
  return Math.ceil(rescues / RESCUES_PER_SWIFT_WATER_TEAM);
}

// ── Main function ─────────────────────────────────────────────────────────────

export function computeKatrinaBenchmark(input: KatrinaBenchmarkInput): KatrinaBenchmarkResult {
  const ref = KATRINA_REFERENCE[input.parishId];
  if (!ref) {
    throw new Error(`Unknown parish: ${input.parishId}`);
  }

  const surgeComparisonPct  = computeSurgeComparisonPct(input.currentSurgeFt, ref.surgeFt);
  const projected            = projectRescues(input.currentSurgeFt, ref.surgeFt, ref.rescues);
  const teams                = teamsNeeded(projected);
  const isKatrinaLevel       = input.currentSurgeFt / ref.surgeFt >= KATRINA_LEVEL_THRESHOLD;

  const compLabel = surgeComparisonPct >= 0
    ? `${surgeComparisonPct}% above`
    : `${Math.abs(surgeComparisonPct)}% below`;

  const warningMessage = isKatrinaLevel
    ? (
        `⚠ KATRINA-LEVEL EVENT [${input.parishId}]: ` +
        `${input.currentSurgeFt} ft surge (${compLabel} Katrina ${ref.surgeFt} ft peak). ` +
        `Projected ${projected.toLocaleString()} rescues — deploy ${teams} SwiftWater teams.`
      )
    : (
        `${input.parishId}: ${input.currentSurgeFt} ft surge (${compLabel} Katrina ${ref.surgeFt} ft peak). ` +
        `Projected ${projected.toLocaleString()} rescues, ${teams} team${teams !== 1 ? "s" : ""}.`
      );

  return {
    parishId:              input.parishId,
    katrinaSurgeFt:        ref.surgeFt,
    currentSurgeFt:        input.currentSurgeFt,
    surgeComparisonPct,
    katrinaRescueCount:    ref.rescues,
    projectedRescues:      projected,
    swiftWaterTeamsNeeded: teams,
    isKatrinaLevelEvent:   isKatrinaLevel,
    warningMessage,
  };
}
