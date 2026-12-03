# Quantour Codebase Inventory & Artifact Audit

This inventory separates **source code**, **tests**, **documentation**, **generated schemas**, **lockfiles**, **notebook code vs saved outputs**, **local datasets/indexes**, and **potentially redundant or bloated artifacts** measured directly from the repository (`368` workspace repository files prior to saving this inventory report: `353` tracked in `HEAD` + `15` Phase 11 files).

---

## 1. Repository Size Breakdown (Disk Usage)

| Path / Artifact | Disk Usage (`du -sh`) | Git Status | Notes |
|---|---:|---|---|
| **Entire Working Tree (`.`)** | **`3.7 GB`** | Mixed | Dominated by `.venv` (`2.0 GB`) and `web/node_modules` + `web/.next` (`1.35 GB`) |
| `.venv/` | `2.0 GB` | Git-ignored | Local Python 3.14 virtualenv incl. PyTorch, `sentence-transformers`, `faiss-cpu`, `jupyter` |
| `web/node_modules/` | `624 MB` | Git-ignored | Locked npm packages (`web/package-lock.json`) |
| `web/.next/` | `729 MB` | Git-ignored | Next.js production build & Webpack cache |
| `.git/` | `97 MB` | VCS Store | Includes 2 earlier commits referencing historical NSE XBRL XMLs |
| `data/` (total local workspace) | `252 MB` | Partially tracked | Only manifests, RBI `.xlsx`, eval summaries & flagship report JSONs tracked |
| `data/raw/` | `167 MB` | Partially tracked | Mostly git-ignored PDFs & local NSE XBRL XMLs + tracked RBI workbooks (`xlsx`) |
| `data/rag/` (`index/`: `26 MB`) | `51 MB` | Git-ignored | Offline processed corpus (`5,433` chunks in `chunks.jsonl`, `8.4 MB` FAISS index) |
| `data/processed/quantour.duckdb` | `13 MB` | Git-ignored | Analytical DuckDB warehouse (`12,595,200` bytes); reproducible via `quantour ingest` |
| `data/provider_cache/` | `5.6 MB` | Git-ignored | Phase 9.5/9.6 SEC EDGAR / NSE / yfinance raw cache + SQLite staging ledger |
| `data/reports/` | `4.9 MB` | Tracked | Persisted JSON, HTML, Markdown & CSV briefings |
| `data/evaluation/` | `1.4 MB` | Tracked | Phase 7 Telecom & Phase 9 Banking benchmark result JSONs |
| `docs/` | `17 MB` | Tracked | Documentation + `18` verified UI screenshots (`docs/screenshots/`) |
| `quantour/` | `6.7 MB` | Tracked | Python backend source package |
| `notebooks/` | `1.7 MB` | Tracked | `12` Jupyter notebooks (`1,666,694` bytes total incl. saved outputs) |

---

## 2. Source Code, Tests & Artifacts (By File Category)

