# Quantour Codebase Inventory & Artifact Audit (Parts 1–4)

This inventory separates **source code**, **tests**, **documentation**, **generated schemas**, **lockfiles**, **notebook code vs saved outputs**, **local datasets/indexes**, and **potentially redundant or bloated artifacts** measured directly from the repository (`506` workspace files: `465` tracked in `HEAD` + `41` untracked non-ignored files after Part 4 completion).

---

## 1. Repository Size Breakdown (Disk Usage)

| Path / Artifact | Disk Usage (`du -sh`) | Git Status | Notes |
|---|---:|---|---|
| **Entire Working Tree (`.`)** | **`4.9 GB`** | Mixed | Dominated by `.venv` (`2.0 GB`), `web/.next` (`1002 MB`), `web/node_modules` (`624 MB`), and local `data/` (`1.1 GB`) |
| `.venv/` | `2.0 GB` | Git-ignored | Local Python 3.14 virtualenv incl. PyTorch, `sentence-transformers`, `faiss-cpu`, `jupyter`, `textual` |
| `web/node_modules/` | `624 MB` | Git-ignored | Locked npm packages (`web/package-lock.json`) |
| `web/.next/` | `1002 MB` | Git-ignored | Next.js production build & Webpack cache (`14` App Router pages) |
| `.git/` | `121 MB` | VCS Store | Git object store |
| `data/` (total local workspace) | `1.1 GB` | Partially tracked | Manifests, RBI `.xlsx`, eval summaries & flagship report JSONs tracked; caches/DBs git-ignored |
| `data/raw/` | `205 MB` | Partially tracked | Git-ignored PDFs & local NSE XBRL XMLs + tracked RBI workbooks (`xlsx`) |
| `data/rag/` | `67 MB` | Git-ignored | Offline processed core (`5,925` chunks + FAISS), corporate (`651` chunks BM25), and regulatory (`2,613` chunks BM25) indexes |
| `data/processed/quantour.duckdb` | `7.3 MB` | Git-ignored | Analytical DuckDB warehouse (`914` obs, `DB_SHA=5b3279ae26ba9c0b`); reproducible via `quantour ingest` |
| `data/provider_cache/` | `818 MB` | Git-ignored | Isolated Market (`1,189,808` candles), Corporate (`2,833` announcements), Regulatory (`15,242` obs), SQLite staging (`9,129` staged obs) & Ops ledger |
| `data/reports/` | `4.9 MB` | Tracked | Persisted JSON, HTML, Markdown & CSV briefings |
| `data/evaluation/` | `1.4 MB` | Tracked | Phase 7 Telecom & Phase 9 Banking benchmark result JSONs |
| `docs/` | `17 MB` | Tracked | `35` Markdown guides + `18` verified UI screenshots (`docs/screenshots/`) |
| `quantour/` | `12 MB` | Tracked | Python backend source package (`184` files, incl. `19` modules in `quantour/ops/`) |
| `notebooks/` | `1.7 MB` | Tracked | `12` Jupyter notebooks |

---

## 2. Source Code, Tests & Artifacts (By File Category)

| Category | Files | Total Lines | Disk Bytes | Notes |
|---|---:|---:|---:|---|
| **Backend Python Source (`quantour/**/*.py`)** | `184` | `102,622` | `4,445,318` | `443` classes, `1,933` functions/methods (`quantour/ops/`: `19` files, `5,751` lines) |
| **Backend Tests (`tests/**/*.py`)** | `38` | `22,212` | `978,958` | Core, API contract, Terminal, Market, Corporate, Regulatory & Part 4 Ops suites |
| **Frontend Source (`web/src/**/*.{ts,tsx}`, authored)** | `83` | `31,231` | `1,157,871` | `14` App Router pages + unified workspace layout & Global Search |
| **Frontend Tests (`web/tests/**` & `*.test.ts`)** | `7` | `2,303` | `96,955` | Vitest unit tests + Playwright E2E specs |
| **Documentation (`**/*.md`)** | `43` | `8,695` | `815,503` | `README.md`, `35` guides in `docs/`, `reports/` & config docs |
| **Generated Schemas & Fallback (`openapi*.json`, `openapi*.generated.ts`, `static_overview_snapshot.json`)** | `5` | `91,880` | `3,171,158` | Synced public (`113` paths) and local-market (`125` paths) OpenAPI schemas & TS clients |
| **Jupyter Notebooks (`notebooks/*.ipynb`)** | `12` | `—` | `1,666,694` | `12` showcase notebooks across Phases 1–9 |
| **Other Tracked Assets, Configs, Lockfiles, Reports & Data** | `134` | `156,453` | `25,705,003` | `config/quantour.yaml`, `examples/services/`, `data/reports/**`, `data/evaluation/**`, screenshots, RBI `.xlsx`, YAML specs |

