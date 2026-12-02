# Ensures `dicom_mcp` is importable from the repository `mcp/` directory during
# tests, without turning `mcp/` itself into a package (which would shadow the
# installed MCP SDK imported as `mcp`). pytest's rootdir-based import mode places
# `mcp/tests/` on sys.path via this conftest's own directory handling.
import os
import sys

_MCP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MCP_DIR not in sys.path:
    sys.path.insert(0, _MCP_DIR)
