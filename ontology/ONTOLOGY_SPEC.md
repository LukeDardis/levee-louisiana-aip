# LEVEE Platform — Palantir Ontology Specification

**Mission:** Hurricane pre-positioning for the 5-parish New Orleans metro (Orleans, Jefferson, St. Bernard, Plaquemines, St. Tammany).  
**Platform:** Palantir AIP / Foundry Ontology SDK  
**Version:** 2.0 | **Date:** 2026-05-06

> **v2.0 Change Log** — Seven structural fixes applied after FDE critique of v1.0.
>
> | Fix | Issue | Resolution |
> |---|---|---|
> | 1 | Flat `surgeProb_*` columns on `StormForecast` | Replaced with `SurgeProbability` object type + `HAS_SURGE_PROBABILITY` link |
> | 2 | `DisasterEvent.assetId` FK implied single responder | Removed FK; `RESPONDED_BY` promoted to explicit **multi-link** |
> | 3 | `StagingArea.currentOccupancy` was manually maintained | Added `ResponseAsset STAGED_AT StagingArea` link; `currentOccupancy` is now DERIVED |
> | 4 | No temporal tracking of asset locations | Added `AssetLocationHistory` object type + `HAS_LOCATION_HISTORY` link |
> | 5 | `LeveeSegment` had no relationship to forecasts | Added `LeveeSegment EXPOSED_TO StormForecast` link with derived `overtoppingRiskScore` |
> | 6 | `AgencyMessage` resource requests had no asset linkage | Added `AgencyMessage REQUESTS ResponseAsset` link |
> | 7 | No parent object grouping a storm's forecasts and events | Added `StormEvent` object type with `COMPRISES` and `GENERATED` links |
>
> **Object types:** 11 | **Named link types:** 14

---

## Design Principles

1. **Audit by default.** Every staging decision links to the NHC forecast that justified it — replicating the post-Katrina lesson that accountability requires immutable decision trails.
2. **Operational clarity.** Object types map 1:1 to nouns used in FEMA/GOHSEP after-action reports, not generic EM abstractions.
3. **Derived properties are first-class.** Risk scores, fatal surge thresholds, and Katrina comparisons are computed fields on the ontology — not dashboard widgets — so every downstream function, action, and workshop uses a single authoritative value.
4. **Data operations, not schema migrations.** Extensible structures (surge probabilities per parish, asset location history) are modeled as related objects, not flat array columns. Adding a 6th parish is an ETL operation, not an ontology schema change.
5. **Temporal completeness.** Every location-sensitive object carries time-series history or links to an object that does. The question "where was asset X at T-48 hours before landfall?" must be answerable by ontology traversal alone.

---

## Object Types

---

### 1. Parish

**Operational definition:** A Louisiana parish within the 5-parish New Orleans metro; the primary unit of emergency jurisdiction, evacuation authority, and surge-risk assessment.

**Primary analytical question:** *Which parishes are at fatal surge risk right now, and do we have enough pre-staged assets to cover them before the storm arrives?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `parishId` | String (PK) | FIPS code (e.g., `22071` = Orleans) |
| `parishName` | String | Display name |
| `population` | Integer | 2020 Census |
| `boundary` | GeoShape | Parish boundary polygon |
| `surgeZone` | Enum: `A / B / C / D` | SLOSH zone; A = highest risk |
| `evacuationOrder` | Enum: `None / Voluntary / Mandatory` | Current order status; updated via Action |
| `fatalSurgeThresholdFt` | Double **[DERIVED]** | Elevation below which surge becomes life-threatening; computed from USGS NED mean elevation minus 2 ft safety margin |
| `parishRiskScore` | Double **[DERIVED]** | 0–100 composite: surge probability × population density × asset gap — see formula in Derived Property Definitions |
| `katrinaComparison` | String **[DERIVED]** | Natural-language comparison to Katrina 2005 surge depth at this parish; e.g., "Projected surge 14 ft — exceeds 2005 Katrina inundation of 12 ft" |

