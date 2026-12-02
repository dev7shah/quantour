# Quantour Phase 4 — Full-Stack Architecture, API & Frontend Walkthrough, Exercises & Interview Prep

This guide explains **how Quantour Phase 4 turns the read-only DuckDB analytical warehouse from Phases 1–3 into a decoupled full-stack financial intelligence terminal**, why every architectural boundary exists, how requests flow end-to-end from a React click to a DuckDB view and back, and provides hands-on exercises and interview questions tailored to **BI Engineering, Full-Stack Analytics, and Financial Data Engineering** roles (such as Twimbit and S&P Global).

For complete endpoint schemas and verified live JSON payloads, see the companion [API Reference](api_reference.md).

---

## 1. Client-Server Architecture: Why Next.js + FastAPI Replaces Monolith Dashboards

In Phases 1–3, Quantour ran locally through Python CLI commands (`quantour ingest`, `quantour analyze`, `quantour insights` in `quantour/cli.py`) and Jupyter notebooks (`notebooks/01..05.ipynb`). While ideal for reproducible data engineering, single-process Python scripts or monolithic dashboard tools (such as Streamlit) tightly couple **UI rendering**, **analytical math**, and **database access** inside a single runtime:

1. **Full-script re-execution & weak client state:** Monolith Python UI frameworks re-run server scripts on UI interactions, making sub-second interactive chart brushing, multi-tab state, deep-linked URL filters, and responsive slide-over drawers clunky.
2. **Database lock & blast-radius risks:** If UI code lives in the same process as writable ingestion pipelines, an accidental code change can open DuckDB in read-write mode or mutate data during an interactive session.
3. **No reusable contract:** A Python UI script cannot easily serve external notebooks, automated CI checks, Excel/BI connectors, or future AI/MCP tools.

Phase 4 solves all three problems by splitting Quantour into **two decoupled tiers communicating exclusively over HTTP + JSON**:

```mermaid
flowchart LR
    User["Analyst Browser (Port 3000)"] -->|"Next.js UI & URL State"| Web["Next.js 15 App Router + React 19 (web/src/)"]
    Web -->|"HTTP GET / JSON + CORS"| API["FastAPI REST Service /api/v1 (quantour/api/)"]
    API -->|"Depends(get_ro_db) read_only=True"| Engine["Phase 3 Analytics & Intelligence (quantour/analytics, industries, intelligence)"]
    Engine -->|"Validated SELECT/WITH Views"| DB["DuckDB Warehouse (data/processed/quantour.duckdb)"]
```

- **Server (`quantour/api/`):** A stateless, strictly read-only **FastAPI** service exposing 24 routes (`23` under `/api/v1` plus `GET /`) validated by **Pydantic v2** and backed by `open_analytics_db()` (`read_only=True`).
- **Client (`web/`):** A **Next.js 15 (App Router) + TypeScript + Tailwind CSS + Apache ECharts + TanStack Query + TanStack Table** web application that renders interactive financial visualizations and never connects to DuckDB directly.

---

## 2. HTTP and REST APIs (Methods, Parameters, Status Codes, Idempotency & OpenAPI)

REST APIs organize backend capabilities around **resources** (industries, companies, benchmarks, observations, sources) accessed over standard **HTTP** verbs and status codes.

### Why Only `GET`, `HEAD`, and `OPTIONS`?
Quantour's analytical terminal is **read-only by design**. Ingestion happens offline/batch via `quantour ingest`. Consequently, `quantour/api/main.py` exposes only `GET` endpoints and configures CORS to allow only `["GET", "HEAD", "OPTIONS"]`—there are zero `POST`, `PUT`, `PATCH`, or `DELETE` routes.

- **Safe & Idempotent:** Every `GET` request is **safe** (modifies no server state) and **idempotent** (calling `GET /api/v1/analytics/benchmarks?metric_id=arpu&period_id=2026-Q3` ten times returns the exact same mathematical output for a given `dataset_version`). This lets TanStack Query safely cache and deduplicate requests across components.

### Path Parameters vs. Query Parameters
Quantour follows clear REST conventions:
- **Path Parameters** identify a *specific canonical resource* in the URL hierarchy:
  - `/api/v1/industries/{industry_id}/companies` (`industry_id = "telecom"`)
  - `/api/v1/evidence/observations/{observation_id}`
  - `/api/v1/evidence/sources/{source_id}`
- **Query Parameters** *filter, slice, or parameterize* an analytical query after `?`:
  - `/api/v1/analytics/benchmarks?metric_id=ebitda_margin&period_id=2026-Q3&scope_group=india_operator_reported&weight_metric_id=revenue`
  - **Multi-value array handling:** `company_ids` on `/api/v1/analytics/timeseries`, `/benchmarks`, and `/benchmarks/matrix` accepts either repeated keys (`?company_ids=airtel&company_ids=jio`, which `buildQueryString()` in `web/src/lib/api/client.ts` produces) or comma-separated values (`?company_ids=airtel,jio`), normalized uniformly by `parse_multi_value_param()` in `quantour/api/utils.py`.

### HTTP Status Codes in Quantour

| Status Code | Meaning | Quantour Trigger Example |
| :--- | :--- | :--- |
| **`200 OK`** | Request succeeded and returned valid JSON | Valid benchmark, timeseries, evidence, or quality payload. |
| **`400 Bad Request`** | Semantically invalid request parameters | `start_period_id=2026-Q3&end_period_id=2025-Q2` on `/api/v1/analytics/growth` (`INVALID_PERIOD_RANGE`). |
| **`403 Forbidden`** | Write operation blocked | Attempting non-`SELECT`/`WITH` SQL or write method on a `read_only=True` DuckDB handle (`READONLY_PERMISSION_DENIED`). |
| **`404 Not Found`** | Resource or catalog ID does not exist | `industry_id=banking` (`UNSUPPORTED_INDUSTRY`) or `metric_id=net_debt` (`UNKNOWN_METRIC`). |
| **`422 Unprocessable Content`** | Syntactic validation failure **or** financial domain guard violation | `ma_window=0` (`REQUEST_VALIDATION_ERROR`) **or** requesting `include_sum=true` on non-additive `arpu` (`COMPARABILITY_ERROR`). |
| **`503 Service Unavailable`** | Database store unreachable | DuckDB file missing at `QUANTOUR_DB_PATH` (`DATABASE_UNAVAILABLE`). |

