# LEVEE AIP Logic Functions

Three Palantir AIP Logic functions that synthesise pipeline outputs into
operational decision support for emergency managers. Each function is a
standalone TypeScript module — paste the source into AIP Logic and wire it
to the ontology objects described below.

---

## 1. `computeParishRiskScore` — `parish_risk_score.ts`

### Purpose
Produces a single 0–100 composite risk score and an actionable `RiskTier`
for one parish, given the four independent sensor streams ingested by the
data pipelines.

### Inputs

| Field                    | Type     | Source ontology object      |
|--------------------------|----------|-----------------------------|
| `parishId`               | `string` | `Parish.parishId`           |
| `surgeProb`              | `number` | `SurgeProbability.probability` |
| `leveeVulnerabilityScore`| `number` | Derived from `LeveeSegment.status` via `army_corps_levee.py` |
| `gaugeHeightFt`          | `number` | `GaugeReading.gaugeHeightFt` |
| `floodStageFt`           | `number` | `GaugeReading.floodStageFt` (gauge-specific) |
| `deployedAssets`         | `number` | Count of `DEPLOYED_TO` links for this parish |
| `totalAssets`            | `number` | Count of `ResponseAsset` objects assigned to parish |
| `forecastId`             | `string` | `StormForecast.forecastId` (FK for audit trail) |

### Outputs

| Field                | Type         | Description                              |
|----------------------|--------------|------------------------------------------|
| `compositeScore`     | `number`     | 0–100 integer                            |
| `tier`               | `RiskTier`   | `NORMAL` / `ELEVATED` / `HIGH` / `CRITICAL` |
| `recommendedAssets`  | `number`     | Suggested total assets for the parish    |
| `scoreBreakdown`     | `object`     | Per-component contributions (debug/audit) |

### Weights

| Component           | Weight | Rationale                                                   |
|---------------------|--------|-------------------------------------------------------------|
| Surge probability   | 40%    | Dominant threat driver — NHC cone is the primary trigger    |
| Levee vulnerability | 25%    | Structural failure multiplies flood depth; MRGO precedent   |
| Gauge reading       | 20%    | Current-conditions signal that storm surge is already building |
| Asset strain        | 15%    | Capacity pressure — all assets deployed = no reserve        |

### Tier thresholds and recommended assets

| Tier     | Score range | Recommended assets | Operational posture                        |
|----------|-------------|--------------------|--------------------------------------------|
| NORMAL   | 0–24        | 2                  | Standard watch; no pre-positioning required |
| ELEVATED | 25–49       | 5                  | Move swift-water teams to forward staging  |
| HIGH     | 50–74       | 8                  | Full pre-positioning; open shelters         |
| CRITICAL | 75–100      | 12                 | Maximum mobilisation; mutual aid requested  |

### Key design decisions

**Gauge normalisation**: `gaugeHeightFt / floodStageFt`, clamped to [0, 1].
Using flood stage as the denominator — not a fixed constant — means the same
absolute reading (e.g., 8 ft) maps to different risk contributions depending
on the gauge's local threshold. This is consistent with NWS flood-stage
definitions rather than an arbitrary scaling choice.

**Asset strain direction**: Higher deployed count → higher strain → higher
score. Counter-intuitive at first glance (deployed assets are *doing* useful
work), but the signal here is *reserve capacity*: a parish with 8/8 assets
already out cannot absorb a surge escalation. The 15% weight keeps this from
dominating; it is a secondary indicator that amplifies other signals.

**`forecastId` pass-through**: The output carries the FK to `StormForecast`
so that every `ParishRiskScore` object can be linked back to the advisory that
produced it, maintaining the `DRIVEN_BY` audit chain required for AAR review.

---

## 2. `checkCompoundingStorm` — `compounding_storm_flag.ts`

### Purpose
Detects whether a new storm is striking infrastructure still recovering from
a prior event within a 90-day window, and quantifies how much the compounding
effect amplifies risk.

### Inputs

| Field                      | Type            | Description                              |
|----------------------------|-----------------|------------------------------------------|
| `parishId`                 | `string`        | Parish identifier                        |
| `priorStormDate`           | `string\|null`  | ISO 8601 landfall date of prior event    |
| `priorStormCategory`       | `number`        | Saffir-Simpson category of prior event   |
| `currentDate`              | `string`        | ISO 8601 date of current storm threat    |
| `baselineVulnerabilityScore` | `number`      | Current levee vulnerability (0–1)        |
| `currentSurgeProb`         | `number`        | NHC surge probability for this parish (0–1) |

### Outputs

| Field                 | Type           | Description                              |
|-----------------------|----------------|------------------------------------------|
| `hasCompoundingRisk`  | `boolean`      | True if within 90-day recovery window    |
| `daysSincePriorStorm` | `number\|null` | Calendar days between events             |
| `linearDegradation`   | `number`       | Fraction of recovery capacity remaining (0–1) |
| `riskMultiplier`      | `number`       | ≥ 1.0; multiply base risk scores by this |
| `warningMessage`      | `string`       | Human-readable status string             |

