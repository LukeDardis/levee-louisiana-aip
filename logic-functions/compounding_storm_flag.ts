/**
 * AIP Logic Function: Compounding Storm Flag
 *
 * Detects whether a new storm is striking infrastructure that has not fully
 * recovered from a prior event.  Laura/Delta 2020 (43-day gap) validated the
 * core 90-day window: both the physical damage research and the IPET post-Katrina
 * analysis suggest levee seepage and embankment saturation remain materially
 * elevated for 3–6 months after a major event.
 *
 * Recovery model: linear degradation over 180 days.
 * Compounding window: within 90 days (degradation ≥ 0.5 capacity remaining).
 * Risk multiplier: 1 + (degradation × baselineVuln × currentSurgeProb)
 *   → multiplicative because all three factors must be elevated simultaneously.
 */

// ── Types ─────────────────────────────────────────────────────────────────────

export interface CompoundingStormInput {
  parishId:                 string;
  priorStormDate:           string | null;  // ISO 8601, null = no prior storm on record
  priorStormCategory:       number;         // Saffir-Simpson 1–5
  currentDate:              string;         // ISO 8601
  baselineVulnerabilityScore: number;       // 0–1 current levee vulnerability
  currentSurgeProb:         number;         // 0–1 NHC surge probability for this parish
}

export interface CompoundingStormOutput {
  parishId:            string;
  hasCompoundingRisk:  boolean;
  daysSincePriorStorm: number | null;
  linearDegradation:   number;   // 0–1: fraction of recovery remaining (0 = fully recovered)
  riskMultiplier:      number;   // ≥ 1.0; 1.0 = no compounding
  warningMessage:      string;
}

// ── Constants ─────────────────────────────────────────────────────────────────

export const COMPOUND_WINDOW_DAYS = 90;
export const RECOVERY_DAYS        = 180;

// ── Helpers (exported for unit testing) ───────────────────────────────────────

/** Integer days between two ISO date strings (b − a). */
export function daysBetween(dateA: string, dateB: string): number {
  const msPerDay = 1000 * 60 * 60 * 24;
  return Math.floor((new Date(dateB).getTime() - new Date(dateA).getTime()) / msPerDay);
}

/** Linear degradation: 1.0 on day 0, 0.0 at RECOVERY_DAYS, clamped to [0, 1]. */
export function computeLinearDegradation(daysSince: number): number {
  return Math.max(0, Math.min(1, 1 - daysSince / RECOVERY_DAYS));
}

// ── Main function ─────────────────────────────────────────────────────────────

export function checkCompoundingStorm(input: CompoundingStormInput): CompoundingStormOutput {
  if (!input.priorStormDate) {
    return {
      parishId:            input.parishId,
      hasCompoundingRisk:  false,
      daysSincePriorStorm: null,
      linearDegradation:   0,
      riskMultiplier:      1.0,
      warningMessage:      `No prior storm on record for ${input.parishId}.`,
    };
  }

  const daysSince        = daysBetween(input.priorStormDate, input.currentDate);
  const linearDegradation = computeLinearDegradation(daysSince);
  const hasCompoundingRisk = daysSince <= COMPOUND_WINDOW_DAYS;

  const riskMultiplier = hasCompoundingRisk
    ? 1.0 + linearDegradation * input.baselineVulnerabilityScore * input.currentSurgeProb
    : 1.0;

  const recoveryPct = Math.round(linearDegradation * 100);

  const warningMessage = hasCompoundingRisk
    ? (
        `COMPOUNDING RISK [${input.parishId}]: Prior Cat-${input.priorStormCategory} storm ` +
        `${daysSince} days ago. Infrastructure at ${recoveryPct}% recovery. ` +
        `Risk multiplier: ${riskMultiplier.toFixed(2)}×.`
      )
    : `${input.parishId}: Prior storm ${daysSince} days ago — outside compounding window.`;

  return {
    parishId: input.parishId,
    hasCompoundingRisk,
    daysSincePriorStorm: daysSince,
    linearDegradation:   Math.round(linearDegradation * 10000) / 10000,
    riskMultiplier:      Math.round(riskMultiplier    * 10000) / 10000,
    warningMessage,
  };
}
