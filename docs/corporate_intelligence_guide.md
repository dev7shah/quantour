# Quantour Corporate Intelligence Guide (Part 2)

Quantour Part 2 (`quantour/corporate/`) builds an end-to-end Corporate Intelligence Engine that continuously discovers, deduplicates, classifies, analyzes, and indexes company disclosures across Quantour's covered telecommunications and banking companies while keeping Quantour's verified fundamental warehouse (`data/processed/quantour.duckdb`) and market cache (`data/provider_cache/market_intelligence.duckdb`) completely isolated.

---

## 1. Covered Entity & Relationship Registry (`entities.yaml`)

Defined in [`quantour/corporate/entities.yaml`](../quantour/corporate/entities.yaml) and loaded by [`quantour/corporate/registry.py`](../quantour/corporate/registry.py):

| `entity_id` | Legal Name | NSE | BSE | ISIN | CIN / SEC CIK | Market Symbol |
|---|---|---|---|---|---|---|
| `airtel` | Bharti Airtel Limited | `BHARTIARTL` | `532454` | `INE397D01024` | CIN `null` / CIK `null` | `BHARTIARTL.NS` |
| `reliance` | Reliance Industries Limited | `RELIANCE` | `500325` | `INE002A01018` | `L17110MH1973PLC019786` | `RELIANCE.NS` |
| `jio` | Jio Platforms Limited | `JPL` | `545004` | `INE0BJO01010` | CIN `null` / CIK `null` | `JPL.NS` |
| `rjil` | Reliance Jio Infocomm Limited | Unlisted | — | — | Operating Unit (`jio`) | `null` |
| `vi` | Vodafone Idea Limited | `IDEA` | `532822` | `INE669E01016` | `L32100GJ1996PLC030976` | `IDEA.NS` |
| `hdfc` | HDFC Bank Limited | `HDFCBANK` | `500180` | `INE040A01034` | `L65920MH1994PLC080618` / `0001144967` | `HDFCBANK.NS` |
| `icici` | ICICI Bank Limited | `ICICIBANK` | `532174` | `INE090A01021` | `L65190GJ1994PLC021012` / `0001103838` | `ICICIBANK.NS` |
| `axis` | Axis Bank Limited | `AXISBANK` | `532215` | `INE238A01034` | `L65110GJ1993PLC020769` | `AXISBANK.NS` |

- **Corporate Hierarchy & Pre-IPO Lineage**: `Reliance Industries Limited` (`parent_of` -> `jio`, `reporting_proxy_for` pre-Oct 2026 Q1 FY26–Q1 FY27 segment disclosures) -> `Jio Platforms Limited` (listed Oct 2026 as `JPL`) -> `Reliance Jio Infocomm Limited` (`operating_unit_of` `jio` under statutory TRAI scopes).
- **Identity Revisions**: Tracks historical split ISINs (`HDFC: INE040A01018 -> INE040A01034`, `ICICI: INE090A01013 -> INE090A01021`, `Axis: INE238A01026 -> INE238A01034`) and `jio`'s `unlisted_parent_segment -> listed_nse_bse` listing transition cleanly. Missing CINs remain explicit `null`.

---

## 2. Architecture & Storage Isolation

```mermaid
flowchart LR
    NSE["NSE Corporate API & Archives"] --> DEDUP["Classifier & Event Dedup<br/>classifier.py / dedup.py"]
    IR["Official IR Crawler + Manifest"] --> DEDUP
    BSE["Authorized BSE Manual CSV/JSON<br/>(HTTP 403 reported honestly)"] --> DEDUP
    EDG["SEC EDGAR Submissions (HDFC/ICICI)"] --> DEDUP
    YF["Yahoo Actions & Calendar"] --> ACT["Action Validator & Reconciler<br/>actions.py"]
    DEDUP --> DUCK["Isolated DuckDB<br/>data/provider_cache/corporate_intelligence.duckdb"]
    ACT --> DUCK
    DUCK --> DOC["Multi-Format Document & XBRL Engine<br/>documents.py / earnings.py"]
    DOC --> RAG["Corporate BM25 Index<br/>data/rag/corporate_index"]
    MKT["Part 1 MarketService<br/>market_intelligence.duckdb"] --> RX["Event-Window Study<br/>event_market.py"]
    DUCK --> RX
    DUCK --> SURFACES["FastAPI · Web /corporate & /markets · CLI · Terminal F9 · MCP --corporate · AI Analyst"]
```