**Sensitivity flags:** None. Population is aggregate Census data, not PII.

---

### 2. ResponseAsset

**Operational definition:** A discrete deployable resource — crew, vessel, or aircraft — that can be pre-staged or dispatched in response to a hurricane event.

**Primary analytical question:** *Where is each asset right now and at any prior point in time, what is its readiness status, and how does the current distribution match predicted surge demand by parish?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `assetId` | String (PK) | Agency-issued unit ID |
| `assetName` | String | Human-readable callsign (e.g., "LANG Swift-7") |
| `assetType` | Enum: `SwiftWater / USAR / CoastGuardHelo / NationalGuard / MedicalStrike` | Operational category |
| `agency` | Enum: `FEMA / GOHSEP / USCG / LANG / LSP` | Controlling agency |
| `currentParishId` | String (FK → Parish) | Snapshot of current parish for fast aggregation queries; derived from the most recent `AssetLocationHistory` record |
| `status` | Enum: `Staged / Deployed / Returning / Unavailable` | Real-time readiness |
| `personnelCount` | Integer | Crew size |
| `capabilities` | Array\<String\> | E.g., `["hoist_rescue", "night_vision", "swift_water_class_IV"]` |

**Sensitivity flags:** None at record level. `personnelCount` + `currentParishId` combination should not be used for individual tracking (operational security).

> **Note (Fix 4):** `currentParishId` is a denormalized snapshot maintained for aggregation performance. Authoritative point-in-time location is tracked via the `HAS_LOCATION_HISTORY` link to `AssetLocationHistory` objects. The question "where was this asset at T-48 hours?" must use the history chain, not this field.

---

### 3. DisasterEvent

**Operational definition:** A single recorded incident requiring emergency response during or after a hurricane — the ground-truth record of what actually happened, used for post-event analysis and future pre-positioning calibration.

**Primary analytical question:** *Were pre-staged assets faster than non-pre-staged assets, and which event types by parish were systematically under-resourced?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `eventId` | String (PK) | |
| `eventDate` | Timestamp | UTC |
| `eventType` | Enum: `WaterRescue / MedicalCall / EvacuationAssist / BodyRecovery / InfrastructureFailure` | |
| `location` | GeoPoint | Incident GPS coordinates |
| `parishId` | String (FK → Parish) | |
| `stormEventId` | String (FK → StormEvent) | Parent storm — enables cross-storm incident aggregation |
| `surgeDepthFt` | Double | Measured or estimated at incident location |
| `outcomeStatus` | Enum: `Resolved / Fatal / Ongoing / Transferred` | |
| `responseTimeMin` | Integer | Minutes from dispatch to on-scene |
| `wasPreStaged` | Boolean | True if the primary responding asset had a valid `AssetDeploymentOrder` to this parish before landfall; snapshot flag set at event creation |
| `conditions` | String | Narrative conditions at time of event |
| `lessonsLearned` | String | Post-event AAR note |

> **Note (Fix 2):** `assetId` FK removed. Responding assets are modeled exclusively via the `RESPONDED_BY` multi-link, which supports one-to-many (a single event can be responded to by multiple assets — e.g., a SwiftWater team hands off to a MedicalStrike team). `wasPreStaged` is set at event creation based on whether the first-responding asset had a pre-landfall `AssetDeploymentOrder` to the incident parish.

**Sensitivity flags:** `location` + `outcomeStatus = Fatal` + `eventDate` combination may allow indirect identification of decedents — **Sensitive / Restricted** for external sharing. `conditions` and `lessonsLearned` may contain identifying operational details — **Internal Only**.

---

### 4. StormForecast

**Operational definition:** A single NHC advisory snapshot, captured at a point in time, providing the official probabilistic storm track and surge forecasts that drive all pre-positioning decisions.