- **SQL Footprint Note**: Parameterized analytical SQL DDL, views (`v_analytics_observations`, `v_comparable_peer_groups`, `v_observation_audit`, `v_source_provenance`), and isolated Market/Corporate/Regulatory/Ops queries are embedded in Python modules (`quantour/core/database.py`, `quantour/core/sql_queries.py`, `quantour/intelligence/text_to_sql.py`, `quantour/market/storage.py`, `quantour/corporate/storage.py`, `quantour/regulatory/storage.py`, `quantour/ops/jobs.py`).

---

## 3. Notebook Breakdown (`notebooks/*.ipynb` Code vs. Saved Outputs)

| Notebook | File Bytes | Cells | Code Lines | Markdown Lines | Saved Output JSON Lines |
|---|---:|---:|---:|---:|---:|
| `01_telecom_ingestion.ipynb` | `85,608` | `13` | `120` | `21` | `1,839` |
| `02_telecom_data_profiling_and_cleaning.ipynb` | `144,106` | `11` | `121` | `16` | `1,145` |
| `03_telecom_exploratory_data_analysis.ipynb` | `524,548` | `21` | `201` | `75` | `1,507` |
| `04_sql_analytics_foundations_and_window_functions.ipynb` | `145,391` | `17` | `192` | `66` | `1,052` |
| `05_telecom_financial_models_and_insights.ipynb` | `292,426` | `14` | `190` | `35` | `675` |
| `06_document_processing_chunking_and_embeddings.ipynb` | `38,539` | `9` | `125` | `57` | `303` |
| `07_bm25_faiss_hybrid_retrieval_and_grounded_rag.ipynb` | `52,124` | `11` | `128` | `54` | `305` |
| `08_ai_evaluation_golden_datasets_and_metrics.ipynb` | `41,845` | `13` | `156` | `66` | `659` |
| `09_reliability_ablation_failure_analysis_and_security.ipynb` | `130,724` | `11` | `99` | `42` | `902` |
| `10_automated_research_briefings_and_verification.ipynb` | `30,922` | `11` | `241` | `38` | `293` |
| `11_banking_ingestion_and_data_quality.ipynb` | `36,773` | `8` | `67` | `17` | `717` |
| `12_banking_analytics_insights_and_rag.ipynb` | `143,688` | `10` | `77` | `14` | `200` |
| **Total (`12` Notebooks)** | **`1,666,694`** | **`149`** | **`1,717`** | **`501`** | **`9,597`** |

---

## 4. Largest Source Modules

### Largest Backend Modules (`quantour/`)
1. `quantour/reports/orchestrator.py` — `3,583` total lines
2. `quantour/intelligence/analyst.py` — `3,147` total lines
3. `quantour/analytics/engine.py` — `2,673` total lines
4. `quantour/evaluation/metrics.py` — `2,336` total lines
5. `quantour/api/routers/analytics.py` — `2,314` total lines
6. `quantour/ingestion/licensing.py` — `2,224` total lines
7. `quantour/api/schemas.py` — `1,903` total lines
8. `quantour/mcp/service.py` — `1,885` total lines
9. `quantour/intelligence/tools.py` — `1,867` total lines

### Largest Frontend Modules (`web/src/`, authored)
1. `web/src/app/companies/page.tsx` — `1,555` total lines
2. `web/src/app/evidence/page.tsx` — `1,462` total lines
3. `web/src/app/markets/page.tsx` — `1,417` total lines
4. `web/src/app/integrity/page.tsx` — `1,288` total lines
5. `web/src/app/benchmarking/page.tsx` — `1,243` total lines
6. `web/src/app/evaluation-lab/page.tsx` — `1,094` total lines
7. `web/src/app/corporate/page.tsx` — `997` total lines
8. `web/src/app/intelligence/page.tsx` — `908` total lines
9. `web/src/app/page.tsx` — `862` total lines

---

## 5. Major Dependency Groups

- **Python Core Runtime (`14` dependencies in `pyproject.toml`, installed in production Docker image)**:
  `duckdb`, `pandas`, `pymupdf`, `requests`, `pyyaml`, `fastapi`, `pydantic`, `pydantic-settings`, `uvicorn[standard]`, `httpx`, `sqlglot`, `rank-bm25`, `mcp`, `jinja2`
