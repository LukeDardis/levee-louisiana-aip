# LEVEE Action Types
## Palantir Foundry Action Type Definitions

*This document defines the Foundry Action Types used in the LEVEE platform. Action Types
are the mechanism by which coordinators write to the ontology. The LEVEE agent may
propose actions; only a credentialed coordinator can execute them.*

---

## Action 1: `CreateAssetDeploymentOrder`

**Purpose:** Records a coordinator-approved staging decision and permanently links it
to the NHC advisory that justified it. The `rationale` field is immutable after creation.

**Ontology mutations:**
1. Create a new `AssetDeploymentOrder` object
2. Create `DRIVEN_BY` link → active `StormForecast`
3. Create `DEPLOYS` link → selected `ResponseAsset`
4. Create `TARGETS` link → selected `Parish`
5. Update `ResponseAsset.status` → `"InTransit"`

### Form Fields

| Field | Type | Source / Constraint |
|-------|------|---------------------|
| `assetId` | Object selector | `ResponseAsset` where `status = "available"` |
| `targetParishId` | Dropdown | One of the 5 metro parishes |
| `targetStagingAreaId` | Filtered object selector | `StagingArea` in `targetParishId` where `currentOccupancy < capacity` |
| `tMinusHours` | Integer slider | 1–72; defaults to current `StormForecast.hoursToLandfall − 6` |
| `rationale` | Text area | Required; min 50 characters; **immutable after submission** |
| `forecastId` | Hidden / auto | Auto-populated from current active `StormForecast.forecastId` |
| `agency` | Text | Coordinator's agency (GOHSEP, FEMA, LANG, etc.) |

### Validation Rules

| Rule | Condition | Error message |
|------|-----------|---------------|
| Asset available | `ResponseAsset.status ≠ "available"` | "Asset is not available — current status: [status]. Select a different asset." |
| Staging area capacity | `StagingArea.currentOccupancy >= capacity` | "Violet StagingArea is at capacity (4/4). Select an overflow staging area or increase capacity first." |
| Rationale length | `rationale.length < 50` | "Rationale must be at least 50 characters. This field is immutable after submission — write for an auditor." |
| Forecast freshness | `StormForecast.issuedAt` older than 12 hours | Warning (non-blocking): "⚠ Active forecast is [N] hours old. Confirm this order reflects current NHC advisory data." |
| T-minus feasibility | `tMinusHours > StormForecast.hoursToLandfall` | Warning (non-blocking): "T-minus [N] hours exceeds current hours-to-landfall. Confirm staging timeline." |

### Confirmation Dialog

Before writing to the ontology, the action presents a summary:

```
Confirm AssetDeploymentOrder
────────────────────────────────────────────────
Asset:       Swift Water Team Alpha
Destination: Violet StagingArea — St. Bernard Parish
T-minus:     36 hours (by [computed timestamp])
Forecast:    NHC Advisory 18A · issued [timestamp]
Rationale:   [first 120 chars of rationale text]...

⚠ This order will be permanently linked to the current NHC
advisory. The rationale cannot be edited after submission.

[ Cancel ]                       [ Submit Order ]
```

### Post-creation state

After submission:
- `AssetDeploymentOrder.orderStatus` = `"approved"` (coordinator signature = approval in this model)
- `ResponseAsset.status` → `"InTransit"`
- A new `AssetLocationHistory` row is written with `source = "deployment_order"`
- The LEVEE agent can now reference this order when asked "what staging decisions have been made?"

---

## Action 2: `RecordDisasterEvent`

**Purpose:** Logs a water rescue or response event during or after a storm. The
`wasPreStaged` field is the learning loop input that calibrates future `recommendedAssets`
calculations.

**Ontology mutations:**
1. Create a new `DisasterEvent` object
2. Create `OCCURRED_IN` link → `Parish`
3. Create `GENERATED` link → `StormEvent`
4. Create `RESPONDED_BY` links → one or more `ResponseAsset` objects

### Form Fields

| Field | Type | Constraint |
|-------|------|------------|
| `parishId` | Dropdown | One of the 5 metro parishes |
| `stormEventId` | Object selector | Active `StormEvent` |
| `eventType` | Dropdown | WaterRescue / StructuralCollapse / MedicalEmergency / Evacuation |
| `surgeDepthFt` | Decimal | ≥ 0 |
| `responseTimeMin` | Integer | ≥ 0; time from dispatch to on-scene |
| `outcomeStatus` | Dropdown | Rescued / Deceased / NoContact / FalseAlarm |
| `wasPreStaged` | Boolean toggle | Was the responding asset pre-positioned before landfall? |
| `respondingAssets` | Multi-object selector | `ResponseAsset` objects that responded |
| `conditions` | Text area | Optional; field notes |
| `lessonsLearned` | Text area | Optional; AAR input |

### Validation Rules

| Rule | Condition | Error |
|------|-----------|-------|
| Active storm | No `StormEvent` with status = active | Warning: "No active storm event found. Are you recording a historical event?" |
| Surge depth | `surgeDepthFt > 35` | Warning: "Surge depth above 35 ft exceeds any recorded Gulf Coast event. Confirm value." |
| `wasPreStaged` accuracy | Prompted if responding asset `currentParishId ≠ parishId` at `StormEvent.landfallTime` | Warning: "Asset was not recorded in this parish at landfall. Confirm wasPreStaged = true." |

---

## Action 3: `UpdateLeveeSegmentStatus`

**Purpose:** Allows an authorized coordinator to manually update a `LeveeSegment`
status when field reports conflict with the USACE API data. Triggers an audit event.

**Authorization:** GOHSEP Coordinator or higher only. Requires reason code.

**Ontology mutations:**
1. Update `LeveeSegment.status` to new value
2. Log the change in an audit record (Foundry platform-level change tracking)

### Form Fields

| Field | Type | Constraint |
|-------|------|------------|
| `segmentId` | Object selector | Any `LeveeSegment` in the 5-parish metro |
| `newStatus` | Dropdown | Intact / Compromised / Breached / Overtopped |
| `fieldReportSource` | Text | Required; name/unit of field observer |
| `updateReason` | Text area | Required; min 30 characters |

### Notes

This action overrides the pipeline-sourced status for the current operational period.
The `army_corps_levee.py` pipeline will overwrite the manual value on its next scheduled
run unless the override is flagged in the ontology. In practice, field-override status
should be reported to USACE for NLD database update.

---

## Immutability Design

The `AssetDeploymentOrder.rationale` field is the most consequential immutability
decision in the platform. In Foundry, immutability after action completion is enforced
by:

1. **Action Type configuration**: The field is marked `editableOnCreate: true`,
   `editableAfterCreate: false` in the Action Type definition.
2. **Audit trigger**: Any attempt to modify the field via the Ontology API triggers
   a Foundry audit event and is rejected at the platform layer.
3. **GAO argument**: A 2035 investigator can assert with certainty that the rationale
   text was written at order creation time — not reconstructed after the storm.

This is the same design principle used in financial systems for trade confirmations:
the justification written under time pressure is the justification on record.
