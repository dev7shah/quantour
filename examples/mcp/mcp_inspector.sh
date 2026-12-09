#!/usr/bin/env bash
# Generic local stdio check and MCP Inspector launch example
set -euo pipefail
DATA_DIR="${QUANTOUR_DATA_DIR:-$(pwd)/data}"
echo "To inspect Quantour MCP tools/resources locally:"
echo "npx @modelcontextprotocol/inspector quantour-mcp --all --rag-mode bm25_only --db-path ${DATA_DIR}/processed/quantour.duckdb"