**Primary analytical question:** *Given the current NHC forecast, which parishes have surge probabilities above the action threshold, and how has the forecast cone evolved over the last 24 hours?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `forecastId` | String (PK) | NHC advisory number + issuance timestamp (e.g., `AL142024_AL24024A`) |
| `issuedAt` | Timestamp | NHC advisory issuance time UTC |
| `stormEventId` | String (FK → StormEvent) | Parent storm |
| `stormName` | String | Human-readable name (e.g., "Ida") — `stormEventId` is the authoritative link |
| `hoursToLandfall` | Integer | Hours until projected landfall at issuance time |
| `trackLandfallParishId` | String (FK → Parish) | Projected landfall parish |
| `maxWindsMph` | Integer | Maximum sustained winds at time of advisory |
| `nhcForecastUrl` | String | Canonical NHC advisory URL |

> **Note (Fix 1):** The five flat `surgeProb_*` columns have been removed. Per-parish surge probabilities are now stored as `SurgeProbability` objects linked via `HAS_SURGE_PROBABILITY`. This makes adding or removing a parish a data operation rather than a schema migration.

**Sensitivity flags:** None. All NHC data is public domain. Once an `AssetDeploymentOrder` links to a `StormForecast`, the forecast record is effectively **immutable** — modifying it would corrupt the Katrina audit trail.

---

### 5. AssetDeploymentOrder

**Operational definition:** A time-stamped, authority-tracked directive to move a specific response asset to a target parish at a specified number of hours before projected landfall — the core decision artifact that is retrospectively audited after every storm.

**Primary analytical question:** *For each staging decision made before any named storm, can we prove which NHC forecast justified it, who approved it, and whether the asset arrived on time?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `orderId` | String (PK) | |
| `assetId` | String (FK → ResponseAsset) | |
| `targetParishId` | String (FK → Parish) | |
| `forecastId` | String (FK → StormForecast) | NHC forecast advisory that triggered this order |
| `orderStatus` | Enum: `Planned / Active / Complete / Cancelled` | |
| `tMinusHours` | Integer | Hours before projected landfall this order was issued |
| `scheduledTime` | Timestamp | Wall-clock time asset should arrive at staging area |
| `rationale` | String **[IMMUTABLE]** | Free-text justification written at order creation; must not be edited post-approval; modifications trigger an audit event |
| `createdBy` | String **[PII]** | User or system that created the order |
| `approvedBy` | String **[PII]** | Approving authority |
| `agency` | String | Agency responsible for execution |

**Sensitivity flags:** `createdBy` and `approvedBy` are personnel identifiers — **PII / Internal Only**. `rationale` is immutable by design.

---

### 6. StagingArea

**Operational definition:** A named physical location — boat launch, helipad, field hospital, or supply depot — where response assets can be pre-positioned ahead of storm landfall.

**Primary analytical question:** *Which staging areas are at or near capacity, which are in parishes projected for fatal surge, and which must reserve capacity for post-storm rescue operations?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `areaId` | String (PK) | |
| `areaName` | String | E.g., "Chalmette Boat Launch", "Belle Chasse Naval Air Station" |
| `location` | GeoPoint | GPS centroid |
| `parishId` | String (FK → Parish) | Host parish |
| `areaType` | Enum: `BoatLaunch / Helipad / FieldHospital / SupplyDepot` | |
| `capacity` | Integer | Maximum asset slots |
| `currentOccupancy` | Integer **[DERIVED]** | Count of `ResponseAsset` objects currently linked via `STAGED_AT`; never manually updated |

> **Note (Fix 3):** `currentOccupancy` was a manually maintained integer in v1.0 — a staleness hazard in a fast-moving operational environment. It is now a derived count of active `STAGED_AT` links targeting this area. Any asset arriving or departing automatically updates this value through the link state, with no manual field update required.

**Sensitivity flags:** `location` of military staging areas (e.g., LANG facilities) should be **FOUO (For Official Use Only)** where applicable.

---

### 7. AgencyMessage

**Operational definition:** A multi-agency communication record — operational directive, resource request, SITREP, or alert — that can be linked to a specific incident, order, parish, or asset request for unified situational awareness.