### OpenAPI Specification
FastAPI automatically builds an **OpenAPI 3.1** JSON document describing every path, parameter type, bound, and Pydantic response schema. Quantour exposes it live at `/openapi.json` (plus interactive **Swagger UI** at `/docs` and **ReDoc** at `/redoc`) and commits an exact snapshot at `quantour/api/openapi.json` (`24` paths, `64` schemas) for zero-drift TypeScript generation.

---

## 3. JSON Request-Response Lifecycle (End-to-End Trace)

What actually happens when an analyst on `/benchmarking` (`web/src/app/benchmarking/page.tsx`) clicks **`Peer Sum: On`** while inspecting **`arpu`** (`strict: true`) versus **`revenue`**? Let's trace every hop:

```mermaid
sequenceDiagram
    participant UI as "React Component (benchmarking/page.tsx)"
    participant TQ as "TanStack Query (queries.ts)"
    participant Fetch as "apiFetch (client.ts)"
    participant FastAPI as "FastAPI Router (analytics.py)"
    participant Guard as "Phase 3 Engine & Guards (engine.py / guards.py)"
    participant DB as "Read-Only DuckDB (quantour.duckdb)"

    UI->>TQ: "useBenchmarks({ metric_id: 'arpu', include_sum: true, strict: true })"
    TQ->>Fetch: "fetchBenchmarks(params, signal)"
    Fetch->>FastAPI: "GET /api/v1/analytics/benchmarks?metric_id=arpu&period_id=2026-Q3&include_sum=true&strict=true"
    FastAPI->>DB: "Depends(get_ro_db) -> open_analytics_db(read_only=True)"
    FastAPI->>FastAPI: "validate_catalog_ids(db, metric_id='arpu', period_ids=['2026-Q3'])"
    FastAPI->>Guard: "compute_peer_aggregates(..., include_sum=True, raise_on_incompatible=True)"
    Guard-->>FastAPI: "Raises ComparabilityError('NON_ADDITIVE_AGGREGATION')"
    FastAPI-->>Fetch: "HTTP 422 JSON ErrorEnvelope (code='COMPARABILITY_ERROR')"
    Fetch->>Fetch: "parseErrorResponse() throws QuantourApiError(statusCode=422)"
    TQ->>TQ: "shouldRetryQuantourQuery() returns false (skip retries on 422)"
    TQ-->>UI: "benchmarksQuery.error = QuantourApiError"
    UI->>UI: "Renders StateBanner(variant='blocked') + DiagnosticsPanel"
```

1. **UI Action (`web/src/app/benchmarking/page.tsx`):** Clicking `Peer Sum: On` flips `includeSum` state to `true`.
2. **Query Key Change (`web/src/lib/api/queries.ts`):** `useBenchmarks` passes `{ ..., include_sum: true }` into `quantourQueryKeys.benchmarks(params)`. Because the key changed, TanStack Query initiates a fetch (passing an `AbortSignal` so stale requests cancel cleanly if the user clicks again rapidly).
3. **HTTP Request (`web/src/lib/api/client.ts`):** `buildQueryString()` serializes non-empty parameters into `?industry_id=telecom&metric_id=arpu&period_id=2026-Q3&scope_group=india_operator_reported&tie_method=min&higher_is_better=true&include_sum=true&strict=true`, and `apiFetch()` issues `fetch(url, { method: "GET", headers: { Accept: "application/json" } })`.
4. **Routing & Dependency Injection (`quantour/api/routers/analytics.py`):** FastAPI matches `/api/v1/analytics/benchmarks` to `get_competitive_benchmarks()`, validates query param types (`tie_method`, `bool`, `str`), and injects `db` via `Depends(get_ro_db)`.
5. **Catalog Check & Phase 3 Execution:** `validate_catalog_ids()` confirms `arpu` and `2026-Q3` exist in DuckDB. Then `_compute_benchmark_bundle()` invokes `compute_peer_aggregates(..., include_sum=True, raise_on_incompatible=True)`.
6. **Domain Guard or Success Serialization:**
   - For `arpu` (`include_sum=True`, `strict=True`): `quantour/analytics/guards.py` raises `ComparabilityError`, caught globally by `_handle_comparability_error` in `quantour/api/errors.py`, returning **HTTP 422** with a structured `ErrorEnvelope`.
   - For `revenue` (`include_sum=True`): `compute_peer_ranking` and `compute_peer_aggregates` read `v_analytics_observations`, `converters.py` maps dataclasses to `CompetitiveBenchmarkResponse`, `sanitize_json_value` guarantees zero `NaN`/`inf` floats, and FastAPI returns **HTTP 200**.
7. **Error Handling & Formatting in Browser:** On 422, `parseErrorResponse()` constructs `QuantourApiError` (`isNonRetryableClientError = true`), `shouldRetryQuantourQuery()` disables pointless retries, and `benchmarking/page.tsx` renders `<StateBanner variant="blocked">` with a one-click **"Disable Non-Additive Peer Sum"** button. On 200, `web/src/lib/format.ts` formats `₹78,134 Cr` and `+14.10%` cleanly.

---

## 4. FastAPI Routing, Dependency Injection & Pydantic v2 Validation

### Application Factory & Modular Routers (`quantour/api/main.py`)
Rather than hardcoding one giant global file, `create_app(settings: ApiSettings | None = None)` wires:
- **6 domain routers** (`system.router`, `catalog.router`, `analytics.router`, `intelligence.router`, `evidence.router`, `quality.router`) under `active_settings.api_prefix` (`/api/v1`).
- **Exception handlers** (`register_exception_handlers(application)`) so *every* failure emits `ErrorEnvelope`.
- **Settings dependency override** (`application.dependency_overrides[get_settings] = lambda: active_settings`), allowing automated tests to spin up isolated `create_app(ApiSettings(db_path=temp_db))` instances cleanly.

### Generator Dependency Injection (`Depends(get_ro_db)`)
In `quantour/api/dependencies.py`, `get_ro_db` is a Python generator dependency:

```python
def get_ro_db(
    settings: ApiSettings = Depends(get_settings),
) -> Iterator[QuantourDatabase]:
    """Open a strictly read-only DuckDB handle and guarantee deterministic teardown."""
    db = open_analytics_db(settings.db_path)
    try:
        yield db
    finally:
        db.close()
```

