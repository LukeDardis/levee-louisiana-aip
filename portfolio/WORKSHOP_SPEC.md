# LEVEE Workshop Specification
## Palantir Foundry Workshop — GOHSEP Emergency Coordinator Interface

*This document specifies the layout, ontology bindings, and interaction model for
the LEVEE Foundry Workshop. It is a design specification for the Palantir AIP build —
not a deployed configuration file.*

---

## Overview

The LEVEE Workshop is the primary interface for GOHSEP emergency coordinators in the
72-hour window before a Gulf Coast hurricane landfall. Every panel draws from a live
ontology object; no panel contains hardcoded or dashboard-specific calculations.

**Target users:** Emergency coordinators at the Louisiana Governor's Office of Homeland
Security and Emergency Preparedness (GOHSEP), with read access to all ontology objects
and write access limited to `AssetDeploymentOrder` creation.

**Layout:** Single-page application. Responsive 12-column grid with four functional zones:

```
┌─────────────────────────────────────────────────────────────────┐
│  STORM HEADER BAR  —  storm name · T-minus · NHC advisory age   │
├───────────────┬──────────────────────────┬──────────────────────┤
│  RISK MATRIX  │     METRO MAP            │  LEVEE AGENT CHAT    │
│  (5 parishes) │  (GeoShape + assets)     │  (AIP agent widget)  │
│               │                          │                      │
├───────────────┴──────────────────────────┤                      │
│  ASSET PANEL  |  GAUGE PANEL             │                      │
│  (staging)    |  (live gauge readings)   │                      │
└───────────────┴──────────────────────────┴──────────────────────┘
```

---

## Zone 1 — Storm Header Bar

**Type:** Static header strip (full width)

**Ontology source:** `StormForecast` (most recent `issuedAt`)

| Widget | Binding | Display |
|--------|---------|---------|
| Storm name + category | `StormForecast.stormName` + `StormEvent.category` | "Hurricane Helene — Category 3" |
| T-minus countdown | `StormForecast.hoursToLandfall` | "T-38 hours to landfall" (live countdown) |
| NHC advisory age | `StormForecast.issuedAt` | "NHC Advisory 18A · issued 3 hr ago" |
| Data freshness flag | Computed: `now − issuedAt > 12 hr` | ⚠ banner if stale |
| Projected landfall | `StormForecast.trackLandfallParishId` → `Parish.parishName` | "Projected landfall: Plaquemines Parish" |

**Stale data rule:** If `now − StormForecast.issuedAt > 12 hours`, the header turns
amber and displays: *"⚠ NHC data is [N] hours old — new advisory may be pending."*

---

## Zone 2 — Risk Matrix Panel

**Type:** Ranked table with inline tier badges

**Ontology source:** `Parish` (all 5) + `SurgeProbability` (latest per parish) +
derived `leveeVulnerabilityScore` from `LeveeSegment` + `GaugeReading` (latest per parish)

**Default sort:** `ParishRiskScore.compositeScore` descending (highest risk first)

| Column | Source | Format |
|--------|--------|--------|
| Parish | `Parish.parishName` | Text |
| Risk Tier | `computeParishRiskScore` output | Colored badge: NORMAL (grey) / ELEVATED (yellow) / HIGH (orange) / CRITICAL (red) |
| Composite Score | `ParishRiskScore.compositeScore` | 0–100 integer |
| Surge Probability | `SurgeProbability.probability` | Percentage, e.g. "84%" |
| Levee Vulnerability | Derived from `LeveeSegment.status` | 0.00–1.00 decimal |
| Gauge Status | `GaugeReading.floodStageExceeded` | "FLOOD STAGE EXCEEDED" badge or "Normal" |
| Recommended Assets | `ParishRiskScore.recommendedAssets` | Integer count |
| Staged / Total | Count of `STAGED_IN` links vs. `recommendedAssets` | "3 / 8" with red highlight if under |

**Row interaction:** Clicking a parish row filters the Asset Panel (Zone 4) to show
only assets staged in or available for that parish.

**Katrina tooltip:** Hovering any parish row shows a tooltip with the Katrina 2005
reference: peak surge (ft), rescue events, and `computeKatrinaBenchmark` comparison
for the current surge forecast.

---

## Zone 3 — Metro Map Panel

**Type:** Geospatial map with layered overlays

**Base layer:** OpenStreetMap / Mapbox (configured in Foundry)

**Ontology overlays:**

| Layer | Source | Styling |
|-------|--------|---------|
| Parish boundaries | `Parish.boundary` (GeoShape) | Filled polygon, color = risk tier |
| Levee segments | `LeveeSegment.location` (GeoShape) | Line: green = Intact, amber = Compromised, red = Breached/Overtopped |
| Staging areas | `StagingArea.location` (GeoPoint) | Pentagon icon, label = name + occupancy |
| Asset locations | `ResponseAsset.currentParishId` via `STAGED_AT` → `StagingArea.location` | Icon by asset type (boat = SwiftWater, truck = USAR, cross = MedicalStrike) |
| USGS gauges | `GaugeReading.gaugeId` (coordinates from USGS metadata) | Circle: blue = normal, red = flood stage exceeded |
| NHC cone | `StormForecast.nhcForecastUrl` (fetched at display time) | Translucent cone polygon |