**Primary analytical question:** *What was communicated between agencies in the 72 hours before landfall, were resource requests fulfilled before surge arrival, and which unfulfilled requests correlate with fatal outcomes?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `messageId` | String (PK) | |
| `senderAgency` | String | E.g., "USCG Sector New Orleans" |
| `recipientAgencies` | Array\<String\> | One or more recipient agency names |
| `messageText` | String | Full message body |
| `timestamp` | Timestamp | UTC |
| `messageType` | Enum: `Operational / Alert / ResourceRequest / SITREP` | |
| `linkedEventId` | String (FK → DisasterEvent, optional) | Lightweight reference; promote to link for traversal queries |
| `linkedOrderId` | String (FK → AssetDeploymentOrder, optional) | Lightweight reference |
| `linkedParishId` | String (FK → Parish, optional) | Lightweight reference |

> **Note (Fix 6):** The new `REQUESTS` link type (`AgencyMessage → ResponseAsset`) connects resource request messages to the specific asset being requested, enabling traceability analysis: which requests were fulfilled, which were denied, and whether unfulfilled requests correlate with `Fatal` outcome events in the same parish.

**Sensitivity flags:** `messageText` is **Sensitive / Internal Only** — may contain operational details, personnel assignments, or pre-decisional information. Export requires agency review.

---

### 8. LeveeSegment

**Operational definition:** A discrete section of the Greater New Orleans hurricane protection system, tracked for structural status and design elevation to assess whether the levee network will contain projected surge.

**Primary analytical question:** *Are any levee segments in the projected surge path already compromised or at risk of overtopping given the current forecast, and which parishes will be unprotected if they fail?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `segmentId` | String (PK) | USACE segment ID |
| `segmentName` | String | E.g., "Lower 9th Ward Floodwall — Sector 3" |
| `location` | GeoShape | Centerline polyline |
| `parishId` | String (FK → Parish) | Host parish |
| `designElevationFt` | Double | NAVD88 design crest elevation |
| `status` | Enum: `Intact / Compromised / Breached / Overtopped` | Current structural status |
| `lastInspectionDate` | Timestamp | Most recent USACE inspection |

> **Note (Fix 5):** `LeveeSegment` now links to `StormForecast` via `EXPOSED_TO`, carrying a derived `overtoppingRiskScore` link property. This enables the query: "For all segments in the projected surge path, which have a design elevation below the projected surge height from the current advisory?" without requiring a pipeline join.

**Sensitivity flags:** `status = Breached / Compromised` combined with `location` is operationally sensitive during an active event — **FOUO**. Do not expose via public-facing APIs during an active hurricane.

---

### 9. SurgeProbability *(new in v2.0 — Fix 1)*

**Operational definition:** A single per-parish surge probability record within a specific NHC advisory — the normalized, extensible replacement for the flat `surgeProb_*` columns that previously lived on `StormForecast`.

**Primary analytical question:** *For the current NHC advisory, what is the probability and projected surge height for each parish, and has that probability crossed the action threshold since the last advisory?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `surgeProbId` | String (PK) | Composite: `{forecastId}_{parishId}` |
| `forecastId` | String (FK → StormForecast) | Parent advisory |
| `parishId` | String (FK → Parish) | Target parish |
| `probability` | Double | 0.0–1.0 probability of fatal surge at this parish |
| `surgeCategory` | Enum: `MINIMAL / LOW / MEDIUM / HIGH / EXTREME` | Categorical label for UI display |
| `projectedSurgeFt` | Double | SLOSH model projected surge height in feet NAVD88 |
| `issuedAt` | Timestamp | Denormalized from parent `StormForecast.issuedAt` for time-series query performance |

**Sensitivity flags:** None. All NHC/SLOSH data is public domain.

> **Extensibility note:** Adding a 6th parish (e.g., St. Charles) requires no ontology schema change — only new `SurgeProbability` records with the new `parishId`. This was impossible in the v1.0 flat-column design.

---

### 10. AssetLocationHistory *(new in v2.0 — Fix 4)*

