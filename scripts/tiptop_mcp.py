#!/usr/bin/env python3
"""
Zero-dependency stdio MCP server exposing TIPTOP ERP GP5.0 (Genero 2.02 4GL)
code read/modify/compile/link/form-compile tools on the AP server.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tiptop_client as tc

SERVER_INFO = {"name": "tiptop-ap", "version": "1.0.0"}
SUPPORTED_PROTOCOL = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "tiptop_info",
        "description": "Verify SSH connectivity and show TIPTOP ERP environment paths/versions (toptest, topprod, topstd).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"}
            },
        },
    },
    {
        "name": "tiptop_list_modules",
        "description": "List TIPTOP standard ($TOP) and customized ($CUST) modules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "scope": {"type": "string", "enum": ["all", "cust", "std"], "default": "all"},
            },
        },
    },
    {
        "name": "tiptop_find_program",
        "description": "Find .4gl, .per, .4fd, .42m, .42r, .42f, .42x, .global, .sch, .sql, .4ad, .4tm files matching a program/form name across $CUST and $TOP (depth <= 5).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Substring of program or form name, e.g. saapt110 or cbxp820"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "max_results": {"type": "integer", "default": 80},
            },
            "required": ["query"],
        },
    },
    {
        "name": "tiptop_grep_code",
        "description": "Search 4GL/PER/4FD source code on the AP server using fixed-string grep.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "module": {"type": "string", "description": "Optional module name (e.g. cap, cbx, aap)"},
                "scope": {"type": "string", "enum": ["cust", "std", "all"], "default": "cust"},
                "file_ext": {"type": "string", "default": "4gl"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "max_results": {"type": "integer", "default": 80},
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "tiptop_read_file",
        "description": "Read a remote TIPTOP source/error/schema file with line numbers and detected encoding. Accepts absolute path, 'cust:<path>', 'std:<path>', or <module>/<subdir>/<file> (e.g. cap/4gl/saapt110.4gl).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "start_line": {"type": "integer", "default": 1},
                "end_line": {"type": "integer", "default": 400},
            },
            "required": ["path"],
        },
    },
    {
        "name": "tiptop_patch_file",
        "description": "Surgically replace an exact text block in a remote TIPTOP file. Automatically backs up the original file locally and enforces Unix LF UTF-8 encoding. Hard-blocks topstd, blocks topprod unless allow_prod=true, and blocks $TOP (/tiptop/) unless allow_std=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "target": {"type": "string", "description": "Exact existing text to replace"},
                "replacement": {"type": "string", "description": "Replacement text"},
                "replace_all": {"type": "boolean", "default": False},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "allow_prod": {"type": "boolean", "default": False},
                "allow_std": {"type": "boolean", "default": False},
                "remote_backup": {"type": "boolean", "default": False, "description": "Also create remote <name>_YYMMDD backup per TIPTOP doc convention"},
            },
            "required": ["path", "target", "replacement"],
        },
    },
    {
        "name": "tiptop_write_file",
        "description": "Write or overwrite a full remote TIPTOP file (UTF-8, Unix LF). Automatically backs up the previous file locally. Hard-blocks topstd, blocks topprod unless allow_prod=true, and blocks $TOP (/tiptop/) unless allow_std=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
                "backup": {"type": "boolean", "default": True},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "allow_prod": {"type": "boolean", "default": False},
                "allow_std": {"type": "boolean", "default": False},
                "remote_backup": {"type": "boolean", "default": False, "description": "Also create remote <name>_YYMMDD backup per TIPTOP doc convention"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "tiptop_compile_4gl",
        "description": "Compile a 4GL source file to .42m using TIPTOP r.c2 (Genero fglcomp 2.02). Hard-blocks topstd, blocks topprod unless allow_prod=true, and blocks $TOP unless allow_std=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "module": {"type": "string", "description": "Module directory name, e.g. cap, cbx, aap"},
                "prog": {"type": "string", "description": "Program name without .4gl, e.g. saapt110"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "allow_prod": {"type": "boolean", "default": False},
                "allow_std": {"type": "boolean", "default": False},
            },
            "required": ["module", "prog"],
        },
    },
    {
        "name": "tiptop_link_42r",
        "description": "Link compiled .42m modules into an executable .42r (or lib/sub/qry .42x) using TIPTOP r.l2. Verifies .42x artifact for shared libraries. Hard-blocks topstd and blocks topprod unless allow_prod=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prog": {"type": "string", "description": "Program ID in zz_file/gal_file (e.g. aapt110) or lib/sub/qry"},
                "module": {"type": "string", "description": "Optional module directory"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "allow_prod": {"type": "boolean", "default": False},
                "allow_std": {"type": "boolean", "default": False},
            },
            "required": ["prog"],
        },
    },
    {
        "name": "tiptop_compile_form",
        "description": "Compile a Genero form (.4fd via r.f2.4fd/gsform, or .per via r.f2.per/fglform) into .42f. Hard-blocks topstd, blocks topprod unless allow_prod=true, and blocks $TOP unless allow_std=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "module": {"type": "string"},
                "form_name": {"type": "string", "description": "Form name without extension"},
                "mode": {"type": "string", "enum": ["auto", "4fd", "per"], "default": "auto"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "allow_prod": {"type": "boolean", "default": False},
                "allow_std": {"type": "boolean", "default": False},
            },
            "required": ["module", "form_name"],
        },
    },
    {
        "name": "tiptop_run_shell",
        "description": "Run a read-only or diagnostic shell command on the TIPTOP AP server with the chosen environment profile sourced. Mutating commands on topstd are blocked; topprod requires allow_prod=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "timeout": {"type": "integer", "default": 120},
                "allow_prod": {"type": "boolean", "default": False},
            },
            "required": ["command"],
        },
    },
    {
        "name": "tiptop_copy_to_cust",
        "description": "Copy a standard $TOP file (.4gl, .4fd, .per, .global) into $CUST custom module, applying standard custom-zone adjustments (top.global, cl_setup, WITH FORM) for .4gl files. Refuses overwrite unless overwrite=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "std_path": {"type": "string", "description": "Standard path e.g. aap/4gl/saapt110.4gl or /u1/toptest/tiptop/aap/4gl/saapt110.4gl"},
                "cust_module": {"type": "string", "description": "Optional target custom module e.g. cap, cpm, clib (auto-inferred if omitted)"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "overwrite": {"type": "boolean", "default": False},
                "adjust_cust_refs": {"type": "boolean", "default": True},
                "allow_prod": {"type": "boolean", "default": False},
            },
            "required": ["std_path"],
        },
    },
    {
        "name": "tiptop_compile_schema",
        "description": "Regenerate TIPTOP database schema file (<db_name>.sch in $FGLDBPATH) using r.s2 after table/column DDL changes, optionally verifying a table in .sch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "db_name": {"type": "string", "default": "ds"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "table_check": {"type": "string", "description": "Optional table name to verify in <db_name>.sch"},
                "allow_prod": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "tiptop_query_dict",
        "description": "Run read-only TIPTOP Oracle data dictionary / setup queries: program (zz_file/gax_file/gal_file), reverse_link (who links a .42m via gal_file), table (user_tab_columns + gat_file/gaq_file + ds.sch sync check), ze (ze_file errors), qry (gab_file), module (gao_file), form (gax_file/gav_file/gae_file).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query_type": {"type": "string", "enum": ["program", "reverse_link", "table", "ze", "qry", "module", "form"]},
                "target": {"type": "string", "default": "", "description": "Program ID, .42m module name, table name, ze code, qry name, module code, or form name (supports SQL % wildcard for table/ze/qry/module)"},
                "lang": {"type": "string", "default": "2", "description": "Language code (0=EN, 1=CN, 2=TW)"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "limit": {"type": "integer", "default": 80},
            },
            "required": ["query_type"],
        },
    },
    {
        "name": "tiptop_query_sql",
        "description": "Run a strictly read-only Oracle SELECT/WITH query against TIPTOP ds (blocks INSERT/UPDATE/DELETE/DDL/PLSQL and multi-statements; topprod requires allow_prod=true). Alias duplicate column names if selecting from joins.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "Single read-only SELECT or WITH query"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "limit": {"type": "integer", "default": 100, "description": "Maximum rows returned via ROWNUM <= limit (1..500)"},
                "allow_prod": {"type": "boolean", "default": False},
            },
            "required": ["sql"],
        },
    },
    {
        "name": "tiptop_rebuild",
        "description": "Inspect TIPTOP rebuild logs ($TOP/tmp/rebuild.*.out & rebuild.err) or batch-compile/link modules. mode='status' is read-only; 'compile_modules'/'link_modules' safely compile/link specified modules; 'full_rebuild' runs TIPTOP rebuild c (requires confirm_destructive=true).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["status", "compile_modules", "link_modules", "full_rebuild"], "default": "status"},
                "modules": {"type": "array", "items": {"type": "string"}},
                "shared_libs": {"type": "array", "items": {"type": "string"}},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "allow_prod": {"type": "boolean", "default": False},
                "allow_std": {"type": "boolean", "default": False},
                "confirm_destructive": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "tiptop_lint_4gl",
        "description": "Check a remote .4gl, .per, or .4fd file against TIPTOP custom coding standards (no tabs, 3-space indent, no {} comments, top.global/cl_setup/WITH FORM custom-zone refs, header tags, control NOT NULL/REQUIRED).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "env": {"type": "string", "enum": ["toptest", "topprod", "topstd"], "default": "toptest"},
                "max_issues": {"type": "integer", "default": 80},
            },
            "required": ["path"],
        },
    },
]


def _call_tool(name: str, args: dict[str, Any]) -> tuple[str, bool]:
    env = args.get("env", tc.DEFAULT_ENV)
    allow_prod = bool(args.get("allow_prod", False))
    allow_std = bool(args.get("allow_std", False))
    if name == "tiptop_info":
        res = tc.get_env_info(env)
    elif name == "tiptop_list_modules":
        res = tc.list_modules(env, args.get("scope", "all"))
    elif name == "tiptop_find_program":
        res = tc.find_program(args["query"], env, int(args.get("max_results", 80)))
    elif name == "tiptop_grep_code":
        res = tc.grep_code(
            args["pattern"],
            args.get("module"),
            args.get("scope", "cust"),
            args.get("file_ext", "4gl"),
            env,
            int(args.get("max_results", 80)),
        )
    elif name == "tiptop_read_file":
        res = tc.read_remote_file(
            args["path"],
            env,
            int(args.get("start_line", 1)),
            int(args.get("end_line", 400)),
        )
        header = (
            f"# {res['remote_path']} ({res['start_line']}-{res['end_line']} / {res['total_lines']}) "
            f"[{res.get('encoding', 'utf-8')}]\n"
        )
        return header + res["content"], False
    elif name == "tiptop_patch_file":
        res = tc.patch_remote_file(
            args["path"],
            args["target"],
            args["replacement"],
            env,
            bool(args.get("replace_all", False)),
            allow_prod,
            allow_std,
            bool(args.get("remote_backup", False)),
        )
    elif name == "tiptop_write_file":
        res = tc.write_remote_file(
            args["path"],
            args["content"],
            env,
            bool(args.get("backup", True)),
            allow_prod,
            allow_std,
            bool(args.get("remote_backup", False)),
        )
    elif name == "tiptop_compile_4gl":
        res = tc.compile_4gl(args["module"], args["prog"], env, allow_prod, allow_std)
        return json.dumps(res, ensure_ascii=False, indent=2), not res["success"]
    elif name == "tiptop_link_42r":
        res = tc.link_42r(args["prog"], args.get("module"), env, allow_prod, allow_std)
        return json.dumps(res, ensure_ascii=False, indent=2), not res["success"]
    elif name == "tiptop_compile_form":
        res = tc.compile_form(
            args["module"], args["form_name"], args.get("mode", "auto"), env, allow_prod, allow_std
        )
        return json.dumps(res, ensure_ascii=False, indent=2), not res["success"]
    elif name == "tiptop_run_shell":
        res = tc.run_shell(args["command"], env, int(args.get("timeout", 120)), allow_prod)
        return json.dumps(res, ensure_ascii=False, indent=2), res["exit_code"] != 0
    elif name == "tiptop_copy_to_cust":
        res = tc.copy_to_cust(
            args["std_path"],
            args.get("cust_module"),
            env,
            bool(args.get("overwrite", False)),
            bool(args.get("adjust_cust_refs", True)),
            allow_prod,
        )
    elif name == "tiptop_compile_schema":
        res = tc.compile_schema(
            args.get("db_name", "ds"),
            env,
            args.get("table_check"),
            allow_prod,
        )
        return json.dumps(res, ensure_ascii=False, indent=2), not res["success"]
    elif name == "tiptop_query_dict":
        res = tc.query_dict(
            args["query_type"],
            args.get("target", ""),
            args.get("lang", "2"),
            env,
            int(args.get("limit", 80)),
        )
    elif name == "tiptop_query_sql":
        res = tc.query_sql(
            args["sql"],
            env,
            int(args.get("limit", 100)),
            allow_prod,
        )
    elif name == "tiptop_rebuild":
        res = tc.rebuild_modules(
            args.get("mode", "status"),
            args.get("modules"),
            args.get("shared_libs"),
            env,
            allow_prod,
            allow_std,
            bool(args.get("confirm_destructive", False)),
        )
        return json.dumps(res, ensure_ascii=False, indent=2), not res["success"]
    elif name == "tiptop_lint_4gl":
        res = tc.lint_4gl(args["path"], env, int(args.get("max_issues", 80)))
    else:
        return f"Unknown tool: {name}", True
    return json.dumps(res, ensure_ascii=False, indent=2), False


def _send(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}})
            continue

        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if req_id is None:
            # JSON-RPC notification (e.g. notifications/initialized)
            continue

        try:
            if method == "initialize":
                client_proto = params.get("protocolVersion") or SUPPORTED_PROTOCOL
                result = {
                    "protocolVersion": client_proto if client_proto in ("2024-11-05", "2025-03-26") else SUPPORTED_PROTOCOL,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                }
                _send({"jsonrpc": "2.0", "id": req_id, "result": result})
            elif method == "ping":
                _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
            elif method == "tools/call":
                tool_name = params.get("name", "")
                tool_args = params.get("arguments") or {}
                try:
                    text, is_err = _call_tool(tool_name, tool_args)
                except Exception as exc:
                    text, is_err = f"Error: {exc}", True
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": text}],
                            "isError": is_err,
                        },
                    }
                )
            else:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    }
                )
        except Exception as exc:
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32603, "message": str(exc)},
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
