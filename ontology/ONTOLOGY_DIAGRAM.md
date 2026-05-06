# LEVEE Platform — Ontology Diagram

**5-Parish New Orleans Metro Hurricane Pre-Positioning Platform**  
11 object types · 14 named link types · Palantir AIP Ontology · v2.0

---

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

    %% ── Named Link Types ──────────────────────────────────────────
    %% L1: ResponseAsset STAGED_IN Parish
    ResponseAsset }o--|| Parish : "STAGED_IN"

    %% L2: DisasterEvent OCCURRED_IN Parish
    DisasterEvent }o--|| Parish : "OCCURRED_IN"

    %% L3: AssetDeploymentOrder DEPLOYS ResponseAsset
    AssetDeploymentOrder }o--|| ResponseAsset : "DEPLOYS"

    %% L4: AssetDeploymentOrder TARGETS Parish
    AssetDeploymentOrder }o--|| Parish : "TARGETS"

    %% L5: DisasterEvent RESPONDED_BY ResponseAsset (MULTI-LINK)
    DisasterEvent }o--|{ ResponseAsset : "RESPONDED_BY"

    %% L6: AssetDeploymentOrder DRIVEN_BY StormForecast
    %% ★ Katrina audit trail — every staging decision permanently
    %% references the NHC forecast that justified it.
    AssetDeploymentOrder }o--|| StormForecast : "DRIVEN_BY ★"

    %% L7: StormForecast HAS_SURGE_PROBABILITY SurgeProbability
    StormForecast ||--|{ SurgeProbability : "HAS_SURGE_PROBABILITY"

    %% L8: SurgeProbability FOR_PARISH Parish
    SurgeProbability }o--|| Parish : "FOR_PARISH"

    %% L9: ResponseAsset STAGED_AT StagingArea
    ResponseAsset }o--|| StagingArea : "STAGED_AT"

    %% L10: ResponseAsset HAS_LOCATION_HISTORY AssetLocationHistory
    ResponseAsset ||--|{ AssetLocationHistory : "HAS_LOCATION_HISTORY"

    %% L11: LeveeSegment EXPOSED_TO StormForecast
    %% (link carries derived overtoppingRiskScore property)
    LeveeSegment }o--|{ StormForecast : "EXPOSED_TO"

    %% L12: AgencyMessage REQUESTS ResponseAsset
    AgencyMessage }o--|{ ResponseAsset : "REQUESTS"

    %% L13: StormEvent COMPRISES StormForecast
    StormEvent ||--|{ StormForecast : "COMPRISES"

    %% L14: StormEvent GENERATED DisasterEvent
    StormEvent ||--|{ DisasterEvent : "GENERATED"

    %% ── Supporting FK Relationships ───────────────────────────────
    StagingArea }o--|| Parish : "located_in"
    LeveeSegment }o--|| Parish : "protects"
    StormForecast }o--o| Parish : "landfall_target"
    StormEvent }o--o| Parish : "landfall_parish"
    AssetLocationHistory }o--o| Parish : "coarse_location"
    AssetLocationHistory }o--o| StagingArea : "precise_location"
```

---

## Link Type Reference

| # | Link | Source | Target | Cardinality | Purpose |
|---|---|---|---|---|---|
| L1 | `STAGED_IN` | ResponseAsset | Parish | M:1 | Coarse asset distribution for gap analysis |
| L2 | `OCCURRED_IN` | DisasterEvent | Parish | M:1 | Historical incident density by parish |
| L3 | `DEPLOYS` | AssetDeploymentOrder | ResponseAsset | M:1 | Asset deployment history across storms |
| L4 | `TARGETS` | AssetDeploymentOrder | Parish | M:1 | Pre-positioning destination audit |
| L5 | `RESPONDED_BY` | DisasterEvent | ResponseAsset | **M:M** | Multi-asset incident response tracking |
| L6 | `DRIVEN_BY ★` | AssetDeploymentOrder | StormForecast | M:1 | **Katrina audit trail** |
| L7 | `HAS_SURGE_PROBABILITY` | StormForecast | SurgeProbability | 1:M | Extensible per-parish surge forecasts |
| L8 | `FOR_PARISH` | SurgeProbability | Parish | M:1 | Reverse-lookup: parish surge history |
| L9 | `STAGED_AT` | ResponseAsset | StagingArea | M:1 | Granular staging location; drives derived occupancy |
| L10 | `HAS_LOCATION_HISTORY` | ResponseAsset | AssetLocationHistory | 1:M | Temporal asset tracking |
| L11 | `EXPOSED_TO` | LeveeSegment | StormForecast | M:M | Overtopping risk per segment per advisory |
| L12 | `REQUESTS` | AgencyMessage | ResponseAsset | M:M | Resource request fulfillment traceability |
| L13 | `COMPRISES` | StormEvent | StormForecast | 1:M | Group all advisories under one storm |
| L14 | `GENERATED` | StormEvent | DisasterEvent | 1:M | Group all incidents under one storm |

---

> **★ DRIVEN_BY — Katrina Audit Trail**
>
> The `DRIVEN_BY` link is the ontology's most consequential design decision.
> After Hurricane Katrina (2005), post-event investigations could not reconstruct
> *what forecast information commanders had in hand* when staging decisions were made,
> because orders and forecasts were stored in separate systems with no durable link.
>
> In LEVEE, every `AssetDeploymentOrder` carries an immutable FK to the exact
> `StormForecast` advisory that was current at time of order creation. Via the `DRIVEN_BY`
> chain — order → forecast → `HAS_SURGE_PROBABILITY` → parish surge probabilities —
> a 2035 auditor can answer: *"Did the commander pre-stage proportionally to what the
> NHC said at T-72 hours?"* No reconstruction. No ambiguity. No missing records.

---

> **v2.0 Design Changes vs. v1.0**
>
> | Change | v1.0 | v2.0 |
> |---|---|---|
> | Surge data per parish | 5 flat columns on `StormForecast` | `SurgeProbability` object + L7/L8 links |
> | Multi-asset incidents | Single `assetId` FK on `DisasterEvent` | L5 `RESPONDED_BY` multi-link |
> | Staging area occupancy | Manually maintained `Integer` | DERIVED count via L9 `STAGED_AT` |
> | Asset location history | Point-in-time snapshot only | `AssetLocationHistory` + L10 |
> | Levee–forecast join | Pipeline join required | L11 `EXPOSED_TO` with link property |
> | Message–asset traceability | No link | L12 `REQUESTS` |
> | Cross-storm comparison | String-match filter | `StormEvent` + L13/L14 |