**Operational definition:** A time-stamped snapshot of a response asset's location and status, forming a complete movement log from pre-storm staging through post-storm demobilization.

**Primary analytical question:** *Where was each asset at T-72, T-48, and T-24 hours before landfall — and does the actual movement history match the `AssetDeploymentOrders` that were issued?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `locationId` | String (PK) | |
| `assetId` | String (FK → ResponseAsset) | |
| `parishId` | String (FK → Parish, optional) | Coarse location when staging area is not yet assigned |
| `stagingAreaId` | String (FK → StagingArea, optional) | Precise staging location when known |
| `status` | Enum: `Staged / Deployed / Returning / InTransit / Unavailable` | Asset status at this point in time |
| `recordedAt` | Timestamp | UTC timestamp of this location snapshot |
| `source` | Enum: `Manual / SystemUpdate / GPS` | How this record was created |

**Sensitivity flags:** None at record level. Dense time-series of `assetId` + `parishId` + `recordedAt` reveals individual crew movement patterns — **Internal Only** for any export covering personnel-scale granularity.

---

### 11. StormEvent *(new in v2.0 — Fix 7)*

**Operational definition:** A named hurricane or tropical system — the parent object that groups all NHC advisories, disaster events, and deployment orders associated with a single storm, enabling cross-storm comparison queries.

**Primary analytical question:** *Comparing Katrina (2005) to the current storm, were pre-positioning actions taken at equivalent lead times given equivalent forecast information, and what outcomes differed?*

| Property | Type | Notes / Sensitivity |
|---|---|---|
| `stormEventId` | String (PK) | NHC designation (e.g., `AL122005` for Katrina) |
| `stormName` | String | Human-readable name (e.g., "Katrina", "Ida") |
| `year` | Integer | Year of landfall |
| `category` | Enum: `TD / TS / C1 / C2 / C3 / C4 / C5` | Peak Saffir-Simpson category at landfall |
| `landfallParishId` | String (FK → Parish) | Parish of actual landfall |
| `landfallTime` | Timestamp | UTC landfall time |
| `maxWindsMph` | Integer | Maximum sustained winds at landfall |
| `isKatrinaBaseline` | Boolean | True for AL122005 — marks the reference event against which all future storms are benchmarked |

**Sensitivity flags:** None. All NHC historical storm data is public domain.

> **Purpose (Fix 7):** In v1.0, a query like "compare Katrina vs. Ida pre-positioning" required filtering on the `stormName` string across `StormForecast` and `DisasterEvent` — a brittle string-match join. `StormEvent` makes this a first-class ontology traversal: `StormEvent → COMPRISES → StormForecast` and `StormEvent → GENERATED → DisasterEvent`.

---

## Link Types

---

### L1: ResponseAsset → STAGED_IN → Parish

| Attribute | Value |
|---|---|
| Source | `ResponseAsset` |
| Relationship | `STAGED_IN` |
| Target | `Parish` |
| Cardinality | Many-to-one |
| Analytical purpose | Coarse-grain asset aggregation by parish — enables fast gap-analysis queries ("count SwiftWater assets per parish") without requiring traversal through `StagingArea`. Kept as a direct link for performance despite being derivable via `STAGED_AT → StagingArea.parishId`. |

**Example traversal:** *"Show all `SwiftWater` assets currently `Staged` in parishes where the latest `SurgeProbability.surgeCategory = HIGH` or `EXTREME`, grouped by parish — flag any parish with fewer than 3 units."*

---

### L2: DisasterEvent → OCCURRED_IN → Parish

| Attribute | Value |
|---|---|
| Source | `DisasterEvent` |
| Relationship | `OCCURRED_IN` |
| Target | `Parish` |
| Cardinality | Many-to-one |
| Analytical purpose | Aggregates historical incident density and event type by parish to calibrate future `parishRiskScore` and asset pre-positioning ratios |

**Example traversal:** *"For Orleans Parish, return all `WaterRescue` events from `StormEvent.stormName = 'Katrina'`, grouped by `wasPreStaged`, and compare median `responseTimeMin` between the two groups."*

