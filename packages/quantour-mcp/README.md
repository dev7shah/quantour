# `quantour-mcp` — Quantour Financial Intelligence MCP Server

Verified read-only Model Context Protocol (MCP) distribution wrapper over the core `quantour` package.

> **PyPI Availability Check (2026-12-10)**: Both `https://pypi.org/pypi/quantour/json` and `https://pypi.org/pypi/quantour-mcp/json` returned HTTP `404` (names available; neither published to PyPI yet). Until authorized release, run from built wheels (`uvx --with-editable . quantour-mcp` or `uvx --from ./dist/quantour-0.1.0-py3-none-any.whl quantour-mcp`) or install locally (`uv pip install ./dist/*.whl`).

## Local Dataset Discovery & First-Run Initialization

`quantour-mcp` does not bundle restricted raw provider caches or private keys inside the wheel. Point it to your local Quantour data directory using CLI flags or `QUANTOUR_DATA_DIR`, or initialize a synthetic demo workspace on first run:

```bash
# Option A: Seed a clean local synthetic demo workspace
quantour init --demo
quantour-mcp --all

# Option B: Auto-seed demo datasets on first MCP startup
quantour-mcp --all --init-demo-if-missing

# Option C: Point to an existing Quantour data directory
export QUANTOUR_DATA_DIR=/path/to/quantour/data
quantour-mcp --all
```

Or pass explicit storage paths cleanly:

```bash
quantour-mcp \
  --all \
  --db-path /path/to/quantour.duckdb \
  --rag-index-dir /path/to/rag/index \
  --market-db-path /path/to/market_intelligence.duckdb \
  --corporate-db-path /path/to/corporate_intelligence.duckdb \
  --corporate-index-dir /path/to/rag/corporate_index \
  --regulatory-db-path /path/to/regulatory_intelligence.duckdb \
  --regulatory-rag-dir /path/to/rag/regulatory_index
```

Verify datasets before connecting an MCP client:

```bash
quantour doctor
```