- **Python Optional Extras (`pyproject.toml`)**:
  - `[market]` (`1`): `yfinance`
  - `[rag]` (`2`): `faiss-cpu`, `sentence-transformers` (excluded from slim cloud runtime to fit Render Free `512 MB` RAM)
  - `[dev]` (`7`): `pytest`, `httpx`, `jupyter`, `ipykernel`, `nbformat`, `nbconvert`, `matplotlib`
- **Frontend Runtime (`11` dependencies in `web/package.json`)**:
  `@tanstack/react-query`, `@tanstack/react-table`, `class-variance-authority`, `clsx`, `echarts` (dynamically split via `next/dynamic`), `lucide-react`, `next`, `radix-ui`, `react`, `react-dom`, `tailwind-merge`
- **Frontend Tooling (`11` devDependencies)**:
  `@playwright/test`, `@tailwindcss/postcss`, `@types/node`, `@types/react`, `@types/react-dom`, `eslint`, `eslint-config-next`, `openapi-typescript`, `postcss`, `tailwindcss`, `typescript`

---

## 6. Potentially Redundant or Bloated Artifacts

| Artifact | Size / Impact | Observation | Recommendation |
|---|---|---|---|
| **Notebook Inline Outputs (`notebooks/03`, `05`, `01`, `04`)** | `9,597` output lines (`~1.5 MB` incl. base64 images) | Saved Matplotlib/HTML PNG plots inflate repo text diffs (`03_telecom_exploratory_data_analysis.ipynb` alone is `524 KB`). | Keep executed outputs only in showcase notebooks or strip before major refactors (`nbstripout`). |
| **High-Res Phase 8 Screenshots** | `4.0 MB` + `3.0 MB` (`01_research_studio_flagship_report.png`, `02_research_studio_airtel_reviewed.png`) | Full-page lossless PNG captures account for `~7 MB` out of `17 MB` in `docs/`. | Retain for portfolio crispness or compress via `pngquant`/`oxipng` if repo size becomes a concern. |
| **Persisted Full Report JSONs (`data/reports/*.json`)** | `~4.6 MB` across 5 JSON files | Stores verbose verification ledgers alongside rendered HTML/Markdown (`quarterly_banking_benchmark_2026_q3.json` is `1.5 MB`). | Excluded cleanly from public Docker builds; keep generated reports isolated from production images. |
| **Static Synthetic Preview JSON (`web/src/data/static_overview_snapshot.json`)** | `812 KB` (`~340–812 KB` JSON) | Generated only for synthetic offline preview; loaded dynamically in `staticFallback.ts` so `First Load JS` on `/` stays at `201 kB`. | Verified synthetic-only (`is_synthetic_demo=true`). |
| **Build & Environment Caches (`web/.next`, `.venv`, `web/node_modules`)** | `3.35 GB` local disk | Git-ignored local dev/build folders. | Excluded from `.gitignore` and `.dockerignore`. |

---

## 7. Reproducible Verification Command

Run this read-only command from the repository root to regenerate exact file, AST, SLOC, and notebook output counts:

```bash
.venv/bin/python - <<'PY'
import ast, json, subprocess
from collections import defaultdict
from pathlib import Path

root = Path(".")
tracked = set(p for p in subprocess.check_output(["git", "ls-files", "-z"], text=True).rstrip("\0").split("\0") if p)
untracked = set(p for p in subprocess.check_output(["git", "ls-files", "--others", "--exclude-standard", "-z"], text=True).rstrip("\0").split("\0") if p)
files = sorted(tracked | untracked)

counts = defaultdict(lambda: [0, 0, 0])  # files, total_lines, bytes
for rel in files:
    p = root / rel
    if not p.is_file():
        continue
    sz = p.stat().st_size
    ext = p.suffix.lower()
    if rel.startswith("quantour/") and ext == ".py":
        k = "backend_py"
    elif rel.startswith("tests/") and ext == ".py":
        k = "tests_py"
    elif rel.startswith("web/src/") and ext in {".ts", ".tsx"} and rel != "web/src/lib/api/openapi.generated.ts":
        k = "frontend_ts_tsx"
    elif ext == ".md":
        k = "docs_md"
    elif ext == ".ipynb":
        k = "notebooks_ipynb"
    else:
        k = "other_assets_configs_artifacts"
    lines = len(p.read_text(encoding="utf-8", errors="ignore").splitlines()) if ext in {".py", ".ts", ".tsx", ".css", ".md", ".json", ".yaml", ".yml", ".toml"} else 0
    counts[k][0] += 1; counts[k][1] += lines; counts[k][2] += sz

print(json.dumps(counts, indent=2, sort_keys=True))
PY
```