---

### L3: AssetDeploymentOrder → DEPLOYS → ResponseAsset

| Attribute | Value |
|---|---|
| Source | `AssetDeploymentOrder` |
| Relationship | `DEPLOYS` |
| Target | `ResponseAsset` |
| Cardinality | Many-to-one (one order deploys one asset; an asset may appear in multiple historical orders) |
| Analytical purpose | Reconstructs the complete deployment history of each asset across all storms; supports readiness and utilization analysis |

**Example traversal:** *"For LANG Swift-7, return all `AssetDeploymentOrders` in chronological order with `orderStatus`, `tMinusHours`, and linked `StormForecast → StormEvent.stormName`."*

---

### L4: AssetDeploymentOrder → TARGETS → Parish

| Attribute | Value |
|---|---|
| Source | `AssetDeploymentOrder` |
| Relationship | `TARGETS` |
| Target | `Parish` |
| Cardinality | Many-to-one |
| Analytical purpose | Answers "how many assets were ordered to each parish, at what lead time, for each storm" — the core pre-positioning audit query |

**Example traversal:** *"For Plaquemines Parish, return all `Active` deployment orders with `tMinusHours > 48`, joined to their linked `SurgeProbability.probability` for Plaquemines at the time of the linked `StormForecast`."*

---

### L5: DisasterEvent → RESPONDED_BY → ResponseAsset *(multi-link)*

| Attribute | Value |
|---|---|
| Source | `DisasterEvent` |
| Relationship | `RESPONDED_BY` |
| Target | `ResponseAsset` |
| Cardinality | **Many-to-many** — one event can link to multiple responding assets (e.g., a SwiftWater team performs rescue, a MedicalStrike team provides care); one asset can be linked to many historical events |
| Analytical purpose | Measures actual asset performance against pre-positioning intent; supports multi-asset incident analysis |

> **Note (Fix 2):** Promoted from a single FK property (`assetId`) on `DisasterEvent` to a first-class multi-link. This correctly models incidents where handoffs occur between multiple asset types and enables queries like "which events required both `SwiftWater` and `MedicalStrike` response?"

**Example traversal:** *"For all `Fatal` outcome events in St. Bernard Parish, traverse `RESPONDED_BY` to each responding asset, filter `wasPreStaged = true`, and calculate the pre-staged response rate across asset types."*

---

### L6: AssetDeploymentOrder → DRIVEN_BY → StormForecast ★

| Attribute | Value |
|---|---|
| Source | `AssetDeploymentOrder` |
| Relationship | `DRIVEN_BY` |
| Target | `StormForecast` |
| Cardinality | Many-to-one (many orders can reference the same advisory) |
| Analytical purpose | **Katrina audit trail.** Every staging decision permanently references the NHC forecast that justified it. Post-event, auditors can reconstruct exactly what commanders knew at the moment of decision and whether their response was proportional to the threat. |

**Example traversal:** *"For all `AssetDeploymentOrders` issued in the 72 hours before Katrina landfall, traverse `DRIVEN_BY → HAS_SURGE_PROBABILITY` to retrieve the `SurgeProbability.probability` for Orleans at time of each order — were high-surge forecasts met with proportional pre-staging?"*

---

### L7: StormForecast → HAS_SURGE_PROBABILITY → SurgeProbability *(new — Fix 1)*

| Attribute | Value |
|---|---|
| Source | `StormForecast` |
| Relationship | `HAS_SURGE_PROBABILITY` |
| Target | `SurgeProbability` |
| Cardinality | One-to-many (one advisory has one `SurgeProbability` record per parish) |
| Analytical purpose | Replaces the flat `surgeProb_*` column pattern; enables parish-extensible surge forecasts as a traversal from any advisory |

**Example traversal:** *"For the current advisory, traverse `HAS_SURGE_PROBABILITY` and filter `surgeCategory = EXTREME` — return the list of parishes and their `projectedSurgeFt`."*

---

### L8: SurgeProbability → FOR_PARISH → Parish *(new — Fix 1)*

