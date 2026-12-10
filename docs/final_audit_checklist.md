# Quantour Final Verification & Audit Checklist (Post-Phase 11)

Run this structured checklist during the post-development verification campaign on a clean checkout and local workspace before publishing or tagging a portfolio release. Do **not** skip licensing, secret-scan, or parity checks.

---

## 1. Clean Checkout & Environment Reproducibility

- [ ] Clone repository cleanly into an isolated directory (`git clone <repo> /tmp/quantour_audit`).
- [ ] Verify `pyproject.toml`, `uv.lock`, `.env.example`, `.env.production.example`, `web/.env.example`, `render.yaml`, `Dockerfile`, and `web/vercel.json` match expected configuration.
- [ ] Verify minimal core runtime installs cleanly (`pip install .`) without `torch`, `sentence_transformers`, `faiss-cpu`, or `yfinance`.
- [ ] Verify slim API startup leaves heavy libraries unloaded (`python -c "import sys, quantour.api.main; ..."`).

## 2. Database Integrity & Read-Only Guarantees

- [ ] Capture SHA-256 of `data/processed/quantour.duckdb` before and after running all API, analytics, RAG, eval, MCP, and Playwright tests; verify zero mutation.
- [ ] Confirm `GET /api/v1/ready` and `GET /api/v1/health` verify read-only DuckDB access cleanly (`read_only=true`).
- [ ] Confirm DuckDB cache (`ReadonlyApiCache`) invalidates immediately when DB `(path, size, mtime_ns)` changes.

## 3. Financial Correctness & Comparability Guards

- [ ] Confirm `is_full_market_total = false` is preserved on covered telecom and banking aggregates (`3-bank share ~24–25% of SCB deposits`).
- [ ] Confirm `peer_sum` requests on non-additive ratios/stocks (`arpu`, `ebitda_margin`, `net_interest_margin`, `gross_npa_ratio`) raise HTTP `422 COMPARABILITY_ERROR`.
- [ ] Confirm incompatible scopes (`jpl_digital_consolidated`, `banking_consolidated`, `hdfc_non_annualised_roa`) remain isolated from primary peer groups.
- [ ] Confirm explicit missing observations (e.g., Vi CAPEX quarters) remain `null` and never coerce to `0.0`.
- [ ] Confirm CAGR enforces the `>= 8` quarters gate unless explicit short-horizon override is requested.

## 4. Universal Ingestion, Reconciliation & Crash Recovery

- [ ] Verify versioned registry loads (`registry/company_registry.yaml`, `metric_mappings.yaml`) cleanly and blocks unverified/ambiguous mappings.
- [ ] Verify dry-run mode reports exact staged/reconciled counts without mutating DuckDB.
- [ ] Verify simulated interruption between DuckDB commit and SQLite ledger update recovers idempotently via recovery routine.
- [ ] Verify provenance preserves exact taxonomy, accession, filing date range, source URL, and SHA-256 without synthetic page numbers or fabricated confidence scores.

## 5. Data Quality & Coverage Diagnostics

- [ ] Verify `GET /api/v1/quality/overview` returns valid, quarantined, and missing counts matching warehouse SQL views.
- [ ] Verify Banking diagnostics separate `banking_standalone` vs `banking_consolidated` cleanly without cross-perimeter leakage.

## 6. Document Intelligence (Hybrid & BM25 RAG)

- [ ] Verify `bm25_only` retrieval works with zero FAISS/sentence-transformer imports and missing `faiss.index`.
- [ ] Verify local `hybrid` RRF retrieval preserves page-level citations and abstains cleanly when matching evidence is insufficient.

## 7. AI Analyst & Text-to-SQL Security

- [ ] Verify SQLGlot AST validator blocks DML/DDL, multi-statement queries, non-catalog tables, and unapproved functions.
- [ ] Verify prompt-injection payloads trigger `PROMPT_INJECTION_BLOCKED` cleanly.
- [ ] Verify `QUANTOUR_LLM_PROVIDER=disabled` returns deterministic tool/SQL answers without API keys.

## 8. Evaluation Lab Benchmarks

- [ ] Verify `Phase 7` dev and held-out benchmark suites remain disjoint cleanly.
- [ ] Verify `GET /api/v1/evaluation/latest`, `/cases`, and `/benchmark-meta` match OpenAPI contracts.

