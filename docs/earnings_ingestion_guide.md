# Corporate Earnings Intelligence, XBRL Staging & RAG Guide (Part 2)

This guide documents how Quantour Part 2 tracks earnings calendars, separates standalone vs. consolidated scopes, extracts and stages SEBI Reg 33 / NSE XBRL filings safely into the Phase 9.6 `IngestionLedger`, and indexes multi-format corporate disclosures into the Part 2 RAG index.

---

## 1. Earnings Calendar & Confirmation Rules (`quantour.corporate.earnings`)

Unified calendar items in `earnings_calendar` (`EarningsCalendarEventRecord`) track upcoming and completed board meetings, earnings releases, earnings calls, and AGMs:

- **Confirmed Dates (`confirmation_status="confirmed"`)**: Derived strictly from official exchange disclosures (NSE Board Meeting / Event Calendar feeds or exchange filing dates) with preserved provenance URLs. Past confirmed board meetings automatically transition to `effective_status="completed"` in `refresh_calendar_statuses()`.
- **Tentative Dates (`confirmation_status="tentative"`)**: Derived from third-party schedules (e.g., Yahoo Finance earnings calendar timestamps) and flagged explicitly as awaiting official exchange confirmation (`is_upcoming` / `status_note`). Quantour never invents analyst consensus EPS or revenue estimates.
- **Standalone vs. Consolidated Separation (`summarize_earnings_releases`)**: Each quarterly `calendar_period` maintains distinct release records per `reporting_scope` (for example `hdfc_standalone` vs. `banking_consolidated`, or `digital_services_jpl` vs. `jpl_standalone` vs. `rjil_standalone`), preventing accidental scope mixing.

---

## 2. XBRL Parsing & Duration/Context Isolation (`parse_indian_xbrl_facts`)

Implemented in [`quantour/corporate/earnings.py`](../quantour/corporate/earnings.py):

1. **XML / XXE Safety**: Calls `validate_xml_no_dtd(xml_bytes)` prior to parsing (`xml.etree.ElementTree`), rejecting any `<!DOCTYPE` / DTD declarations immediately.
2. **Strict Non-Dimensional Context Filtering**: Excludes contexts containing `<xbrli:segment>` or `<xbrli:scenario>` dimensions so consolidated segment breakdowns never overwrite primary company totals.
3. **Strict 3M Flow vs. 6M/9M/12M YTD & Instant Isolation**:
   - Duration contexts (`<startDate>`..`<endDate>`) are measured in calendar days; only **quarterly windows (`65 <= days <= 110`)** qualify as primary quarterly flow contexts (`max(flow_windows, key=lambda x: (end_date, -days))`), preventing cumulative 6M/9M/FY figures from contaminating single-quarter flow metrics.
   - Instant contexts (`<instant>`) are matched strictly on `target_end` for balance-sheet and capital stocks (`Deposits`, `Advances`, `Assets`, `Equity`, `Liabilities`).
4. **Supported SEBI / Indian GAAP Taxonomies**:
   - **Banking (`in-gaap-banking`)**: Triggered when `InterestEarned` is present; maps `InterestEarned`, `InterestExpended`, `OtherIncome`, `OperatingExpenses`, `OperatingProfitBeforeProvisionAndContingencies`, `ProfitLossForThePeriod`, `Deposits`, `Advances`, `Assets`, `PercentageOfGrossNpa`, `PercentageOfNpa`, plus derived `net_interest_income = InterestEarned - InterestExpended` (`INR_CRORE` via `raw_inr / 1e7`).
   - **General Ind AS / Telecom (`in-indas`)**: Maps `RevenueFromOperations` / `IncomeFromOperations`, `TotalIncome`, `ProfitBeforeTax`, `ProfitLossForPeriod` / `ProfitLossFromContinuingOperations`, `DepreciationDepletionAndAmortisationExpense`, `FinanceCosts`, `BasicEarningsLossPerShare*`, `Assets`, `Equity`, and `Liabilities`.

---

## 3. Staging -> Reconciliation -> Approval -> Promotion (`extract_and_stage_nse_xbrl`)

For banking entities (`hdfc`, `icici`, `axis`), newly downloaded or locally registered NSE XBRL filings execute the existing Phase 9.6 staging pipeline without ever mutating `data/processed/quantour.duckdb` automatically:

