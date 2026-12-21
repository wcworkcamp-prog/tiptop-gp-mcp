#!/usr/bin/env python3
"""TIPTOP GP5.0 dev toolkit entry point.

  python tiptop.py setup                  store the SSH password (DPAPI-encrypted, this Windows user only)
  python tiptop.py setup --from-antigravity   import it from Antigravity's mcp_config.json
  python tiptop.py mcp                    run the MCP server on stdio (used by .mcp.json)
  python tiptop.py tools                  list tools
  python tiptop.py install <all|codex|claude-code|antigravity ...> [--dry-run]
                                          register the MCP server and skill in other AI agents (install --print: JSON only)
  python tiptop.py export [file.zip] [--host=IP] [--hostname=NAME]
                                          portable package without passwords (default dist/), optionally for another AP server
  python tiptop.py <tool> key=value ...   call a tool from the command line, e.g.
      python tiptop.py build path=cap/4gl/saapt110.4gl
      python tiptop.py sql "query=select gaz03 from gaz_file where gaz01='aapt110'"
"""

from __future__ import annotations

import getpass
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tiptop_dev import config, cred  # noqa: E402
from tiptop_dev.config import TiptopError  # noqa: E402


def _coerce(tool: dict, key: str, value: str):
    typ = tool["schema"]["properties"].get(key, {}).get("type")
    if typ == "boolean":
        return value.lower() in ("1", "true", "yes", "y")
    if typ == "integer":
        return int(value)
    if typ == "array":
        return [v for v in value.split(",") if v]
    return value


def main(argv: list[str]) -> int:
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "mcp":
        from tiptop_dev.server import main as serve
        return serve()
    if cmd == "setup":
        if "--from-antigravity" in argv:
            print("Stored:", cred.import_from_antigravity())
        else:
            pw = getpass.getpass(f"SSH password for {config.load().user}@{config.load().host}: ")
            print("Stored:", cred.save_password(pw))
        return 0
    if cmd in ("install", "export"):
        from tiptop_dev import agents
        names = [a for a in argv[1:] if not a.startswith("--")]
        try:
            if cmd == "export":
                print("Exported:", agents.export(names[0] if names else None, **{
                    k: a.split("=", 1)[1] for a in argv[1:] for k in ("host", "hostname") if a.startswith(f"--{k}=")}))
            elif "--print" in argv:
                print(json.dumps({"mcpServers": {agents.NAME: agents.server_def()}}, ensure_ascii=False, indent=2))
            elif not names:
                print("Give a target: all, " + ", ".join(agents.AGENTS), file=sys.stderr)
                return 2
            else:
                print("\n".join(agents.install(names, "--dry-run" in argv)))
        except (TiptopError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        return 0
    from tiptop_dev.ops import Tiptop
    from tiptop_dev.tools import BY_NAME, TOOLS, call
    if cmd == "tools":
        for t in TOOLS:
            print(f"{t['name']:13} {t['description']}")
        return 0
    if cmd not in BY_NAME:
        print(f"Unknown command {cmd}. Try: python tiptop.py tools", file=sys.stderr)
        return 2
    args = {}
    for a in argv[1:]:
        k, _, v = a.partition("=")
        args[k] = _coerce(BY_NAME[cmd], k, v)
    tt = Tiptop(config.load())
    try:
        out = call(tt, cmd, args)
    except TiptopError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        tt.conn.close()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 1 if isinstance(out, dict) and out.get("success") is False else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