| Attribute | Value |
|---|---|
| Source | `SurgeProbability` |
| Relationship | `FOR_PARISH` |
| Target | `Parish` |
| Cardinality | Many-to-one |
| Analytical purpose | Completes the forecast → parish traversal; enables reverse lookups ("for Orleans Parish, show all `SurgeProbability` records across all advisories for the current storm, ordered by `issuedAt`") |

**Example traversal:** *"For St. Bernard Parish, traverse `FOR_PARISH` (reverse) to retrieve all `SurgeProbability` records from the current storm, ordered by `issuedAt` — plot probability trend over the 5-day forecast window."*

---

### L9: ResponseAsset → STAGED_AT → StagingArea *(new — Fix 3)*

| Attribute | Value |
|---|---|
| Source | `ResponseAsset` |
| Relationship | `STAGED_AT` |
| Target | `StagingArea` |
| Cardinality | Many-to-one (many assets can be at one staging area; one asset is at one staging area at a time) |
| Analytical purpose | Granular staging location tracking; drives the derived `StagingArea.currentOccupancy` count; enables capacity management queries without manual occupancy updates |

**Example traversal:** *"For Belle Chasse Naval Air Station, traverse `STAGED_AT` (reverse) to return all currently staged assets by `assetType` — compare to `StagingArea.capacity` to flag overcapacity."*

---

### L10: ResponseAsset → HAS_LOCATION_HISTORY → AssetLocationHistory *(new — Fix 4)*

| Attribute | Value |
|---|---|
| Source | `ResponseAsset` |
| Relationship | `HAS_LOCATION_HISTORY` |
| Target | `AssetLocationHistory` |
| Cardinality | One-to-many (one asset has many timestamped location records) |
| Analytical purpose | Provides temporal asset tracking — the point-in-time answer to "where was this asset at T-48 hours before landfall?"; enables retrospective audit of whether deployment orders were executed on schedule |

**Example traversal:** *"For LANG Swift-7, traverse `HAS_LOCATION_HISTORY` and filter `recordedAt BETWEEN (landfall - 72h) AND landfall` — compare the observed movement timeline against all linked `AssetDeploymentOrders.scheduledTime`."*

---

### L11: LeveeSegment → EXPOSED_TO → StormForecast *(new — Fix 5)*

| Attribute | Value |
|---|---|
| Source | `LeveeSegment` |
| Relationship | `EXPOSED_TO` |
| Target | `StormForecast` |
| Cardinality | Many-to-many (a segment can be evaluated against many advisories; one advisory exposes many segments) |
| Link property | `overtoppingRiskScore` Double **[DERIVED]** — probability that projected surge exceeds this segment's `designElevationFt`; computed as `max(0, min(1, (projectedSurgeFt - designElevationFt) / 5.0))` where `projectedSurgeFt` is pulled from the linked `StormForecast → SurgeProbability` for this segment's parish |
| Analytical purpose | Connects structural infrastructure status directly to forecast data — enables the query "which non-Intact segments will likely overtop given the current advisory?" without a pipeline join |

**Example traversal:** *"For the current advisory, traverse `EXPOSED_TO` (reverse) from all `LeveeSegment` records in St. Bernard Parish — filter `status != Intact AND overtoppingRiskScore > 0.5` — return segment names and locations."*

---

### L12: AgencyMessage → REQUESTS → ResponseAsset *(new — Fix 6)*

| Attribute | Value |
|---|---|
| Source | `AgencyMessage` |
| Relationship | `REQUESTS` |
| Target | `ResponseAsset` |
| Cardinality | Many-to-many (one message can request multiple assets; one asset can be the subject of many request messages) |
| Analytical purpose | Links resource request messages to the specific assets being requested; enables fulfillment-rate analysis — "which requested assets were actually deployed, and which requests went unfulfilled?" |

**Example traversal:** *"For all `AgencyMessage` records with `messageType = ResourceRequest` in the 48 hours before landfall, traverse `REQUESTS` to retrieve the linked `ResponseAsset.status` — calculate the percentage of requested assets that were `Staged` or `Deployed` at landfall."*