Why does FastAPI's `yield` + `try/finally` pattern matter for DuckDB?
- DuckDB locks database files carefully across processes. Opening inside `get_ro_db` with `read_only=True` and closing inside `finally` guarantees **every request cleanly releases its DuckDB handle**—even if a route raises `ResourceNotFoundError` or `ComparabilityError` halfway through!

### Pydantic v2 Validation vs. Domain Validation
Quantour distinguishes two layers of input validation:
1. **Syntactic / Boundary Validation (Pydantic + FastAPI `Query`):**
   - Example: `ma_window: int = Query(default=4, ge=1, le=20)` or `min_covered_share: float = Query(default=80.0, ge=0.0, le=100.0)`.
   - Failure triggers `RequestValidationError`, converted by `quantour/api/errors.py` into `422 REQUEST_VALIDATION_ERROR` inside `ErrorEnvelope` (so the frontend never has to parse two incompatible error JSON shapes).
2. **Catalog & Financial Domain Validation:**
   - `validate_supported_industry()` -> `404 UNSUPPORTED_INDUSTRY`
   - `validate_catalog_ids()` -> `404 UNKNOWN_METRIC` / `UNKNOWN_PERIOD` / `UNKNOWN_COMPANY` / `UNKNOWN_SCOPE_GROUP` / `UNKNOWN_REPORTING_SCOPE`
   - `InvalidParameterError` -> `400 INVALID_PERIOD_RANGE`
   - `ComparabilityError` -> `422 COMPARABILITY_ERROR`

And on outputs, `ApiBaseModel` (`ConfigDict(extra="ignore", populate_by_name=True)`) validates every response shape before sending JSON over the wire, while `ApiSettings` (`pydantic_settings.BaseSettings`) reads `QUANTOUR_*` environment variables with custom `@field_validator` methods (`NoDecode` on `cors_origins` so both CSV strings and JSON arrays parse smoothly).

---

## 5. CORS (Cross-Origin Resource Sharing)

### What CORS Is and Why Browsers Enforce It
A web "origin" is the tuple `(scheme, host, port)`. In local Quantour development:
- **Frontend origin:** `http://localhost:3000` (or `http://127.0.0.1:3000`)
- **Backend origin:** `http://127.0.0.1:8000`

Because port `3000` differs from port `8000`, browsers treat requests from Next.js to FastAPI as **cross-origin** under the **Same-Origin Policy (SOP)**. SOP blocks arbitrary websites from silently reading responses from another origin in your browser (note that `curl`, Postman, and Python `TestClient` are *not* browsers, so they never enforce CORS—CORS is a browser protection mechanism, not a replacement for server security).

### Preflight `OPTIONS` & Quantour's Configuration
When the browser sends a cross-origin request (or checks non-simple headers), it can send a preflight `OPTIONS` request asking the backend for permission. In `quantour/api/main.py`:

```python
application.add_middleware(
    CORSMiddleware,
    allow_origins=active_settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "HEAD", "OPTIONS"],
    allow_headers=["*"],
)
```

- **Safe configuration:** Instead of setting `allow_origins=["*"]` alongside `allow_credentials=True` (which browsers forbid and security scanners flag), `QUANTOUR_CORS_ORIGINS` explicitly allowlists `http://127.0.0.1:3000` and `http://localhost:3000`, and `allow_methods` restricts cross-origin verbs strictly to `GET`, `HEAD`, and `OPTIONS`.
- **Common local pitfall:** If you open Next.js via `http://192.168.1.10:3000` on your LAN, the browser will block API calls until you add that origin to `QUANTOUR_CORS_ORIGINS` and restart Uvicorn.

---

## 6. TypeScript Interfaces & OpenAPI-Driven Codegen

Without shared types, full-stack teams suffer **schema drift**: a backend developer renames `accounting_margin_wedge_pp` to `margin_wedge_pp` in Python, tests pass in pytest, and the React chart silently displays `"—"` or crashes in production.

Quantour eliminates schema drift using an **OpenAPI-driven TypeScript codegen pipeline**:

```text
quantour/api/schemas.py (Pydantic v2)
        │  app.openapi()
        ▼
quantour/api/openapi.json (OpenAPI 3.1 spec: 24 paths, 64 schemas)
        │  npm run gen:types  (openapi-typescript)
        ▼
web/src/lib/api/openapi.generated.ts (3,665 lines auto-generated; ignored by ESLint)
        │  re-exported & extracted in
        ▼
web/src/lib/api/types.ts (Schemas["..."], ApiQueryParams<P>, ApiResponse200<P>)
```

In `web/package.json`:
```json
"gen:types": "openapi-typescript ../quantour/api/openapi.json -o src/lib/api/openapi.generated.ts"
```

Look at how `web/src/lib/api/types.ts` leverages TypeScript **indexed access and conditional type inference** so query parameter types stay 100% locked to FastAPI's OpenAPI routes:

```ts
export type Schemas = components["schemas"];

export type ApiQueryParams<P extends keyof paths> = paths[P]["get"] extends {
  parameters: { query?: infer Q };
}
  ? NonNullable<Q>
  : never;

export type BenchmarksParams = ApiQueryParams<"/api/v1/analytics/benchmarks">;
```

- If a developer removes a field or changes `tie_method` literals in `quantour/api/schemas.py`, regenerating `openapi.json` and running `npm run gen:types` followed by `npm run typecheck` (`tsc --noEmit`) immediately catches every broken call site across all 6 pages at compile time.
- Because FastAPI custom exception handlers return `ErrorEnvelope` outside the default 200 OpenAPI path signatures, `web/src/lib/api/types.ts` also defines `ApiErrorEnvelope` and `ApiErrorDetail` matching `quantour/api/schemas.py` (`ErrorEnvelope` / `ErrorDetailModel`).

---

## 7. React Components, Next.js App Router & Hooks

### App Router Layout & Server/Client Split
Quantour uses the **Next.js 15 App Router** (`web/src/app/`):
- `web/src/app/layout.tsx` is a **Server Component** that loads self-hosted/Google fonts (`Inter` and `JetBrains_Mono`), exports SEO `metadata`, and renders `<Providers><AppShell>{children}</AppShell></Providers>`.
- Interactive workspace pages (`page.tsx`, `benchmarking/page.tsx`, `companies/page.tsx`, `intelligence/page.tsx`, `evidence/page.tsx`, `integrity/page.tsx`) and shared interactive widgets carry the `"use client";` directive because they read React state, TanStack Query hooks, browser `ResizeObserver` (ECharts), and URL search parameters.