---

## 3. Classification, Deduplication & Reconciliation

1. **Deterministic Classifier (`quantour/corporate/classifier.py`, `classification_rules.yaml`)**:
   - Assigns `primary_category`, `multi_label_categories`, materiality tier, reporting scope (`standalone` / `consolidated`), and Indian financial year/quarter (`Q1_FY27`..`Q2_FY27` mapped to `2026-Q2` / `2026-Q3` via `indian_fy_to_calendar_period`). Unrecognized disclosures remain explicit `unclassified` (`other`).
2. **Cross-Source Deduplication (`quantour/corporate/dedup.py`)**:
   - Links exact same-title/timestamp filings, cross-exchange duplicates (e.g., NSE + BSE announcements within a configurable day window under matching entity/category), identical attachment SHA-256 checksums, and disclosure revisions/corrigenda into canonical `corporate_events` and `corporate_event_sources` bridge records.
   - Multi-event updates are grouped via `event_group_id = "grp_{entity_id}_{reporting_period}"`.

---

## 4. Access Interfaces & Surfaces

- **Web Research Terminal**:
  - Dedicated workspace at [`/corporate`](../web/src/app/corporate/page.tsx) (Event Timeline + Detail Source/Market Reaction Drawer, Corporate Actions & Trailing Yield table/charts, Earnings Calendar & Dual-Scope Releases + Digest KPIs, Disclosure-Triggered Event Study chart, Document Search across `corporate_index` & base RAG, and Diagnostics with explicit BSE HTTP 403 import workflow).
  - Cross-links from [`/companies`](../web/src/app/companies/page.tsx) and live disclosure event markers overlaid on [`/markets`](../web/src/app/markets/page.tsx).
- **Textual Terminal (`F9`)**:
  - `quantour terminal` press **`F9`** for the interactive Corporate Intelligence tab across Events, Actions, Calendar, Event Study, Document Search, and Coverage/Providers.
- **CLI (`quantour corporate ...`)**:
  - `init`, `entities`, `sync`, `backfill`, `events`, `calendar`, `actions`, `earnings-digest`, `event-study`, `process-docs`, `search`, `import-bse`, `register-ir`, `report` (5 presets), and `status`.
- **AI Analyst & Corporate Research Reports**:
  - [`quantour/intelligence/corporate_analyst.py`](../quantour/intelligence/corporate_analyst.py) deterministically answers corporate disclosure, dividend/yield, earnings calendar, event-reaction, listing-timeline (`JPL`), and document coverage questions while keeping buy/sell investment advice abstentions and telecom/banking fundamental KPI routing intact.
  - [`quantour/corporate/reports.py`](../quantour/corporate/reports.py) generates 5 Markdown/JSON presets cleanly separate from Phase 8 Research Studio templates (`corporate_earnings_digest`, `corporate_action_summary`, `disclosure_event_timeline_report`, `company_event_study_summary`, `disclosure_coverage_and_health_report`).
- **Opt-In Read-Only MCP (`--corporate`)**:
  - `quantour-mcp --corporate` (stdio only) registers 13 read-only corporate tools (`24` total).

---

## 5. Related Part 2 Documentation

- [`docs/corporate_action_methodology.md`](corporate_action_methodology.md) — Validation rules, multi-source action precedence, dividend yield, no double-adjustment, and disclosure event-window methodology.
- [`docs/earnings_ingestion_guide.md`](earnings_ingestion_guide.md) — Calendar confirmation policy, standalone vs. consolidated tracking, XBRL duration isolation, `IngestionLedger` staging/promotion, and non-PDF RAG indexing.
- [`docs/source_coverage_report.md`](source_coverage_report.md) — Live Part 2 disclosure coverage tallies and honest BSE HTTP 403 block status.