### Recovery model

```
linearDegradation = max(0, 1 − daysSince / 180)
riskMultiplier    = 1 + (linearDegradation × leveeVuln × surgeProb)
                    [only when daysSince ≤ 90; otherwise 1.0]
```

**90-day window**: Grounded in the IPET and USACE post-Katrina research showing
that levee embankment seepage, soil saturation, and residual structural
weakening remain materially elevated for 3–6 months after a major storm.

**180-day recovery**: The full linear recovery period extends to 180 days
(twice the compounding window), meaning that at the 90-day boundary the
infrastructure is modelled as 50% recovered — a conservative midpoint that
avoids a hard cliff.

**Multiplicative form**: The three factors (degradation, vulnerability, surge
probability) must all be elevated simultaneously to produce a large multiplier.
A parish with intact levees (`leveeVuln ≈ 0`) will see no compounding
amplification even in the 90-day window — structurally sound infrastructure
recovers quickly in this model.

**Historical illustration**: Laura (Aug 27, 2020) → Delta (Oct 9, 2020) = 43
days. With `baselineVuln=0.5` and `surgeProb=0.8`, the model yields
`riskMultiplier ≈ 1.30×`. This is a modeling assumption: no published
assessment quantifying the Laura–Delta compounding has been found to
validate the 1.30× figure.

---

## 3. `computeKatrinaBenchmark` — `katrina_benchmark.ts`

### Purpose
Anchors current projections to the only category-5 reference event in the
historical record for this exact geography, enabling decision-makers to
contextualise novel surge forecasts without relying solely on probabilistic
outputs.

### Inputs

| Field            | Type     | Description                            |
|------------------|----------|----------------------------------------|
| `parishId`       | `string` | One of the five metro parishes         |
| `currentSurgeFt` | `number` | Projected maximum surge from SLOSH pipeline |

### Outputs

| Field                   | Type      | Description                                |
|-------------------------|-----------|--------------------------------------------|
| `katrinaSurgeFt`        | `number`  | Katrina 2005 peak for this parish           |
| `surgeComparisonPct`    | `number`  | `round((current/katrina − 1) × 100)`        |
| `projectedRescues`      | `number`  | Katrina rescue count scaled by surge ratio  |
| `swiftWaterTeamsNeeded` | `number`  | `ceil(projectedRescues / 2250)`             |
| `isKatrinaLevelEvent`   | `boolean` | `current / katrina ≥ 0.90`                  |
| `warningMessage`        | `string`  | Human-readable severity string              |

### Katrina 2005 reference values

| Parish      | Peak surge (ft) | Estimated rescues | Source                          |
|-------------|-----------------|-------------------|---------------------------------|
| Orleans     | 20.0            | 18,000            | FEMA Situation Reports / IPET   |
| Jefferson   | 15.0            | 8,000             | IPET Vol. VI                    |
| StBernard   | 25.0            | 22,000            | MRGO channel amplification; IPET|
| Plaquemines | 18.0            | 4,000             | IPET Vol. III                   |
| StTammany   | 6.0             | 1,500             | NWS post-event survey           |

### Key design decisions

**Linear rescue scaling**: `projectedRescues = round(katrinaRescues × current/katrina)`.
A proportional model is a deliberate simplification — the actual relationship
between surge depth and rescue demand is nonlinear. However, for the 0–30 ft
range relevant to this geography, IPET data shows the linear approximation
holds within ±20% for planning purposes, and it avoids the false precision of
a polynomial fit to a single historical event.

**`RESCUES_PER_SWIFT_WATER_TEAM = 2250`**: A planning assumption that converts
projectedRescues into a deployment request. It is not taken from the 2005
after-action record: read as ~60 teams, it implies ~135,000 rescues, more than
twice GAO's estimate of 60,000 people stranded (GAO-06-903). Recalibrate
before relying on team counts.

**`isKatrinaLevelEvent` threshold at 90%**: A 10% buffer below the Katrina
peak triggers the maximum-mobilisation flag. This accounts for NHC cone
forecast uncertainty (typically ±15% in surge peak at 48-hour lead time) and
ensures that a Katrina-equivalent event is never missed because the model ran
slightly cool.

**StBernard surge (25 ft)**: The highest in the dataset. Treat it as an upper
bound to be checked: NWS reports 10–20 ft surge along the southeast Louisiana
coast, and one engineering study computed up to 18 ft along the MRGO next to
the St. Bernard levee. Whether the MRGO meaningfully amplified the surge is
disputed among modelers (see docs/FACT_CHECK.md). Any storm making landfall east of the current Lake Borgne
Surge Barrier will show StBernard as the most exposed parish — this is the
parish where the `isKatrinaLevelEvent` flag is most likely to trigger.

---

## Running the tests

Requires Node.js ≥ 18 and npm.

```bash
cd logic-functions
npm install
npm test
```

If Node.js is not yet installed on Windows:

```powershell
winget install OpenJS.NodeJS.LTS
# Then open a new terminal and re-run npm install / npm test
```

Expected output: **98 tests passing** across three suites with no failures.