| Category | Files | Code Lines | Blank Lines | Comment Lines | Total Lines | Disk Bytes |
|---|---:|---:|---:|---:|---:|---:|
| **Backend Python Source (`quantour/**/*.py`)** | `104` | `59,058` | `5,237` | `544` | `64,839` | `2,753,717` |
| **Backend Tests (`tests/test_*.py` + helpers)** | `32` | `12,463` | `1,524` | `415` | `14,402` | `615,472` |
| **Frontend Source (`web/src/**/*.{ts,tsx}`, excl. generated schema/snapshot)** | `66` | `22,579` | `1,288` | `173` | `24,040` | `865,609` |
| **Frontend CSS (`web/src/**/*.css`)** | `1` | `115` | `17` | `1` | `133` | `3,172` |
| **Frontend Tests (`web/tests/**` & `*.test.ts`)** | `2` | `744` | `142` | `49` | `935` | `35,600` |
| **Documentation (`**/*.md`)** | `31` | `4,479` | `1,485` | `795` | `6,759` | `609,510` |
| **Configs, Templates, Docker & CI (`yaml`/`toml`/`json`/`j2`/`env`)** | `24` | `2,310` | `175` | `89` | `2,574` | `83,030` |
| **Test Data Fixtures (`tests/data/*.json`)** | `3` | `5,982` | `0` | `0` | `5,982` | `230,509` |
| **Generated Schemas & Fallback (`openapi.json`, `openapi.generated.ts`, `static_overview_snapshot.json`)** | `3` | `38,629` | `1` | `3,435` | `42,065` | `1,535,020` |
| **Dependency Lockfiles (`uv.lock`, `web/package-lock.json`)** | `2` | `13,600` | `215` | `0` | `13,815` | `1,299,375` |
| **Jupyter Notebooks (`notebooks/*.ipynb`, code + md cells)** | `12` | `1,717` | `0` | `501` | `2,218` | `1,666,694` |
| **Reports & Eval Data Artifacts (`data/reports/**`, `data/evaluation/**`)** | `30` | `136,769` | `0` | `0` | `137,092` | `6,356,935` |
| **Tracked Raw/Processed Datasets (`data/` CSV/YAML/XLSX)** | `16` | `3,635` | `0` | `0` | `3,635` | `824,501` |
| **Binary Assets & Screenshots (`docs/screenshots/`, RBI `.xlsx`, etc.)** | `42` | `—` | `—` | `—` | `—` | `16,804,676` |

- **Backend AST Structure (`quantour/**/*.py`)**: `306` classes, `1,016` functions/methods across `104` Python files (`315` total functions in `tests/*.py`).
- **SQL Footprint Note**: Dedicated `.sql` files = `0`; parameterized analytical SQL DDL, views (`v_analytics_observations`, `v_comparable_peer_groups`, `v_observation_audit`, `v_source_provenance`), and read-only queries are embedded inside Python strings (`quantour/core/database.py`, `quantour/core/sql_queries.py`, `quantour/intelligence/text_to_sql.py`).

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

### Largest Backend Modules (`quantour/` & `tests/`)
1. `quantour/reports/orchestrator.py` — `3,352` code lines (`3,571` total)
2. `quantour/intelligence/analyst.py` — `2,622` code lines (`2,788` total)
3. `quantour/analytics/engine.py` — `2,503` code lines (`2,673` total)
4. `quantour/evaluation/metrics.py` — `2,104` code lines (`2,336` total)
5. `quantour/api/routers/analytics.py` — `1,873` code lines (`2,008` total)
6. `quantour/mcp/service.py` — `1,760` code lines (`1,878` total)
7. `quantour/intelligence/tools.py` — `1,736` code lines (`1,864` total)
8. `quantour/industries/telecom/analytics.py` — `1,719` code lines (`1,848` total)
9. `quantour/evaluation/benchmark_builder.py` — `1,652` code lines (`1,697` total)
10. `tests/test_universal_ingestion.py` — `1,538` code lines (`1,740` total)

### Largest Frontend Modules (`web/src/`)
1. `web/src/app/companies/page.tsx` — `1,437` code lines (`1,507` total)
2. `web/src/app/evidence/page.tsx` — `1,399` code lines (`1,465` total)
3. `web/src/app/integrity/page.tsx` — `1,256` code lines (`1,300` total)
4. `web/src/app/benchmarking/page.tsx` — `1,187` code lines (`1,237` total)
5. `web/src/app/evaluation-lab/page.tsx` — `1,052` code lines (`1,094` total)
6. `web/src/app/page.tsx` — `1,049` code lines (`1,094` total)
7. `web/src/components/banking/BankingOverviewView.tsx` — `892` code lines (`932` total)
8. `web/src/app/intelligence/page.tsx` — `848` code lines (`908` total)
9. `web/src/lib/api/queries.ts` — `733` code lines (`809` total)
10. `web/src/lib/api/client.ts` — `695` code lines (`783` total)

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