### Why `<Suspense>` Wraps `useSearchParams()`
In Next.js 15 App Router, calling `useSearchParams()` during static prerendering or SSR bailout throws a build error unless the calling client tree sits inside a `<Suspense>` boundary:
- `web/src/app/layout.tsx` wraps `<Providers>` in `<Suspense fallback={<ShellFallback />}>` because `FilterProvider` (`web/src/lib/filters.tsx`) calls `useSearchParams()`.
- Both `web/src/app/intelligence/page.tsx` and `web/src/app/evidence/page.tsx` also provide explicit page-level `<Suspense fallback={<LoadingBlock ... />}>` wrappers around their `*Content` components (`IntelligencePageContent`, `EvidenceExplorerContent`) so `next build` succeeds cleanly.

### Core & Custom React Hooks Used Across `web/src/`
1. **`useState`:** Manages local UI state—such as `trendMetric` & `trendIndexed` on `/`, `cagrOverride` on `/companies`, `onlyGaps` on `/integrity`, `mobileNavOpen` in `AppShell.tsx`, and `QueryClient` instantiation (`useState(() => new QueryClient(...))`) in `Providers.tsx` so each client session keeps a stable cache.
2. **`useMemo`:** Prevents expensive re-computations on every render—such as building ECharts `option` objects (`TimeSeriesChart.tsx`, `MarketShareChart.tsx`, `CoverageHeatmapChart.tsx`), deduplicating `uniqueDiagnostics` (`DiagnosticsPanel.tsx`), and defining stable TanStack Table `ColumnDef` arrays (`benchmarking/page.tsx`, `evidence/page.tsx`).
3. **`useCallback`:** Stabilizes URL updater callbacks (`setFilters`, `buildHref` in `filters.tsx`, `updateUrlParams` in `evidence/page.tsx`) so downstream `useEffect` dependencies do not fire infinite loops.
4. **`useEffect`:** Synchronizes with external systems outside React:
   - Managing the Apache ECharts canvas lifecycle, `ResizeObserver`, and `chart.dispose()` cleanup in `web/src/components/charts/EChart.tsx`.
   - Implementing a `250ms` debounced full-text search sync (`searchDraft` -> `?search=...`) in `web/src/app/evidence/page.tsx`.
5. **Custom Context Hooks:**
   - **`useGlobalFilters()` (`web/src/lib/filters.tsx`):** Reads/writes `?industry=`, `?period=`, and `?scope=` in the URL via `router.replace(..., { scroll: false })` and exposes `buildHref(targetPathname, extraParams)` so navigating from `/` to `/benchmarking` preserves the analyst's selected quarter and scope perimeter.
   - **`useEvidenceDrawer()` (`web/src/components/evidence/context.tsx`):** Lets any `KpiCard`, table row, insight card, or chart point call `openEvidence({ kind: "observation" | "slice" | "sources", ... })` to slide open the global `EvidenceDrawer` (`web/src/components/evidence/EvidenceDrawer.tsx`).

---

## 8. Server State vs. UI State & TanStack Query

Modern data apps separate state into **three distinct categories** rather than dumping everything into one giant Redux store:

| State Type | Examples in Quantour | Where It Lives |
| :--- | :--- | :--- |
| **Server State** | DuckDB query outputs (`useMarketOverview`, `useBenchmarks`, `useQualityOverview`), catalog lists | **TanStack Query v5** (`web/src/lib/api/queries.ts`) |
| **URL / Navigation State** | Global `?industry=`, `?period=`, `?scope=`, deep-linked `?observation_id=`, active tab `?tab=sources` | **Next.js App Router URL** (`web/src/lib/filters.tsx`, page `searchParams`) |
| **Ephemeral UI State** | `trendIndexed` toggle, `DataTable` column sorting, popover open/close, drawer drilldown | **React `useState`** local to components |

### Key TanStack Query Patterns in `web/src/lib/api/queries.ts`
1. **Hierarchical Query Keys (`quantourQueryKeys`):** Every query key follows `["quantour", "/api/v1/<route>", params] as const`. When any query parameter changes (e.g., switching `periodId` from `2026-Q3` to `2026-Q2`), TanStack Query automatically treats it as a distinct cache entry and fetches without manual `useEffect` bookkeeping.
2. **Tiered `staleTime` & `refetchOnWindowFocus: false`:**
   - `STALE_HEALTH_MS = 30 * 1000` (30 seconds for readiness checks in `TopBar`).
   - `STALE_ANALYTICS_MS = 2 * 60 * 1000` (2 minutes for analytics, evidence, and quality responses).
   - `STALE_CATALOG_MS = 5 * 60 * 1000` (5 minutes for industries, companies, periods, metrics, scopes, sources).
   - `refetchOnWindowFocus: false` in `Providers.tsx` avoids wasteful redundant DuckDB queries when an analyst alt-tabs to read a PDF filing and returns.
3. **`enabled` Guards & `AbortSignal` Cancellation:** Hooks like `useCompanies` (`enabled: Boolean(industryId)`), `useBenchmarks` (`enabled: Boolean(params.metric_id && params.period_id)`), and `useObservationDetail` avoid firing malformed requests before required params exist, and pass React Query's `{ signal }` straight into `fetch()`.
4. **Domain-Aware Retry Suppression (`shouldRetryQuantourQuery`):**
   - Retrying a `503` or transient network glitch twice makes sense; retrying a **`422 COMPARABILITY_ERROR`** or **`404 UNKNOWN_METRIC`** wastes server cycles and delays showing the error banner to the analyst. `shouldRetryQuantourQuery` checks `error instanceof QuantourApiError && error.isNonRetryableClientError` (`400`, `403`, `404`, `422`) and immediately returns `false`.

---

## 9. Financial Chart Selection & Apache ECharts (`web/src/components/charts/`)

All charts wrap **Apache ECharts v6** inside `web/src/components/charts/EChart.tsx` (using `{ renderer: "canvas" }`, `ResizeObserver` debounced with `requestAnimationFrame`, `setOption(..., { notMerge: true })`, and `chart.dispose()` on unmount). Financial data has strict integrity traps that Quantour's chart components explicitly avoid:

