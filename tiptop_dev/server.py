"""Minimal MCP server (JSON-RPC 2.0 over stdio, newline-delimited). Standard library only."""

from __future__ import annotations

import json
import sys
import traceback

from . import __version__, config
from .config import TiptopError
from .ops import Tiptop
from .tools import TOOLS, call

SUPPORTED = ["2025-06-18", "2025-03-26", "2024-11-05"]
INSTRUCTIONS = (
    "TIPTOP ERP GP5.0 / Genero 2.02 AP server tools. Workflow for code changes: pull -> edit the "
    "local mirror file with Edit -> lint -> build (push with optional remote _YYMMDD backup + r.c2 + r.l2 with "
    "structured errors). Default env toptest; topprod/topstd are read-only by config, and reading topprod with "
    "any tool requires allow_prod=true after explicit user confirmation. Standard $TOP code is "
    "protected: use copy_to_cust, then edit the $CUST copy. Code-change conventions: append header comments "
    "at the last line before DATABASE/GLOBALS, place new FUNCTIONs at the end of the .4gl file, and default "
    "the comment author to lowercase 'by AI' unless the user specifies a person. "
    "Language codes: 0=繁體, 2=简体, 1=English."
)


def _send(msg: dict) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    tt: Tiptop | None = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        rid, method, params = req.get("id"), req.get("method", ""), req.get("params") or {}
        if rid is None:  # notification
            continue
        try:
            if method == "initialize":
                ver = params.get("protocolVersion")
                result = {"protocolVersion": ver if ver in SUPPORTED else SUPPORTED[0],
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "tiptop", "version": __version__},
                          "instructions": INSTRUCTIONS}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [{"name": t["name"], "description": t["description"],
                                     "inputSchema": t["schema"]} for t in TOOLS]}
            elif method == "tools/call":
                if tt is None:
                    tt = Tiptop(config.load())
                try:
                    out = call(tt, params.get("name", ""), params.get("arguments") or {})
                    is_err = isinstance(out, dict) and out.get("success") is False
                    text = json.dumps(out, ensure_ascii=False, indent=1)
                except (TiptopError, KeyError, TypeError, ValueError) as exc:
                    is_err, text = True, f"Error: {exc}"
                except Exception as exc:  # noqa: BLE001 - report, keep serving
                    is_err, text = True, f"Internal error: {exc}\n{traceback.format_exc(limit=3)}"
                result = {"content": [{"type": "text", "text": text}], "isError": is_err}
            else:
                _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Unknown method {method}"}})
                continue
            _send({"jsonrpc": "2.0", "id": rid, "result": result})
        except Exception as exc:  # noqa: BLE001
            _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": str(exc)}})
    if tt:
        tt.conn.close()
    return 0