## 9. Research Studio & Briefing Verification

- [ ] Verify generated research briefings verify numeric claims deterministically before export and distinguish `Validated (Not Human-Reviewed)` from `Human Reviewed`.
- [ ] Verify `deployment_mode=public` forces `reports_allow_disk_save=false`.

## 10. MCP Server Preservation & Transport Controls

- [ ] Verify default `quantour-mcp` discovers **11 tools**, **7 static resources**, and **3 resource templates** over `stdio` / loopback `streamable-http`, and `quantour-mcp --all` discovers **47 tools**, **10 static resources**, and **3 resource templates**.
- [ ] Verify `run_mcp_cli` rejects non-loopback `--host 0.0.0.0` binding cleanly.
- [ ] Verify client configs in `docs/mcp_server_guide.md` execute against explicit local and synthetic public DBs without leaking host paths.

## 11. Frontend Performance, Build & E2E Smoke

- [ ] Run `cd web && npm run lint && npm run typecheck && npm run test:unit && npm run build`.
- [ ] Verify `/` First Load JS remains minimal cleanly (~`213 kB` with async ECharts split) across all `14` App Router pages.
- [ ] Verify `RecruiterDemoBar` walkthrough renders cleanly across Telecom and Banking views, `/system/capabilities` controls TopBar mode badge and `/operations` / loopback BYOK controls, and `⌘K` unified search opens smoothly.
- [ ] Verify static synthetic fallback renders cleanly on `/` when API is stopped, with unmistakable `SYNTHETIC DEMONSTRATION PREVIEW` warning.
- [ ] Verify Playwright E2E suite passes against live local backend without regression.

## 12. Production Manifests, Docker Compose & Scheduler Operations

- [ ] Verify `ApiSettings` rejects `environment=production` + `cors_origins=["*"]`.
- [ ] Build Docker image cleanly (`docker build -t quantour-api-test .`), verify `GET /api/v1/ready` returns `200`, `GET /api/v1/local/operations/jobs` returns `404`, BYOK headers return `403`, and RSS stays strictly `< 512 MB`.
- [ ] Verify `render.yaml`, `docker-compose.yml`, `examples/services/*`, `.github/workflows/ci.yml`, and `.github/workflows/release-docker.yml` pass syntax & validation checks.

## 13. Public Licensing & Secret Hygiene

- [ ] Run `quantour audit-licensing --format json` and confirm `yahoo_tracked_count == 0`, `nse_tracked_xbrl_count == 0`, `cache_ignored_in_git == true`, and `web/src/data/static_overview_snapshot.json` verified synthetic-only.
- [ ] Run `quantour build-public-bundle ... --fail-if-empty` against restricted DB fixture and verify fail-closed `PermissionError`.
- [ ] Verify `.env` and API tokens never appear in Git working tree, build artifacts, `localStorage`, or client `NEXT_PUBLIC_*` bundles.

## 14. Documentation & Visual Asset Parity

- [ ] Verify clean wheel/source installation (`quantour init --demo`, `quantour-mcp --all --init-demo-if-missing`, and `uvx --from ./dist/quantour-*.whl quantour-mcp`) works cleanly without repo-relative paths.
- [ ] Verify CI executes all `18` clean-checkout deterministic backend modules cleanly alongside container `512 MB / 0.5 vCPU` smoke validation.
- [ ] Verify OpenAPI parity (`quantour/api/openapi.json` == live `create_app().openapi()` across `113` paths and `openapi.local_market.json` == live `create_app(ApiSettings(local_market_enabled=True)).openapi()` across `125` paths, plus regenerated `web/src/lib/api/openapi.{,market.}generated.ts`).
- [ ] Verify `quantour doctor --format json` passes zero failures (`0 failed`) across `16`-symbol watchlist (`JPL.NS` included).
- [ ] Verify `README.md`, `docs/production_architecture.md`, `docs/scheduler_and_operations_guide.md`, `docs/cli_reference.md`, `docs/backup_and_recovery_guide.md`, `docs/mcp_server_guide.md`, and screenshot paths under `docs/screenshots/` resolve cleanly.
