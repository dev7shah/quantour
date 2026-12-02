# Quantour Application Directory

This directory was reserved in Phases 1–3 as a placeholder for future product interfaces.

In **Phase 4**, the production interactive interface and backend API are organized as a decoupled full-stack architecture:

- **Backend REST API (`quantour/api/`)**: Versioned FastAPI service (`/api/v1`) backed by read-only DuckDB views (`data/processed/quantour.duckdb`) and the existing Phase 3 analytics & deterministic intelligence engines.
- **Frontend Web Terminal (`web/`)**: Next.js (App Router, TypeScript, Tailwind CSS, shadcn/ui, Apache ECharts, TanStack Table, TanStack Query) financial research workspace consuming the OpenAPI-typed REST API.

See the root [README.md](../README.md) and [docs/phase4_walkthrough.md](../docs/phase4_walkthrough.md) for setup and launch instructions.