| Chart Component | Visualization Type | Financial Pitfall Prevented |
| :--- | :--- | :--- |
| **`TimeSeriesChart.tsx`** | Multi-line or bar trajectories + 4Q trailing MA dashed overlay + `markPoint` anomaly pins | Sets **`connectNulls: false`** on every line series (and MA overlay). When Vi omits `2026-Q2` CAPEX, the line breaks cleanly instead of drawing a misleading straight bridge! Tooltips also switch strictly between **`%`** (`formatPctChange`) for level KPIs and **`pp`** (`formatPpChange`) for percentage/margin KPIs. |
| **`MarketShareChart.tsx`** | 100% stacked operator bars + custom interval bounded HHI chart | Plots Jio + Airtel + Vi shares alongside an explicit gray **`Uncovered Rest of Market (~7.2%)`** stack so shares are never silently re-normalized to 100%. Uses `markArea` dashed amber bands (`[Q]`) for quarantined quarters (`2025-Q4`, `2026-Q3`). Uses an ECharts `custom` `renderItem` series to draw shaded intervals between `HHI Lower Bound` and `HHI Upper Bound`, plus a red dashed `2,500 Highly Concentrated` `markLine`—suppressing HHI points (`null`, `connectNulls: false`) in blocked quarters. |
| **`WaterfallDecompositionChart.tsx`** | Stacked transparent `"Base"` bar + colored `"Bridge"` bars + reconciliation bars | Visualizes `Start Model Rev -> Subscriber Effect -> ARPU Effect -> Interaction Effect -> End Model Rev` while rendering explicit comparison bars for `Model Revenue Change` vs. `Reported Operating Revenue Change` and the `Unexplained Residual` (e.g., Airtel `₹87.9 Cr` vs. JPL `₹1,040.8 Cr`). |
| **`IndAsWedgeChart.tsx`** | Grouped margin bar chart (toggleable to `Wedge (pp)`) + stacked `INR Cr` EBITDA bar chart | Keeps Post-Ind AS 116 and Pre-Ind AS 116 Cash EBITDA visually side-by-side (`Post-Ind AS 116` vs `Pre-Ind AS 116 Cash`) and shows the additive rupee stack (`Pre-Ind AS 116 Cash EBITDA + Implied Lease Adjustment = Post-Ind AS 116 EBITDA`), rendering a clean `StateBanner` for peers without Cash EBITDA disclosures. |
| **`CoverageHeatmapChart.tsx`** & **`BenchmarkHeatmapChart`** | Discrete cell-status heatmaps | Color-codes `valid` (emerald), `quarantined` (amber `Q`), `missing_not_applicable` (slate `N/A`), `missing_unknown_not_disclosed` (rose `N/D`), and `unrecorded_gap`. Clicking any cell opens `EvidenceDrawer` for that exact `(company, period, metric, scope)`. |

---

## 10. Data Storytelling Across All 6 Quantour Pages

Each route in `web/src/app/` answers a specific analyst/executive business question and connects into a unified research workflow:

1. **`/` — Market Overview (`web/src/app/page.tsx`)**
   - *Question:* "What is the headline health of the Indian telecom sector in the selected quarter, without misrepresenting covered top-3 totals as the whole market?"
   - *Storytelling:* Discloses `is_full_market_total = false` upfront; shows 4 KPI cards (Covered Revenue `₹78,134 Cr`, Covered EBITDA `₹44,360 Cr` with **revenue-weighted** `56.78%` margin, Comparable Subscriber-Weighted ARPU `₹246.2` with **Jio JPL `₹218.8` isolated in a distinct blue callout**, and gated TRAI HHI citing `2026-Q2` clean bounds `3,242.2–3,293.6` when `2026-Q3` is provisional); pairs null-preserving historical trends (Raw vs Base-100) with a peer snapshot table, `MarketShareChart`, top 5 deterministic insights, and dataset audit coverage counts.
2. **`/benchmarking` — Competitive Benchmarking (`web/src/app/benchmarking/page.tsx`)**
   - *Question:* "Within a strict comparability perimeter, who ranks #1/#2/#3, and how does changing tie rules, direction, or non-additive sums behave?"
   - *Storytelling:* Lets analysts select any canonical metric, `scope_group`, `tie_method` (`min`/`dense`/`average`), direction (`Higher/Lower is Better`), and `Peer Sum: On/Off` (triggering a live `422 COMPARABILITY_ERROR` banner if turned on for `arpu` or `ebitda_margin`). Combines a QoQ/YoY-enriched rankings `DataTable`, `Peer Aggregates` card, `BenchmarkHeatmapChart` (Value vs Rank mode), historical trajectory, and a head-to-head `A vs B` comparator separating absolute, `%`, `pp`, and `bps` deltas.
