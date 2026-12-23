"""Tool registry shared by the MCP server and the CLI."""

from __future__ import annotations

from typing import Any, Callable

from .ops import Tiptop

ENV = {"type": "string", "description": "TIPTOP env: toptest (default, writable), topstd, topprod (read-only unless enabled in config)"}
PATH = {"type": "string", "description": "Remote file: 'cap/4gl/saapt110.4gl', '/u1/toptest/topcust/cap/4gl/x.4gl', its local mirror path under work/, or 'cust:<path>' / 'std:<path>' for other files, e.g. std:config/top.global"}
ALLOW_STD = {"type": "boolean", "default": False, "description": "Allow changing standard $TOP code. Only when the user explicitly asked for it."}

ALLOW_PROD = {"type": "boolean", "default": False, "description": "Allow reading an env marked require_allow_prod (topprod). Only after the user explicitly confirmed it."}
REMOTE_BACKUP = {"type": "boolean", "description": "Also keep the day's first version on the server as <name>_YYMMDD. Default: remote_backup_default in tiptop.config.json."}


def _s(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or []}


TOOLS: list[dict[str, Any]] = [
    {"name": "info", "fn": "info", "args": {"env": "env_name"},
     "description": "Check the SSH session and show env paths (TOP, CUST, ORACLE_SID, Genero version) and whether the env is writable.",
     "schema": _s({"env": ENV})},
    {"name": "list_modules", "fn": "list_modules", "args": {"env": "env_name", "scope": "scope", "allow_prod": "allow_prod"},
     "description": "List the module directories in $CUST (topcust) and $TOP (tiptop).",
     "schema": _s({"allow_prod": ALLOW_PROD, "env": ENV, "scope": {"type": "string", "enum": ["all", "cust", "std"], "default": "all"}})},
    {"name": "find", "fn": "find", "args": {"query": "query", "env": "env_name", "kinds": "kinds", "limit": "limit", "allow_prod": "allow_prod"},
     "description": "Find source/artifact files whose name contains a program/form id, in $CUST and $TOP (5 levels deep; /42m/ excluded unless '42m' is in kinds).",
     "schema": _s({"allow_prod": ALLOW_PROD, "query": {"type": "string"}, "env": ENV,
                   "kinds": {"type": "string", "description": "comma list of extensions, default 4gl,per,4fd,42r,42f,42x,global,sch,sql,4ad,4tm"},
                   "limit": {"type": "integer", "default": 80}}, ["query"])},
    {"name": "grep", "fn": "grep",
     "args": {"pattern": "pattern", "env": "env_name", "module": "module", "scope": "scope", "ext": "ext",
              "regex": "regex", "ignore_case": "ignore_case", "context": "context", "limit": "limit", "allow_prod": "allow_prod"},
     "description": "Search source code on the server (grep -F by default, regex=true for grep -E). Returns path:line:text.",
     "schema": _s({"allow_prod": ALLOW_PROD, "pattern": {"type": "string"}, "env": ENV, "module": {"type": "string", "description": "e.g. cap, aap"},
                   "scope": {"type": "string", "enum": ["cust", "std", "all"], "default": "cust"},
                   "ext": {"type": "string", "default": "4gl", "description": "comma list, e.g. 4gl,per"},
                   "regex": {"type": "boolean", "default": False}, "ignore_case": {"type": "boolean", "default": False},
                   "context": {"type": "integer", "default": 0}, "limit": {"type": "integer", "default": 100}},
                  ["pattern"])},
    {"name": "read", "fn": "read", "args": {"path": "path", "env": "env_name", "start": "start", "end": "end", "allow_prod": "allow_prod"},
     "description": "Read a remote file with line numbers (no local copy made). Use pull instead when you intend to edit.",
     "schema": _s({"allow_prod": ALLOW_PROD, "path": PATH, "env": ENV, "start": {"type": "integer", "default": 1},
                   "end": {"type": "integer", "default": 400}}, ["path"])},
    {"name": "pull", "fn": "pull", "args": {"path": "path", "env": "env_name", "force": "force", "allow_prod": "allow_prod"},
     "description": "Download a remote file into the local mirror (work/<env>/...) and record its md5 baseline. "
                    "Then edit the local file with normal Edit/Write tools and call build (or push).",
     "schema": _s({"allow_prod": ALLOW_PROD, "path": PATH, "env": ENV, "force": {"type": "boolean", "default": False,
                                                       "description": "discard unpushed local edits"}}, ["path"])},
    {"name": "status", "fn": "status", "args": {"env": "env_name", "check_remote": "check_remote"},
     "description": "List mirrored files: local clean/modified, and (check_remote=true) whether the server copy changed since pull.",
     "schema": _s({"env": ENV, "check_remote": {"type": "boolean", "default": False}})},
    {"name": "diff", "fn": "diff", "args": {"path": "path", "env": "env_name", "allow_prod": "allow_prod"},
     "description": "Unified diff between the current server file and the local mirror copy.",
     "schema": _s({"allow_prod": ALLOW_PROD, "path": PATH, "env": ENV}, ["path"])},
    {"name": "push", "fn": "push", "args": {"path": "path", "env": "env_name", "force": "force", "reason": "reason", "allow_std": "allow_std", "remote_backup": "remote_backup"},
     "description": "Upload the local mirror copy to the server: refuses if the server file changed since pull (unless force), "
                    "saves a local backup, strips a BOM and keeps the server file's CRLF/LF style, writes atomically, logs to logs/audit.jsonl.",
     "schema": _s({"remote_backup": REMOTE_BACKUP, "allow_std": ALLOW_STD, "path": PATH, "env": ENV, "force": {"type": "boolean", "default": False},
                   "reason": {"type": "string", "description": "short note for the audit log / git history"}}, ["path"])},
    {"name": "patch", "fn": "patch", "args": {"path": "path", "old": "old", "new": "new", "env": "env_name", "replace_all": "replace_all", "allow_std": "allow_std", "remote_backup": "remote_backup"},
     "description": "Exact text replacement in a remote file (via the local mirror, with the same safety as push). "
                    "Prefer pull + Edit + build for multi-place changes.",
     "schema": _s({"remote_backup": REMOTE_BACKUP, "allow_std": ALLOW_STD, "path": PATH, "old": {"type": "string"}, "new": {"type": "string"}, "env": ENV,
                   "replace_all": {"type": "boolean", "default": False}}, ["path", "old", "new"])},
    {"name": "build", "fn": "build", "args": {"path": "path", "env": "env_name", "link": "link", "allow_std": "allow_std", "remote_backup": "remote_backup"},
     "description": "One step: push the mirror copy if changed -> r.c2 compile -> r.l2 link every program whose gal_file "
                    "link list contains this 4GL. Returns structured compile errors (line, message, error code).",
     "schema": _s({"remote_backup": REMOTE_BACKUP, "allow_std": ALLOW_STD, "path": PATH, "env": ENV,
                   "link": {"type": "string", "default": "auto",
                            "description": "'auto' (from gal_file), 'none', or comma list of program ids"}}, ["path"])},
    {"name": "compile", "fn": "compile", "args": {"path": "path", "env": "env_name", "module": "module", "prog": "prog", "allow_std": "allow_std"},
     "description": "Compile one 4GL (.4gl -> .42m) with r.c2 on the server as it is now (does not push). Structured errors.",
     "schema": _s({"allow_std": ALLOW_STD, "path": PATH, "env": ENV, "module": {"type": "string"}, "prog": {"type": "string"}})},
    {"name": "link", "fn": "link", "args": {"programs": "programs", "env": "env_name"},
     "description": "Link program(s) to .42r with r.l2 (program ids as in zz_file, e.g. aapt110; or lib/sub/qry).",
     "schema": _s({"programs": {"type": "array", "items": {"type": "string"}}, "env": ENV}, ["programs"])},
    {"name": "compile_form", "fn": "compile_form", "args": {"path": "path", "env": "env_name", "module": "module", "form": "form", "mode": "mode", "allow_std": "allow_std"},
     "description": "Compile a form to .42f (mode=auto: r.f2.4fd if <mod>/4fd/<form>.4fd exists, else r.f2.per).",
     "schema": _s({"allow_std": ALLOW_STD, "path": PATH, "env": ENV, "module": {"type": "string"}, "form": {"type": "string"},
                   "mode": {"type": "string", "enum": ["auto", "4fd", "per"], "default": "auto"}})},
    {"name": "program", "fn": "program", "args": {"prog_id": "prog_id", "env": "env_name", "lang": "lang", "allow_prod": "allow_prod"},
     "description": "Program profile from the DB: name (gaz_file), run command (zz_file), and every linked 4GL object with its source path (gal_file).",
     "schema": _s({"allow_prod": ALLOW_PROD, "prog_id": {"type": "string"}, "env": ENV, "lang": {"type": "string", "default": "0",
                                                                     "description": "0=繁體 2=简体 1=English"}}, ["prog_id"])},
    {"name": "table", "fn": "table", "args": {"name": "name", "env": "env_name", "lang": "lang", "allow_prod": "allow_prod"},
     "description": "Describe a TIPTOP table: columns, types, nullability, primary key, number of columns in ds.sch, and field descriptions from gaq_file.",
     "schema": _s({"allow_prod": ALLOW_PROD, "name": {"type": "string", "description": "e.g. apa_file"}, "env": ENV,
                   "lang": {"type": "string", "default": "0"}}, ["name"])},
    {"name": "sql", "fn": "sql", "args": {"query": "query", "env": "env_name", "max_rows": "max_rows", "engine": "engine", "allow_prod": "allow_prod"},
     "description": "Run ONE read-only SELECT/WITH query on the env's Oracle schema (ds) via the server's own fglprofile login. engine=auto returns rows as objects (xml) and falls back to sqlplus text output for wide rows or queries over 3900 bytes. The optional read-only DB login TIPTOP_RO_USER/_PASS/_SRC (or ..._<ENV>) is used by the sqlplus engine only.",
     "schema": _s({"allow_prod": ALLOW_PROD, "query": {"type": "string"}, "env": ENV, "max_rows": {"type": "integer", "default": 200},
                   "engine": {"type": "string", "enum": ["auto", "xml", "sqlplus"], "default": "auto"}}, ["query"])},
    {"name": "shell", "fn": "shell", "args": {"command": "command", "env": "env_name", "allow_write": "allow_write", "timeout": "timeout", "allow_prod": "allow_prod"},
     "description": "Run a diagnostic ksh command on the server with the env profile sourced. Commands that modify files are "
                    "refused unless allow_write=true (only when the user asked for it; never on read-only envs).",
     "schema": _s({"allow_prod": ALLOW_PROD, "command": {"type": "string"}, "env": ENV, "allow_write": {"type": "boolean", "default": False},
                   "timeout": {"type": "integer", "default": 120}}, ["command"])},
    {"name": "backups", "fn": "backups", "args": {"path": "path", "env": "env_name"},
     "description": "List local backups taken before each push of a file (newest first).",
     "schema": _s({"path": PATH, "env": ENV}, ["path"])},
    {"name": "restore", "fn": "restore", "args": {"backup_file": "backup_file", "allow_std": "allow_std"},
     "description": "Put a backup back on the server (the current server version is backed up first). Then build again.",
     "schema": _s({"allow_std": ALLOW_STD, "backup_file": {"type": "string"}}, ["backup_file"])},
    {"name": "copy_to_cust", "fn": "copy_to_cust",
     "args": {"std_path": "std_path", "cust_module": "cust_module", "env": "env_name", "overwrite": "overwrite", "reason": "reason"},
     "description": "Copy a standard .4gl/.per/.4fd into the custom module ($CUST, aap -> cap) on the server and in the local mirror. "
                    "For .4gl it fixes the top.global path, cl_setup, and WITH FORM for forms that exist in the custom module. "
                    "Refuses if the custom file exists. Also lists programs whose p_link entry still points at the standard object.",
     "schema": _s({"std_path": {"type": "string", "description": "e.g. aap/4gl/saapt110.4gl"},
                   "cust_module": {"type": "string", "description": "default: aap -> cap, gap -> cgap, lib -> clib"}, "env": ENV,
                   "overwrite": {"type": "boolean", "default": False, "description": "replace an existing customisation; only if the user asked"},
                   "reason": {"type": "string"}}, ["std_path"])},
    {"name": "lint", "fn": "lint", "args": {"path": "path", "env": "env_name", "server": "server", "allow_prod": "allow_prod"},
     "description": "Check a .4gl/.per/.4fd against the site coding standard (tabs, 3-space indent in tagged blocks, { } comments, "
                    "top.global/cl_setup/WITH FORM in $CUST, header note before DATABASE/GLOBALS, NOT NULL/REQUIRED). Checks the local mirror copy if there is one. "
                    "Conventions for edits: append header notes at the last line before DATABASE/GLOBALS, put new FUNCTIONs at the end of the file, and default author to lowercase 'by AI' unless specified.",
     "schema": _s({"allow_prod": ALLOW_PROD, "path": PATH, "env": ENV, "server": {"type": "boolean", "default": False,
                                                       "description": "check the server file instead of the mirror copy"}}, ["path"])},
    {"name": "dict", "fn": "dictionary",
     "args": {"kind": "kind", "target": "target", "env": "env_name", "lang": "lang", "max_rows": "max_rows", "allow_prod": "allow_prod"},
     "description": "TIPTOP setup lookups: reverse_link (programs linking a 4GL object, gal_file), message (ze_file text), "
                    "qry (gab_file lookup windows), module (gao_file), form (gax/gae/gav settings and labels). "
                    "Use program / table for programs and tables.",
     "schema": _s({"allow_prod": ALLOW_PROD, "kind": {"type": "string", "enum": ["reverse_link", "message", "qry", "module", "form"]},
                   "target": {"type": "string", "description": "object / message code / qry id / module / form id; % is a wildcard except for form"},
                   "env": ENV, "lang": {"type": "string", "default": "0", "description": "0=繁體 2=简体 1=English"},
                   "max_rows": {"type": "integer", "default": 200}}, ["kind"])},
    {"name": "compile_schema", "fn": "compile_schema", "args": {"env": "env_name", "db": "db", "table": "table"},
     "description": "Regenerate <db>.sch with r.s2 after table/column changes. The schema is shared by everyone compiling in the env, "
                    "so run it only when the user asked. The old schema is backed up on the server and restored if r.s2 fails.",
     "schema": _s({"env": ENV, "db": {"type": "string", "default": "ds"},
                   "table": {"type": "string", "description": "list this table's columns in the new schema"}})},
    {"name": "rebuild_status", "fn": "rebuild_status", "args": {"env": "env_name", "tail": "tail", "allow_prod": "allow_prod"},
     "description": "Read-only: latest TIPTOP rebuild log ($TOP/tmp/rebuild.*.out) and the end of rebuild.err.",
     "schema": _s({"allow_prod": ALLOW_PROD, "env": ENV, "tail": {"type": "integer", "default": 40}})},
    {"name": "rebuild", "fn": "rebuild",
     "args": {"mode": "mode", "modules": "modules", "shared_libs": "shared_libs", "env": "env_name", "allow_std": "allow_std", "confirm_destructive": "confirm_destructive", "allow_prod": "allow_prod"},
     "description": "Inspect rebuild logs or batch-compile/link modules over the shared SSH session. mode='status' is read-only; 'compile_modules'/'link_modules' compile every source / link every program of the given modules (slow: one r.c2/r.l2 each); 'full_rebuild' runs TIPTOP rebuild c which deletes the modules' .42m/.42f first and is cut off after 10 minutes (requires confirm_destructive=true; only when the user explicitly asked).",
     "schema": _s({"mode": {"type": "string", "enum": ["status", "compile_modules", "link_modules", "full_rebuild"], "default": "status"},
                   "modules": {"type": "array", "items": {"type": "string"}},
                   "shared_libs": {"type": "array", "items": {"type": "string"}},
                   "env": ENV, "allow_std": ALLOW_STD, "allow_prod": ALLOW_PROD,
                   "confirm_destructive": {"type": "boolean", "default": False}})},
]

BY_NAME = {t["name"]: t for t in TOOLS}


def call(tt: Tiptop, name: str, arguments: dict) -> Any:
    spec = BY_NAME.get(name)
    if not spec:
        raise KeyError(f"Unknown tool {name}")
    kwargs = {spec["args"][k]: v for k, v in (arguments or {}).items() if k in spec["args"] and v is not None}
    unknown = set(arguments or {}) - set(spec["args"])
    if unknown:
        raise TypeError(f"Unknown argument(s) for {name}: {', '.join(sorted(unknown))}")
    fn: Callable = getattr(tt, spec["fn"])
    return fn(**kwargs)
