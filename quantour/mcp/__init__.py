"""Quantour Phase 10 Model Context Protocol (MCP) financial intelligence server."""

from __future__ import annotations

from quantour.mcp.config import DEFAULT_RAG_INDEX_DIR, DEFAULT_RAG_PROCESSED_DIR, QuantourMCPConfig
from quantour.mcp.server import create_mcp_server, main, serve_stdio
from quantour.mcp.service import QuantourMCPService

__all__ = [
    "DEFAULT_RAG_INDEX_DIR",
    "DEFAULT_RAG_PROCESSED_DIR",
    "QuantourMCPConfig",
    "QuantourMCPService",
    "create_mcp_server",
    "main",
    "serve_stdio",
]