3. **`/companies` — Company Deep-Dive (`web/src/app/companies/page.tsx`)**
   - *Question:* "What is driving a single company's financial and operational performance inside a chosen legal reporting scope?"
   - *Storytelling:* Locks the reporting-scope dropdown strictly to `observed_reporting_scopes` for the selected company (`airtel`, `jio`, `vi`); renders a 6-KPI performance strip (`revenue`, `ebitda`, `ebitda_margin`, `arpu`, `subscribers`, `capex`); overlays `4Q Trailing MA` and statistical anomaly pins; displays the **CAGR Sufficiency Gate** (locked at `8` quarters / `2.0` years by default with an explicit `1Y Short-Horizon Override` toggle); charts null-preserving `CAPEX Intensity (%)` (explicitly calling out Vi's missing `2026-Q2` gap); renders `WaterfallDecompositionChart` and `IndAsWedgeChart`; and lists company-specific insights and primary filings.
4. **`/intelligence` — Intelligence Feed (`web/src/app/intelligence/page.tsx`)**
   - *Question:* "Which structural shifts and peer divergences were triggered across the dataset by deterministic, auditable rules—with zero LLM hallucination?"
   - *Storytelling:* Filterable by company, metric, 7 rule categories, period/range, and scope group (synced via URL params). Every card surfaces exact `formula`, `supporting_metrics` chips (plus an inline Ind AS 116 multi-quarter table when present), expandable `calculation_methodology` + `limitations`, clickable source citation pills, and explicit `non_causal_note`.
5. **`/evidence` — Evidence Explorer (`web/src/app/evidence/page.tsx`)**
   - *Question:* "Can an auditor trace any reported number back to its raw PDF value, transformation factor, verbatim snippet, page number, and SHA-256 checksum?"
   - *Storytelling:* Provides two URL-synced tabs: **Observations Audit** (250ms debounced full-text search across snippets/titles/reasons + 7 facet filters + `DataTable` opening `ObservationAuditCard`) and **Source Document Manifest** (`28` official filings: `27` SHA-256 cached, `1` genuinely `not_published`, with `SelectedSourceDetailPanel` linking directly to cached observations).
6. **`/integrity` — Data Integrity Centre (`web/src/app/integrity/page.tsx`)**
   - *Question:* "Where are the gaps, quarantined structural breaks, validation warnings, and non-comparable scopes—and how do row counts reconcile with matrix cells?"
   - *Storytelling:* Reconciles **212 observation rows** (`186` valid, `10` quarantined, `16` missing) against **228 matrix cells** (`186` valid, `8` quarantined-only, `10` unknown/not disclosed, `6` structurally N/A, `18` unrecorded gaps) explaining why 2 superseded Vi `2025-Q4` restatements resolve to `valid` at cell level; renders interactive `CoverageHeatmapChart` (`Show Gaps Only` toggle), `Semantic Value State Breakdown`, `Provenance Completeness Summary` progress bars, and 5 tabbed audit registers (`Quarantined Records`, `Explicit Missing & N/A`, `Validation Issues`, `Scope Compatibility Matrix`, `Unresolved Limitations`).

---

## 11. API & Frontend Testing (`TestClient`, `tsc`, `eslint`, `next build`, Playwright E2E)

### Backend Testing with FastAPI `TestClient`
- `pyproject.toml` includes `pytest>=8.0.0` and `httpx>=0.27.0` under `[project.optional-dependencies] dev`.
- FastAPI's `from fastapi.testclient import TestClient` executes ASGI requests in-memory against `create_app(ApiSettings(db_path=...))` without binding a TCP port—making it fast and deterministic for CI.
- The executable contract suite in [test_api_contracts.py](../tests/test_api_contracts.py) checks response schemas, engine parity, historical snapshots, guarded comparisons, error envelopes, CORS, OpenAPI drift, and read-only warehouse access. Run it from the project root with `.venv/bin/python -m pytest tests/test_api_contracts.py`.

### Frontend Static Checks & Build Verification
Configured in `web/package.json` and `web/tsconfig.json`:
1. **Strict TypeScript Check (`npm run typecheck` -> `tsc --noEmit`):** Enforces `strict: true`, `noUncheckedIndexedAccess: true`, and `noImplicitOverride: true` against OpenAPI-generated types. (Note: `noUncheckedIndexedAccess` forces array/record lookups to handle `undefined`, preventing subtle UI runtime crashes on sparse quarters.)
2. **ESLint (`npm run lint` -> `next lint`):** Uses ESLint 9 flat config (`web/eslint.config.mjs`) extending `next/core-web-vitals` and `next/typescript`, ignoring `.next/**` and auto-generated `src/lib/api/openapi.generated.ts`.
3. **Production Build (`npm run build` -> `next build`):** Verifies Next.js App Router compilation, `<Suspense>` boundaries around `useSearchParams()`, and static/client bundle optimization.
4. **OpenAPI Type Regeneration (`npm run gen:types`):** Re-generates `src/lib/api/openapi.generated.ts` from `../quantour/api/openapi.json`.

### End-to-End Browser Testing (Playwright Pattern)
Run `npm run build` and `npm run test:e2e` in `web/` to execute the [Playwright workflows](../web/tests/e2e/quantour.spec.ts). Install Chromium with `npx playwright install chromium` on a new machine. The suite starts the production frontend and the local API, exercises all six pages, and saves desktop and mobile evidence in [screenshots/phase4](screenshots/phase4).

- All 6 routes (`/`, `/benchmarking`, `/companies`, `/intelligence`, `/evidence`, `/integrity`) render with zero console errors and zero `5xx` network responses.
- Global filter persistence: changing TopBar Period to `2026-Q2` updates URL `?period=2026-Q2` and persists when clicking across Sidebar links.
- Guard banner interaction: enabling `Peer Sum: On` for `arpu` on `/benchmarking` triggers the HTTP `422 COMPARABILITY_ERROR` `StateBanner`.
- Provenance drawer workflow: clicking `Evidence` on a `KpiCard` opens `EvidenceDrawer` and displays SHA-256 checksums and verbatim snippets.

---

### Phase 4 acceptance results · 2 December 2026

The local production build served all six pages against the read-only telecom warehouse.

| Check | Verified result |
| --- | --- |
| Backend | 105 Python tests passed. The live OpenAPI document matched the 24-path snapshot, and regenerating the TypeScript client types reproduced the checked-in file. |
| Frontend | Six unit tests, TypeScript checking, linting, and the production build passed. |
| Browser workflows | Eight Chromium tests passed across the six pages, including a 390 × 844 mobile viewport, evidence inspection, an invalid peer sum and recovery, and the missing-quarter tooltip. |
| Financial parity | Covered revenue and EBITDA totals and contributing company counts matched direct DuckDB queries for all six quarters and five observed scope groups. |
| Data integrity | SHA-256 checks before and after verification matched for the warehouse and all 27 cached PDFs. The PDFs also matched their source manifest. |

**Reading a historical snapshot.** Selecting Airtel consolidated for `2025-Q4` gives one covered operator. That quarter's wireless HHI is blocked, so the card identifies `2025-Q3` as the latest usable quarter. An overview finding appears when its comparison ends in the selected quarter and its scope matches. An empty list means the current rule set produced no matching finding. The historical charts show the full six-quarter calendar. On Vi's CAPEX chart the tooltip for `2026-Q2` reads “Missing / N/A.”

**Browser captures.** [Market overview](screenshots/phase4/01_market_overview.png) · [Benchmarking](screenshots/phase4/02_benchmarking.png) · [Company intelligence](screenshots/phase4/03_company_intelligence.png) · [Research intelligence](screenshots/phase4/04_research_intelligence.png) · [Evidence explorer](screenshots/phase4/05_evidence_explorer.png) · [Data integrity](screenshots/phase4/06_data_integrity.png) · [Mobile evidence drawer](screenshots/phase4/07_evidence_drawer_mobile.png)

Coverage is limited to the current Indian telecom snapshot. The `2026-Q3` TRAI performance report is marked pending in its manifest. Browser acceptance covers Chromium on desktop and a simulated mobile viewport. The local run produced deprecation notices from Starlette's TestClient and Next.js's lint command.

---

## 12. Separation of Business Logic from Presentation

A core engineering principle in Quantour is **never duplicating financial formulas across Python and TypeScript**:

- **Domain Math & Governance (`quantour/core/`, `quantour/analytics/`, `quantour/industries/`, `quantour/intelligence/`):** Owns SQL window scaffolding, QoQ/YoY/CAGR formulas, comparability & additivity guards, bounded HHI thresholds, revenue decomposition, Ind AS 116 lease reconciliation, and deterministic insight thresholds.
- **Thin API Layer (`quantour/api/`):** Validates HTTP inputs, injects `get_ro_db`, calls Phase 3 functions, maps dataclasses/DataFrames via `converters.py`, and sanitizes JSON via `utils.py`. It contains **no financial math**.
- **Pure Presentation & Formatting (`web/src/lib/format.ts`):** Formats numbers returned by the API without modifying values:
  - `formatInrCrore(35307)` -> `"₹35,307 Cr"`
  - `formatArpu(271)` -> `"₹271"`
  - `formatSubscribers(495.2)` -> `"495.2 M"`
  - `formatPctChange(10.05)` -> `"+10.05%"` vs. `formatPpChange(-1.2)` -> `"-1.20 pp"` vs. `formatBpsChange(-120)` -> `"-120 bps"`
  - **Null-safety contract:** `isMissingNumber()` ensures `null`, `undefined`, `NaN`, and `Infinity` **always** render as `"—"` (`DEFAULT_FALLBACK`) and **never** `"0"`, matching the backend's strict distinction between true zero and unreported disclosures. *(The only arithmetic inside React components is strictly visual coordinate layout—such as computing stacked waterfall bar `base` offsets in `WaterfallDecompositionChart.tsx` or linear cobalt color interpolation in `BenchmarkHeatmapChart` from precomputed backend values.)*

---

## 13. Representative Code Walkthroughs

### 13.1 `quantour/api/errors.py`: Turning Domain Guards into Structured HTTP 422 `ErrorEnvelope`s

```python
@app.exception_handler(ComparabilityError)
async def _handle_comparability_error(
    request: Request, exc: ComparabilityError
) -> JSONResponse:
    diags = [_diagnostic_to_model(d) for d in exc.diagnostics]
    return _error_response(
        request,
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code="COMPARABILITY_ERROR",
        message=str(exc),
        diagnostics=diags,
        details={"diagnostic_count": len(diags)},
    )
```
- **Why this matters:** Phase 3 (`quantour/analytics/guards.py`) raises pure Python `ComparabilityError` exceptions with zero awareness of HTTP. Registering `_handle_comparability_error` in `quantour/api/errors.py` bridges the analytical domain cleanly into HTTP `422` while preserving every structured `DiagnosticMessage` inside `ErrorEnvelope`.

### 13.2 `quantour/api/routers/analytics.py`: Strict vs. Tolerant Benchmarking (`strict` flag)

```python
    rank_entries = compute_peer_ranking(
        metric_id=metric_id,
        period_id=period_id,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
        company_id=company_filter,
        higher_is_better=higher_is_better,
        tie_method=tie_method,
        db=db,
        industry_id=industry_id,
        raise_on_incompatible=strict,
    )
```
- **Why this matters:** Interactive single-metric pages (`/benchmarking`) pass `strict=true` so invalid requests fail loudly with `HTTP 422`, whereas multi-period grid endpoints (`/api/v1/analytics/benchmarks/matrix`) and composite overview endpoints (`/api/v1/analytics/market-overview`) pass `strict=false` so one blocked period (`2025-Q4` HHI or missing peer) returns `status: "blocked"` or `insufficient_data` for that cell without crashing the rest of the grid!

### 13.3 `web/src/lib/api/client.ts` & `queries.ts`: Non-Retryable Client Errors

```ts
export class QuantourApiError extends Error {
  ...
  get isNonRetryableClientError(): boolean {
    return (
      this.statusCode === 400 ||
      this.statusCode === 403 ||
      this.statusCode === 404 ||
      this.statusCode === 422
    );
  }
}

export function shouldRetryQuantourQuery(
  failureCount: number,
  error: unknown,
): boolean {
  if (error instanceof QuantourApiError && error.isNonRetryableClientError) {
    return false;
  }
  return failureCount < 2;
}
```
- **Why this matters:** Default React Query retries *every* thrown error 3 times with exponential backoff. Without `shouldRetryQuantourQuery`, triggering a `422 COMPARABILITY_ERROR` would hang the UI in a loading skeleton for several seconds before finally surfacing the guard banner.

### 13.4 `web/src/components/charts/TimeSeriesChart.tsx`: `connectNulls: false` & Unit-Aware Tooltips

```ts
return {
  name: s.label,
  type: "line",
  data: dataValues,
  connectNulls: false,
  ...
};
```
And inside the tooltip formatter:
```ts
if (isLevelPctUnit) {
  if (pt.qoqPp !== null && pt.qoqPp !== undefined) {
    deltaPieces.push(`QoQ ${formatPpChange(pt.qoqPp)}`);
  }
} else {
  if (pt.qoqPct !== null && pt.qoqPct !== undefined) {
    deltaPieces.push(`QoQ ${formatPctChange(pt.qoqPct)}`);
  }
}
```
- **Why this matters:** Both visual truth (`connectNulls: false` leaving missing quarters blank) and financial precision (`pp` for EBITDA margin changes vs. `%` for revenue changes) are enforced right at the ECharts configuration layer.

---

## 14. Practical Hands-On Exercises

1. **Trigger & Inspect Both `200 OK` and `422 COMPARABILITY_ERROR`:**
   - Start the API (`uvicorn quantour.api.main:app --port 8000`) or use FastAPI `TestClient`.
   - Call `GET /api/v1/analytics/benchmarks?metric_id=ebitda_margin&period_id=2026-Q3&scope_group=india_operator_reported&weight_metric_id=revenue` and verify `weighted_mean` (`56.78%`) vs `unweighted_mean` (`53.67%`).
   - Now call `GET /api/v1/analytics/benchmarks?metric_id=arpu&period_id=2026-Q3&scope_group=india_operator_reported&include_sum=true&strict=true` and inspect the HTTP `422` `ErrorEnvelope` (`NON_ADDITIVE_AGGREGATION`).
2. **Verify Non-Adjacent Quarter Suppression & `connectNulls: false`:**
   - Call `GET /api/v1/analytics/timeseries?metric_id=capex&company_ids=vi&reporting_scope=consolidated_india` and confirm that `2026-Q3` suppresses `qoq_pct: null` with `NON_ADJACENT_PERIOD` while reporting `yoy_pct: 125.49`.
   - Open `/companies?company=vi` in the Next.js UI and confirm the CAPEX & CAPEX Intensity charts display a clean visual break at `Q1 FY27` (`2026-Q2`).
3. **Verify OpenAPI-to-TypeScript Parity:**
   - Run `.venv/bin/python -c 'import json; from quantour.api.main import app; assert json.load(open("quantour/api/openapi.json")) == app.openapi()'` to confirm `quantour/api/openapi.json` matches the live FastAPI application.
   - Trace `HHIResultModel` from `quantour/api/schemas.py` -> `quantour/api/openapi.json` -> `web/src/lib/api/openapi.generated.ts` -> `web/src/lib/api/types.ts` -> `web/src/components/charts/MarketShareChart.tsx`.
4. **Trace a Full Provenance Trail from UI Insight to PDF Page:**
   - Open `/intelligence`, locate Vodafone Idea's `RULE_INDAS116_ACCOUNTING_WEDGE` card, click **Inspect Evidence**, and note a `source_id` (e.g., `vi_qr_2025_q2` or `vi_bse_qr_2026_q3`).
   - Query `GET /api/v1/evidence/sources/{source_id}` and verify `sha256_checksum`, `page_count`, and linked `observations[]` showing raw vs. canonical scaling.
5. **Reconcile Row-Level vs. Cell-Level Counts on `/integrity`:**
   - Call `GET /api/v1/quality/overview?only_gaps=false` and verify why `counts.quarantined_count` (`10`) exceeds `counts.coverage_quarantined_count` (`8`) by exactly `2` superseded Vodafone Idea `2025-Q4` restatements, while `coverage_cells_total` equals `186 + 8 + 6 + 10 + 18 = 228`.

---

## 15. Interview Questions Grounded in Quantour Phase 4 (Twimbit, S&P Global & BI Engineering)

1. **Decoupled REST API vs. Monolithic BI Scripts:**
   *"Why did you separate Quantour into a FastAPI REST service + Next.js frontend instead of building a single-process Python dashboard, and how do you guarantee the API cannot accidentally mutate DuckDB?"*
   - *Key points:* Decoupling isolates UI re-renders from database reads, enables OpenAPI-typed multi-consumer access, and allows `Depends(get_ro_db)` to open DuckDB strictly via `read_only=True` + AST-checked `validate_readonly_sql()` + CORS restricted to `GET, HEAD, OPTIONS`.
2. **HTTP 422 Domain Errors vs. Retry Loops in TanStack Query:**
   *"In an analytics platform, what is the difference between a 404, a syntactic 422, a domain 422 (`ComparabilityError`), and a 503—and how should the frontend query client treat retries for each?"*
   - *Key points:* `404` = unknown ID/resource; syntactic `422` = Pydantic parameter bounds failure; domain `422` = semantically invalid math (summing ARPU or mixing `scope_group`s); `503` = missing DuckDB file. Client errors (`400`/`403`/`404`/`422`) are deterministic and non-retryable (`shouldRetryQuantourQuery`), whereas `5xx`/network faults may retry briefly.
3. **Preventing Schema Drift with OpenAPI Codegen:**
   *"How do you prevent backend Python model changes from silently breaking frontend TypeScript charts?"*
   - *Key points:* Pydantic v2 (`quantour/api/schemas.py`) generates `quantour/api/openapi.json`, `openapi-typescript` generates `openapi.generated.ts`, `types.ts` derives query/response types via `ApiQueryParams<P>`/`ApiResponse200<P>`, and `tsc --noEmit` (`strict: true`, `noUncheckedIndexedAccess: true`) fails the build on any mismatch.
4. **Financial Visualization Honesty (`connectNulls`, `%` vs. `pp`, Partial Market Bars):**
   *"What visual lies happen by default in standard charting libraries when plotting financial data, and how did you configure Apache ECharts to prevent them?"*
   - *Key points:* Setting `connectNulls: false` so unreported quarters (Vi `2026-Q2` CAPEX) leave gaps instead of misleading linear bridges; separating `pp` (`formatPpChange`) from `%` (`formatPctChange`) for ratios like EBITDA margin; rendering `Uncovered Rest of Market (~7.2%)` explicitly instead of re-normalizing top-3 shares to 100%; and using bounded HHI interval bands suppressed during quarantined quarters.
5. **Row-Level vs. Cell-Level Data Quality Reconciliation:**
   *"Your audit table shows 10 quarantined rows out of 212 observations, yet your coverage matrix shows 8 quarantined-only cells out of 228 cells. Is that a bug?"*
   - *Key points:* No—`observations` stores historical filing versions (preserving `2` superseded Vi `2025-Q4` rows as `quarantined`), whereas `v_data_coverage_gaps` aggregates by unique `(company_id, reporting_scope, period_id, metric_id)` cell. Because newer valid restatements exist for those 2 cells, they resolve to `valid` at cell level, leaving `8` genuinely unresolved quarantined cells (M2M structural break + provisional TRAI shares).
6. **Separation of Calculation Logic from UI Presentation:**
   *"Why shouldn't React components compute weighted averages, CAGR, or QoQ deltas from raw arrays fetched from the backend?"*
   - *Key points:* Re-implementing financial math in JS causes client/server divergence, bypasses comparability/additivity/calendar-scaffolding guards, and breaks auditability. Calculations stay in `quantour/analytics` + DuckDB SQL views; `web/src/lib/format.ts` strictly handles unit display and renders `null`/`NaN` as `"—"` (never `"0"`).
7. **Next.js App Router, `useSearchParams()`, and CORS:**
   *"Why does Next.js require `<Suspense>` boundaries around components calling `useSearchParams()`, and why would `curl` succeed against FastAPI while a browser `fetch` from `localhost:3000` fails?"*
   - *Key points:* `useSearchParams()` opts a subtree into dynamic URL reading during Next.js prerendering, requiring `<Suspense>` fallback boundaries (`layout.tsx`, `intelligence/page.tsx`, `evidence/page.tsx`). `curl` ignores CORS, whereas browsers enforce Same-Origin Policy across ports (`3000` vs `8000`) unless FastAPI's `CORSMiddleware` explicitly allows the frontend origin in `QUANTOUR_CORS_ORIGINS`.
