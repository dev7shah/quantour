# `quantour-mcp` — Quantour Financial Intelligence MCP Server

Verified read-only Model Context Protocol (MCP) distribution wrapper over the core `quantour` package.

> **PyPI Availability Check (2026-12-09)**: `https://pypi.org/pypi/quantour-mcp/json` returned HTTP `404` (name available; not yet published to PyPI). Install locally from a cloned Quantour repository (`uv pip install -e .` or `uvx --from . quantour-mcp`) until published to PyPI/TestPyPI.

## Local Dataset Discovery

`quantour-mcp` does not bundle proprietary financial data inside the wheel. Point it to your local Quantour data directory using CLI flags or `QUANTOUR_DATA_DIR`:

```bash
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