---

### L13: StormEvent → COMPRISES → StormForecast *(new — Fix 7)*

| Attribute | Value |
|---|---|
| Source | `StormEvent` |
| Relationship | `COMPRISES` |
| Target | `StormForecast` |
| Cardinality | One-to-many (one storm produces many sequential advisories) |
| Analytical purpose | Groups all NHC advisories for a single named storm under one parent object — enables "show me the full forecast evolution for Katrina" without a brittle string-match filter |

**Example traversal:** *"For `StormEvent.stormName = 'Katrina'`, traverse `COMPRISES` to retrieve all `StormForecast` records ordered by `issuedAt`, and for each, traverse `HAS_SURGE_PROBABILITY → FOR_PARISH` for Orleans — plot the surge probability time series."*

---

### L14: StormEvent → GENERATED → DisasterEvent *(new — Fix 7)*

| Attribute | Value |
|---|---|
| Source | `StormEvent` |
| Relationship | `GENERATED` |
| Target | `DisasterEvent` |
| Cardinality | One-to-many |
| Analytical purpose | Groups all incident records by parent storm — the foundation of cross-storm comparison queries (Katrina 2005 vs. Ida 2021 vs. current event) for after-action and planning use |

**Example traversal:** *"For `isKatrinaBaseline = true`, traverse `GENERATED` to retrieve all `DisasterEvent` records by parish and `eventType` — compare total counts and `outcomeStatus` distributions to the same aggregation for the current storm."*

---

## Derived Property Definitions

### `Parish.parishRiskScore`
```
parishRiskScore =
  (max_surge_probability × 40)
  + (population / max_population_in_metro × 30)
  + (asset_gap_score × 30)

where:
  max_surge_probability = MAX(SurgeProbability.probability)
    for records WHERE parishId = this.parishId
    AND linked StormForecast = most recent advisory by issuedAt

  max_population_in_metro = 500,000 (Orleans baseline, 2020 Census)

  asset_gap_score = max(0, 1 - (staged_assets / required_assets_by_surge_zone))
    staged_assets = COUNT(ResponseAsset) WHERE STAGED_IN = this parish AND status = Staged
    required_assets_by_surge_zone: A=8, B=6, C=4, D=2 (operational baseline)
```

### `Parish.fatalSurgeThresholdFt`
```
fatalSurgeThresholdFt = mean_ground_elevation_NAVD88 - 2.0
```
Source: USGS National Elevation Dataset (NED), 30m resolution mean computed over parish boundary polygon.

### `Parish.katrinaComparison`
```
Template: "Projected surge {forecastSurgeFt} ft — {comparison} 2005 Katrina inundation of {katrinaSurgeFt} ft at this parish."
  comparison ∈ { "exceeds", "matches", "is below" }
  forecastSurgeFt = SurgeProbability.projectedSurgeFt
    WHERE parishId = this.parishId AND linked StormForecast = most recent advisory
  katrinaSurgeFt = static lookup from IPET post-Katrina report (USACE, 2006), keyed by parishId
```

### `StagingArea.currentOccupancy`
```
currentOccupancy = COUNT(ResponseAsset)
  WHERE ResponseAsset STAGED_AT this StagingArea
  AND ResponseAsset.status IN (Staged, Deployed)
```
Computed by the ontology SDK at query time from live link state. No manual update required or permitted.

### `LeveeSegment EXPOSED_TO StormForecast → overtoppingRiskScore` (link property)
```
overtoppingRiskScore = max(0, min(1, (projectedSurgeFt - designElevationFt) / 5.0))

where:
  projectedSurgeFt = SurgeProbability.projectedSurgeFt
    WHERE parishId = this LeveeSegment.parishId
    AND forecastId = linked StormForecast.forecastId
  designElevationFt = this LeveeSegment.designElevationFt
  5.0 ft = normalization factor (surge 5 ft above design elevation → score = 1.0)
```