**Map interactions:**
- Click a `StagingArea` icon → opens staging area detail panel (capacity, occupancy, asset list)
- Click a `LeveeSegment` line → shows segment name, design elevation, status, last inspection date
- Click an asset icon → opens asset detail (type, agency, status, location history link)

---

## Zone 4 — Asset Staging Panel

**Type:** Filterable list + action trigger

**Ontology source:** `ResponseAsset` + `StagingArea` + `AssetDeploymentOrder` (pending orders)

**Default view:** All `ResponseAsset` objects where `status = "available"`, sorted by
`assetType` then `currentParishId`.

| Column | Source | Format |
|--------|--------|--------|
| Asset Name | `ResponseAsset.assetName` | Text |
| Type | `ResponseAsset.assetType` | Badge: SwiftWater / USAR / MedicalStrike / LogisticsUnit |
| Agency | `ResponseAsset.agency` | Text |
| Current Location | `ResponseAsset.currentParishId` + `STAGED_AT` → `StagingArea.areaName` | "Kenner StagingArea (Jefferson)" |
| Status | `ResponseAsset.status` | Badge: Available / Deployed / InTransit / OutOfService |
| Pending Order | Link to `AssetDeploymentOrder` if `orderStatus = "pending"` | "Order #A-0042 pending approval" |

**Action button:** `+ Create Deployment Order` — opens the `AssetDeploymentOrder`
action form (see Action Types specification). Button is disabled if no parish row is
selected in the Risk Matrix.

---

## Zone 5 — Gauge Reading Panel

**Type:** Auto-refreshing metric strip (below Asset Panel)

**Ontology source:** `GaugeReading` (latest per gauge, filtered to 5-parish metro)

**Update cadence:** Refreshes every 15 minutes (matches USGS NWIS cadence)

| Column | Source | Format |
|--------|--------|--------|
| Gauge ID | `GaugeReading.gaugeId` | Hyperlink to USGS NWIS gauge page |
| Parish | Resolved via geographic join to `Parish` | Text |
| Height (ft) | `GaugeReading.gaugeHeightFt` | Numeric, 1 decimal place |
| Flood Stage (ft) | `GaugeReading.floodStageFt` | Numeric |
| Deviation | `GaugeReading.deviationFromNormal` | "+2.3 ft above normal" |
| Status | `GaugeReading.floodStageExceeded` | Red "EXCEEDED" badge or green "Normal" |
| Last Updated | `GaugeReading` object timestamp | "4 min ago" |

**Stale gauge rule:** If `now − GaugeReading.timestamp > 30 minutes`, row turns amber
and shows: *"⚠ Gauge data stale — last reading [N] min ago."*

---

## Zone 6 — LEVEE Agent Chat Panel

**Type:** AIP Agent chat widget (right-side fixed panel)

**Agent:** LEVEE — Louisiana Hurricane Response Coordinator
(system prompt: `docs/LEVEE_AGENT_SYSTEM_PROMPT.md`)

**Context injection:** The Workshop automatically injects the following live values
into the agent's context at session start:

```
Active StormForecast: { forecastId, stormName, hoursToLandfall, issuedAt }
Current ParishRiskScores: [ { parishId, compositeScore, tier, recommendedAssets } × 5 ]
Active GaugeAlerts: [ gaugeId list where floodStageExceeded = true ]
Compromised LeveeSegments: [ segmentId list where status != "Intact" ]
```

**Suggested prompts** (pre-populated chips below the input box):
- "What does the current NHC forecast show for all five parishes?"
- "What assets should I stage in St. Bernard in the next 24 hours?"
- "Show me Katrina comparison for the current surge forecast."
- "If I move both swift water teams to St. Bernard, what does Jefferson look like?"

**Action integration:** When the agent drafts an `AssetDeploymentOrder` recommendation,
it renders a "Prepare Order" button inside the chat bubble. Clicking it opens the
action form pre-filled with the asset, parish, and rationale from the recommendation.
The coordinator reviews and signs — the agent never submits on its own.

---

## Workshop Permissions

| Role | Read | Create AssetDeploymentOrder | Approve AssetDeploymentOrder |
|------|------|-----------------------------|------------------------------|
| GOHSEP Coordinator | ✓ | ✓ | ✓ |
| FEMA Liaison | ✓ | ✓ | — |
| Data Analyst | ✓ | — | — |
| LEVEE Agent | ✓ (ontology only) | — (proposes only) | — |

*Permissions are enforced at the Foundry platform layer — not in the Workshop
configuration.*

---

## Pipeline Schedules

The four data pipelines must be scheduled in Foundry to match their upstream source
cadence. The Workshop auto-refreshes when new ontology objects are written.

| Pipeline | Source cadence | Foundry schedule | Stale threshold |
|----------|---------------|------------------|-----------------|
| `nhc_forecast.py` | Every 6 hours (NHC advisory) | Every 6 hours, offset +5 min | 12 hours |
| `usgs_gauges.py` | Every 15 minutes (NWIS) | Every 15 minutes | 30 minutes |
| `army_corps_levee.py` | Daily (NLD) | Daily at 02:00 UTC | 48 hours |
| `noaa_slosh.py` | Every 6 hours (active storm) | Every 6 hours, offset +10 min | 12 hours |

**Storm activation:** Pipelines run on their standard schedule year-round, but the
Workshop displays the storm-active view only when an `StormForecast` object with
`stormName ≠ "No Active Storm"` and `hoursToLandfall > 0` exists.