1. **Extraction**: `NseXbrlProvider.facts()` validates archive host/extension rules (`https://nsearchives.nseindia.com/...` + `.xml`/`.xbrl`), optional SHA-256 checksum, issuer symbol, scope, and period end.
2. **Staging (`stage_provider_acquisition`)**: Writes raw candidate observations into SQLite `IngestionLedger` (`data/staging/ingestion_ledger.sqlite` or an isolated test path) under `needs_review` with full context dates and raw scaling metadata.
3. **Reconciliation (`reconcile_staged_observations`)**: Compares staged facts against an existing warehouse (`DEFAULT_DB_PATH` or an isolated DuckDB copy) by `(company_id, period_id, metric_id, reporting_scope)`, detecting identical matches vs. new periods vs. restatements per batch (combined with direct mapped-metric value comparison against `quantour.duckdb`). Filings with differing/revised numbers or zero batch reconciliation matches are never labeled `verified_in_warehouse`; they transition to `restatement_or_conflict_needs_review` or `staged_needs_review`.
4. **Automated Pipeline Integration (`process_earnings_releases` / `quantour corporate process-earnings`)**:
   - Invoked automatically during `CorporateService.sync_entity()` and `CorporateDocumentProcessor.process_documents()` (as well as directly via CLI `quantour corporate process-earnings`), advancing `earnings_releases` cleanly beyond `pending`/`discovered` into `verified_in_warehouse`, `restatement_or_conflict_needs_review`, `staged_needs_review`, `extracted_needs_review`, `skipped_non_financial` (`GOVERNANCE` XBRLs), or explicit review/failure states. Digest QoQ comparisons (`build_earnings_digest`) strictly require chronologically adjacent quarters (`_prev_calendar_period`) and leave QoQ deltas `null` when an intermediate quarter is missing.
   - The default queue filters eligible releases before applying the batch limit. It processes pending releases first and retries failed or deferred XBRL downloads in later runs.
5. **Explicit Approval & Controlled Promotion**:
   - `approve_and_promote_to_db` is **`None` by default** (non-destructive dry verification against `quantour.duckdb`).
   - Only when an explicit target DuckDB path is supplied (e.g., an isolated temporary DuckDB copy in tests or an operator-approved maintenance run) do `approve_observations()` and `promote_observations()` write audited rows and revision/promotion logs (`ingestion_observation_context`, `observation_revisions`, `promotion_audit_log`).

---

## 4. Incremental Document Lifecycle & Non-PDF RAG (`quantour/corporate/documents.py`)

`CorporateDocumentProcessor` tracks every discovered attachment in `source_documents` through five deterministic states:

`discovered -> downloaded -> extracted -> chunked -> indexed` (or `skipped` / `failed` with explicit diagnostics)

1. **Deduplication & Supersession**: Computes content SHA-256 on downloaded or manually registered files, recording duplicate hashes across exchanges and marking older text revisions as superseded when revised filings replace earlier versions.
2. **Multi-Format Extraction**:
   - **PDF**: Reuses `quantour.rag.document_processor` (`extract_pdf_pages`, clean normalization) preserving exact 1-based `page_number`.
   - **Non-PDF (`xbrl`, `xml`, `html`, `htm`, `xhtml`, `csv`, `txt`, `md`, `json`, `xlsx`, `xlsm`)**: Extracts structured headings, XBRL tag values, or openpyxl worksheet rows via `extract_non_pdf_text()`. Non-PDF chunks explicitly set `has_page_numbers = False` and carry `section_heading` citations instead of fabricated PDF page numbers.
3. **Isolated Part 2 RAG Index (`data/rag/corporate_index/`)**:
   - Reuses `quantour.rag.chunker` (`chunk_document`, default token windows) and `quantour.rag.index_store.build_and_save_index()` to build a standalone BM25 lexical index (`chunk_mapping.json`, `chunks.jsonl`, `manifest.json`), keeping Quantour's baseline `data/rag/index/` (`5,925` chunks) completely untouched.
   - `search_corporate_and_base_rag()` queries `data/rag/corporate_index/` cleanly alongside the baseline index (filtered by entity/company/period) and sanitizes all passages via `sanitize_retrieved_passages()`.
