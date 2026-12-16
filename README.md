# LEVEE — Louisiana Hurricane Pre-Positioning Platform

> **Katrina's pre-positioning failure put boats in the wrong parish. LEVEE ensures the next coordinator has live NHC, USGS, Army Corps, and NOAA data fused in one platform — and a documented audit trail for every staging decision.**

[![LEVEE CI](https://github.com/LukeDardis/levee-louisiana-aip/actions/workflows/test.yml/badge.svg)](https://github.com/LukeDardis/levee-louisiana-aip/actions/workflows/test.yml)
![Python](https://img.shields.io/badge/Python-3.12-blue)
![TypeScript](https://img.shields.io/badge/TypeScript-5.4-blue)
![Platform](https://img.shields.io/badge/Platform-Palantir%20AIP%20%2F%20Foundry-purple)
![Domain](https://img.shields.io/badge/Domain-FEMA%20%2F%20DHS%20%2F%20GOHSEP-red)

[Demo video — coming soon] &nbsp;|&nbsp; [Workshop spec](portfolio/WORKSHOP_SPEC.md) &nbsp;|&nbsp; [Action types](portfolio/ACTION_TYPES.md)

---

## The Problem

Before Katrina's landfall on August 29, 2005, FEMA pre-positioned nine urban search and rescue task forces and incident support teams in the Gulf region ([House Select Committee, *A Failure of Initiative*](https://www.govinfo.gov/content/pkg/CRPT-109hrpt377/html/CRPT-109hrpt377.htm)). The Senate's investigation concluded that FEMA failed to take appropriate action pre-landfall to prepare for search and rescue ([*A Nation Still Unprepared*, ch. 21](https://www.hsgac.senate.gov/imo/media/doc/Hurricane%20Katrina%20A%20Nation%20Still%20Unprepared.pdf)). Of an estimated 60,000 people left stranded, the Coast Guard rescued more than 33,500 ([GAO-06-903](https://www.gao.gov/new.items/d06903.pdf)); Louisiana Wildlife & Fisheries and out-of-state agencies rescued about 21,000 in greater New Orleans, and the Louisiana National Guard another 9,313 (Senate report, ch. 21).

LEVEE's design goal follows from that record: every staging decision should carry a durable link to the forecast that justified it, so the next after-action review can reconstruct what commanders knew and when. See [docs/FACT_CHECK.md](docs/FACT_CHECK.md) for the sources behind the historical figures in this README.

**LEVEE is the platform those coordinators should have had.**

It fuses four live federal data streams — NHC storm track, USGS stream gauges, Army Corps levee status, and NOAA SLOSH surge models — into a single Palantir Foundry ontology. Every staging decision the LEVEE agent proposes is anchored to the specific NHC advisory that justified it. A 2035 auditor can answer *"Did the commander stage proportionally to what the NHC said at T-72 hours?"* by traversing the ontology — no reconstruction, no missing records.

---

## Architecture

```mermaid
flowchart TD
    subgraph sources ["Live Federal Data Sources"]
        A1["🌀 NOAA NHC\nStorm track + cone\nevery 6 hrs"]
        A2["📊 USGS NWIS\nStream gauges\nevery 15 min"]
        A3["🔒 USACE NLD\nLevee accreditation\ndaily"]
        A4["🌊 NOAA CO-OPS + SLOSH\nWater level + surge model\nevery 6 hrs"]
    end

    subgraph pipelines ["Foundry Python Pipelines (183 unit tests)"]
        P1["nhc_forecast.py\nCone intersection → SurgeProbability"]
        P2["usgs_gauges.py\nWaterML2 parse → GaugeReading"]
        P3["army_corps_levee.py\nNLD fetch → LeveeSegment + VulnScore"]
        P4["noaa_slosh.py\nSLOSH lookup → SurgeForecast"]
    end

    subgraph ontology ["Palantir Ontology SDK (11 objects · 14 links)"]
        O["StormForecast · SurgeProbability\nGaugeReading · LeveeSegment\nResponseAsset · StagingArea\nParish · DisasterEvent · StormEvent\nAssetDeploymentOrder · AssetLocationHistory"]
    end

    subgraph logic ["AIP Logic Functions (TypeScript)"]
        L1["computeParishRiskScore\n0–100 composite · CRITICAL tier"]
        L2["checkCompoundingStorm\n90-day window · 1.30× multiplier"]
        L3["computeKatrinaBenchmark\nrescue projection · team count"]
    end

    A1 --> P1
    A2 --> P2
    A3 --> P3
    A4 --> P4

    P1 & P2 & P3 & P4 --> O

    O --> L1 & L2 & L3

    L1 & L2 & L3 --> Agent["🤖 LEVEE Agent\n(AIP — GPT-4 / Claude)\nGOHSEP Coordinator"]

    Agent -->|"proposes"| Decision["Coordinator reviews\n& approves"]
    Decision -->|"creates"| Order["AssetDeploymentOrder\n★ DRIVEN_BY StormForecast\nrationale: IMMUTABLE"]
    Order -->|"asset moves"| Event["DisasterEvent\nwasPreStaged = true"]
    Event -.->|"AAR learning loop\nnext storm calibration"| O
```

---

## Data Sources

| Source | Product | Object Type | Update Cadence |
|--------|---------|-------------|---------------|
| NOAA National Hurricane Center | Storm track, cone of uncertainty, surge probability | `StormForecast` + `SurgeProbability` | Every 6 hours during active storm |
| USGS National Water Information System | Stream gauge water levels, flood stage thresholds | `GaugeReading` | Every 15 minutes |
| USACE National Levee Database | Levee segment accreditation status, design elevation | `LeveeSegment` | Daily pull |
| NOAA CO-OPS + SLOSH model | Baseline water level, maximum surge by category/track | `SurgeForecast` | Every 6 hours during active storm |

### Data status — what is live and what is not

| Pipeline | Source used | Status |
|----------|-------------|--------|
| `nhc_forecast.py` | NHC [`CurrentStorms.json`](https://www.nhc.noaa.gov/CurrentStorms.json) status feed, the storm's `trackCone` KMZ and its forecast advisory (track points) | Uses NHC's documented feed ([field reference](https://www.nhc.noaa.gov/productexamples/NHC_Tropical_Cyclone_Status_JSON_File_Reference.pdf)). Not yet run against a live storm. |
| `usgs_gauges.py` | USGS NWIS instantaneous values service | Standard public endpoint. Not yet run live. |
| `noaa_slosh.py` | NOAA CO-OPS water levels + a category/track **lookup table** | The surge figures approximate SLOSH by storm category; they are not NOAA's operational surge forecasts. |
| `army_corps_levee.py` | National Levee Database `System_Routes` layer, via Esri's public copy of USACE's [NLD2_PUBLIC](https://services2.arcgis.com/FiaPA4ga0iQKduv3/arcgis/rest/services/NLD2_PUBLIC_v1/FeatureServer) (USACE's own service now requires a token) | Field names confirmed against the live layer on 16 Dec 2026. Status comes from `FEMA_ACCREDITATION_RATING`, which is a flood-mapping status, not an inspection result. Falls back to 8 hand-entered segments if the service is unreachable. |

**Real levee snapshot (16 Dec 2026).** Scoring the 26 Louisiana levee systems that the NLD lists for the five metro parishes (a system spanning several parishes counts in each):

| Parish | Systems | Not FEMA-accredited | `leveeVulnerabilityScore` |
|--------|---------|--------------------|---------------------------|
| Plaquemines | 9 | 7 | 0.78 |
| Jefferson | 9 | 6 | 0.67 |
| St. Bernard | 6 | 3 | 0.50 |
| Orleans | 5 | 1 | 0.20 |
| St. Tammany | 5 | 1 | 0.20 |

The score counts systems, so small local levees (Jefferson's Lafitte-area rings, for example) weigh as much as the main federal East Bank system. Weighting by length or protected population would be a better next step. The snapshot is saved as a test fixture in `pipelines/tests/fixtures/`.

**Known limits of the NHC data.** The official cone is a single polygon with no probability contours, so with live data each parish is scored 0.5 if its centroid falls inside the cone and 0.0 if not. Graded per-parish probabilities would need NHC's wind-speed probability or Potential Storm Surge Flooding products. The cone carries no landfall marker, so landfall parish and `hoursToLandfall` come from the storm's forecast advisory instead: LEVEE walks the forecast track and reports the first metro parish it enters.

---

## Palantir Ontology — v2.0

**11 object types · 14 named link types** — designed so that every downstream function, action, and Workshop view draws from a single authoritative ontology object rather than a dashboard-specific calculation.

The `DRIVEN_BY ★` link is the most consequential design decision: it makes `AssetDeploymentOrder → StormForecast` a first-class ontology relationship, not an application-layer join. Every staging order permanently references the NHC advisory that justified it.

```mermaid
erDiagram

    Parish {
        string parishId PK
        string parishName
        int population
        GeoShape boundary
        enum surgeZone
        enum evacuationOrder
        double fatalSurgeThresholdFt "DERIVED"
        double parishRiskScore "DERIVED"
        string katrinaComparison "DERIVED"
    }

    ResponseAsset {
        string assetId PK
        string assetName
        enum assetType
        enum agency
        string currentParishId FK
        enum status
        int personnelCount
        array capabilities
    }

    DisasterEvent {
        string eventId PK
        timestamp eventDate
        enum eventType
        GeoPoint location
        string parishId FK
        string stormEventId FK
        double surgeDepthFt
        enum outcomeStatus
        int responseTimeMin
        boolean wasPreStaged
        string conditions
        string lessonsLearned
    }

    StormForecast {
        string forecastId PK
        timestamp issuedAt
        string stormEventId FK
        string stormName
        int hoursToLandfall
        string trackLandfallParishId FK
        int maxWindsMph
        string nhcForecastUrl
    }

    AssetDeploymentOrder {
        string orderId PK
        string assetId FK
        string targetParishId FK
        string forecastId FK
        enum orderStatus
        int tMinusHours
        timestamp scheduledTime
        string rationale "IMMUTABLE"
        string createdBy "PII"
        string approvedBy "PII"
        string agency
    }

    StagingArea {
        string areaId PK
        string areaName
        GeoPoint location
        string parishId FK
        enum areaType
        int capacity
        int currentOccupancy "DERIVED"
    }

    AgencyMessage {
        string messageId PK
        string senderAgency
        array recipientAgencies
        string messageText
        timestamp timestamp
        enum messageType
        string linkedEventId FK
        string linkedOrderId FK
        string linkedParishId FK
    }

    LeveeSegment {
        string segmentId PK
        string segmentName
        GeoShape location
        string parishId FK
        double designElevationFt
        enum status
        timestamp lastInspectionDate
    }

    SurgeProbability {
        string surgeProbId PK
        string forecastId FK
        string parishId FK
        double probability
        enum surgeCategory
        double projectedSurgeFt
        timestamp issuedAt
    }

    AssetLocationHistory {
        string locationId PK
        string assetId FK
        string parishId FK
        string stagingAreaId FK
        enum status
        timestamp recordedAt
        enum source
    }

    StormEvent {
        string stormEventId PK
        string stormName
        int year
        enum category
        string landfallParishId FK
        timestamp landfallTime
        int maxWindsMph
        boolean isKatrinaBaseline
    }

    ResponseAsset }o--|| Parish : "STAGED_IN"
    DisasterEvent }o--|| Parish : "OCCURRED_IN"
    AssetDeploymentOrder }o--|| ResponseAsset : "DEPLOYS"
    AssetDeploymentOrder }o--|| Parish : "TARGETS"
    DisasterEvent }o--|{ ResponseAsset : "RESPONDED_BY"
    AssetDeploymentOrder }o--|| StormForecast : "DRIVEN_BY ★"
    StormForecast ||--|{ SurgeProbability : "HAS_SURGE_PROBABILITY"
    SurgeProbability }o--|| Parish : "FOR_PARISH"
    ResponseAsset }o--|| StagingArea : "STAGED_AT"
    ResponseAsset ||--|{ AssetLocationHistory : "HAS_LOCATION_HISTORY"
    LeveeSegment }o--|{ StormForecast : "EXPOSED_TO"
    AgencyMessage }o--|{ ResponseAsset : "REQUESTS"
    StormEvent ||--|{ StormForecast : "COMPRISES"
    StormEvent ||--|{ DisasterEvent : "GENERATED"
    StagingArea }o--|| Parish : "located_in"
    LeveeSegment }o--|| Parish : "protects"
    StormForecast }o--o| Parish : "landfall_target"
```

<details>
<summary>v1.0 → v2.0 design changes (7 fixes applied after FDE critique)</summary>

| Fix | Issue | Resolution |
|-----|-------|-----------|
| 1 | Flat `surgeProb_*` columns on `StormForecast` | Replaced with `SurgeProbability` object + `HAS_SURGE_PROBABILITY` link — adding a 6th parish is a data operation, not a schema migration |
| 2 | `DisasterEvent.assetId` FK implied single responder | `RESPONDED_BY` promoted to explicit M:M multi-link supporting SwiftWater → MedicalStrike handoffs |
| 3 | `StagingArea.currentOccupancy` manually maintained | Now DERIVED from live `STAGED_AT` link count — no manual update required |
| 4 | No temporal asset tracking | `AssetLocationHistory` + `HAS_LOCATION_HISTORY` — answers "where was asset X at T-48 hours?" by ontology traversal alone |
| 5 | `LeveeSegment` had no forecast relationship | `EXPOSED_TO` link with derived `overtoppingRiskScore` — queries surge-vs-design-elevation without a pipeline join |
| 6 | Agency resource requests untracked | `REQUESTS` link — measures which resource requests were fulfilled vs. unfulfilled at landfall |
| 7 | No parent object for cross-storm comparison | `StormEvent` + `COMPRISES` / `GENERATED` — Katrina vs. Ida comparison is now an ontology traversal |

</details>

---

## Katrina Counterfactual: What LEVEE Would Have Shown at T-48

**August 27, 2005 — 48 hours before landfall.** Katrina is a major hurricane over the Gulf of Mexico (Category 3 on the 27th; it reached Category 5 on the 28th, per the [NHC Tropical Cyclone Report](https://www.nhc.noaa.gov/data/tcr/AL122005_Katrina.pdf)), tracking directly toward the mouth of the Mississippi River. The NHC T-48 advisory had a cone that placed the center within 30 miles of St. Bernard Parish.

LEVEE's NOAA SLOSH pipeline, running `computeKatrinaBenchmark` against the hardcoded 2005 reference dataset, would have computed the figures below. They are **model outputs from LEVEE's lookup tables and assumptions, not observed values**:

| Parish | SLOSH Projection | Surge Category | Projected Rescues | SwiftWater Teams Needed | LEVEE Risk Tier |
|--------|-----------------|----------------|-------------------|------------------------|-----------------|
| **St. Bernard** | **25.0 ft** | **CATASTROPHIC** | **22,000** | **10** | **HIGH → CRITICAL** |
| Plaquemines *(landfall)* | 35.0 ft | CATASTROPHIC | 7,800 | 4 | HIGH |
| Orleans | 20.0 ft | CATASTROPHIC | 18,000 | 8 | HIGH |
| Jefferson | 15.0 ft | CATASTROPHIC | 8,000 | 4 | HIGH |
| St. Tammany | 4.0 ft | MODERATE | 1,000 | 1 | ELEVATED |
| **Metro total** | | | **~56,800** | **27** | |

*Surge projections from `noaa_slosh.py` Cat-5 SLOSH lookup table, landfall at −89.6°, 29.6° (Buras, Plaquemines). Rescue projections from `computeKatrinaBenchmark`: `katrinaRescues × (currentSurge / katrinaSurge)`, normalized to 2,250 rescues per SwiftWater team.*

**What FEMA actually staged before landfall:** nine urban search and rescue task forces and incident support teams across the Gulf region (House Select Committee, Feb. 2006). Those teams are built mainly for collapsed-structure rescue; Louisiana Wildlife & Fisheries, the state's lead search-and-rescue agency, led the state's water rescues (Senate report, ch. 21).

**The LEVEE gap flag at T-48:** the model calls for 27 swift-water teams across the metro, concentrated in St. Bernard (10). The `computeParishRiskScore` function, seeing a surge probability of ~0.90 for St. Bernard and a levee vulnerability of 0.45 from the USACE database, would have returned a composite score of **56 / HIGH** and a `recommendedAssets` count of **8** — with an explicit tradeoff warning: *"Moving additional teams to St. Bernard from Jefferson reduces Jefferson coverage. Jefferson Katrina record: 8,000 rescue events above 15-foot surge."*

**Replay with the real 2005 forecast.** Feeding NHC's Katrina forecast advisory 16 (issued 0900 UTC 27 August 2005; [archive](https://www.nhc.noaa.gov/archive/2005/mar/al122005.fstadv.016.shtml)) through LEVEE's track parser forecasts landfall in **Plaquemines Parish, 53 hours out**. Katrina made landfall near Buras, Plaquemines Parish, on the morning of 29 August, about 50 hours after that advisory. The advisory text is kept as a test fixture.

The platform does not replace the coordinator's judgment. It ensures the coordinator makes that judgment with the right numbers, not the wrong ones.

---

## Due Process Design

LEVEE is built for the audit that will happen after the next major storm. Three design decisions exist specifically to answer a GAO investigator's questions:

### `AssetDeploymentOrder.rationale` is IMMUTABLE

The free-text justification field on every staging order is flagged immutable in the ontology schema. Any attempt to modify it after approval triggers an audit event. The rationale a coordinator writes at T-48 is the rationale on record forever — not the rationale they wish they had written after the storm.

### The `DRIVEN_BY ★` Link

Every `AssetDeploymentOrder` carries a permanent FK to the `StormForecast` that was active at time of order creation. Traversing `DRIVEN_BY → HAS_SURGE_PROBABILITY → FOR_PARISH` reconstructs the exact surge probability the coordinator was looking at when they issued the order. This makes the question *"was this staging decision proportional to the known threat?"* answerable from the ontology graph — no email chains, no reconstructed timelines.

### `DisasterEvent.wasPreStaged`

Every rescue event recorded in the `DisasterEvent` archive carries a boolean: was the responding asset pre-staged in this parish before landfall, or did it arrive reactively? This field is the foundation of the learning loop: after each storm, LEVEE computes the median `responseTimeMin` for `wasPreStaged = true` vs. `wasPreStaged = false` events, by parish, and feeds that delta back into the `recommendedAssets` calibration. The platform improves with every storm it survives.

**The GAO argument in one sentence:** Because `DRIVEN_BY` links order to forecast and `wasPreStaged` links outcome to order, a post-event investigator can answer *"Given what the NHC said at T-72, did we put the right assets in the right parishes?"* from a single ontology traversal — not from six months of document discovery.

---

## AIP Logic Functions

Three TypeScript functions transform raw pipeline outputs into operational decisions. Each is a standalone module pasted into Palantir AIP Logic and wired to the ontology.

### `computeParishRiskScore` — `parish_risk_score.ts`

Produces a **0–100 composite risk score** and actionable `RiskTier` for one parish by fusing four independent sensor streams with empirically-grounded weights:

| Component | Weight | Rationale |
|-----------|--------|-----------|
| NHC surge probability | **40%** | Primary threat driver — the NHC cone is the only forecast with statutory authority |
| USACE levee vulnerability | **25%** | Structural failure multiplies flood depth; Katrina's St. Bernard flooding came through failed and overtopped levees along the MRGO and Lake Borgne |
| USGS gauge reading | **20%** | Current-conditions signal that surge is already building before the model updates |
| Asset strain | **15%** | Reserve capacity indicator — a parish with 8/8 assets deployed cannot absorb escalation |

| Tier | Score | Recommended assets | Operational posture |
|------|-------|--------------------|---------------------|
| NORMAL | 0–24 | 2 | Standard watch |
| ELEVATED | 25–49 | 5 | Forward-stage swift water |
| HIGH | 50–74 | 8 | Full pre-positioning; open shelters |
| CRITICAL | 75–100 | 12 | Maximum mobilisation; mutual aid |

### `checkCompoundingStorm` — `compounding_storm_flag.ts`

Detects whether a new storm is striking infrastructure still recovering from a prior event within a **90-day window**, and returns a `riskMultiplier ≥ 1.0` that scales the base risk score:

```
linearDegradation = max(0, 1 − daysSince / 180)
riskMultiplier    = 1 + (degradation × leveeVuln × surgeProb)
```

Illustrated on the Laura → Delta sequence (August 27 to October 9, 2020 = 43 days; Delta made landfall 12 miles east of Laura's landfall point, per [NWS Lake Charles](https://www.weather.gov/lch/2020delta)): the model produces `riskMultiplier ≈ 1.30×`. The 1.30× figure is a modeling assumption; no published assessment quantifying Laura–Delta compounding has been found to validate it.

### `computeKatrinaBenchmark` — `katrina_benchmark.ts`

Anchors every current forecast to the 2005 worst-case reference event. For each parish, it computes how the projected surge compares to Katrina's peak, scales the 2005 rescue count proportionally, and translates that into a concrete **SwiftWater team deployment request**:

```
projectedRescues      = round(katrina2005Rescues × currentSurge / katrina2005Surge)
swiftWaterTeamsNeeded = ceil(projectedRescues / 2250)
isKatrinaLevelEvent   = currentSurge / katrina2005Surge ≥ 0.90
```

*The constant 2,250 rescues per team is a planning assumption, not a figure from the after-action record. Read as ~60 teams, it implies ~135,000 rescues, more than twice GAO's estimate of 60,000 people stranded; it should be recalibrated (see [docs/FACT_CHECK.md](docs/FACT_CHECK.md)).*

---

## Repository Structure

```
levee-louisiana-aip/
│
├── pipelines/                   Python data ingestion (4 pipelines)
│   ├── nhc_forecast.py            NHC CurrentStorms.json + cone KMZ → StormForecast, SurgeProbability
│   ├── usgs_gauges.py             USGS WaterML2 parse → GaugeReading objects
│   ├── army_corps_levee.py        USACE NLD → LeveeSegment + vulnerability scores
│   ├── noaa_slosh.py              SLOSH lookup table → SurgeForecast by parish
│   └── tests/                   183 unit tests · 100% passing
│       ├── test_nhc_forecast.py   46 tests
│       ├── test_usgs_gauges.py    40 tests
│       ├── test_army_corps.py     53 tests
│       └── test_noaa_slosh.py     44 tests
│
├── logic-functions/             TypeScript AIP Logic functions
│   ├── parish_risk_score.ts       4-factor composite risk score (40/25/20/15 weights)
│   ├── compounding_storm_flag.ts  90-day prior-storm compounding risk detector
│   ├── katrina_benchmark.ts       Surge comparison + rescue projection vs. 2005 baseline
│   ├── tests/                   98 unit tests · all math pre-verified
│   └── LOGIC_FUNCTIONS.md       Full function documentation
│
├── ontology/
│   ├── ONTOLOGY_SPEC.md           11 object types, 14 named link types (v2.0)
│   └── ONTOLOGY_DIAGRAM.md        Mermaid ER diagram + link type reference
│
├── docs/
│   ├── LEVEE_AGENT_SYSTEM_PROMPT.md  Production AIP agent prompt + 12-point self-critique
│   └── EVAL_SUITE.json               6 AIP Evals test cases (4 demo queries + synthesis + scope)
│
├── .github/workflows/test.yml   CI: pytest (Python 3.12) + tsc --noEmit and jest (Node 20) on push to main
├── data/                        Pipeline outputs (gitignored)
└── portfolio/                   Palantir portfolio artifacts
    ├── WORKSHOP_SPEC.md           Workshop layout, panel bindings, pipeline schedules
    └── ACTION_TYPES.md            AssetDeploymentOrder + 2 supporting action type definitions
```

---

## Setup

```bash
# Python pipelines (183 tests)
pip install -r pipelines/requirements.txt
pytest pipelines/tests/ -v

# TypeScript logic functions (requires Node.js ≥ 18)
cd logic-functions
npm install
npm test
```

CI runs both automatically on every push to `main` — see [`.github/workflows/test.yml`](.github/workflows/test.yml).

---

## Tags

`palantir` `foundry` `aip` `dhs` `fema` `louisiana` `hurricane` `katrina` `typescript` `python` `emergency-management` `gohsep` `ontology` `pre-positioning` `new-orleans`

---

*Portfolio project for the Palantir DS Build-to-Apply program. Not affiliated with GOHSEP, FEMA, NOAA, or USACE.*
