"""Register this toolkit (MCP server + skill) in other AI agents, and export it as a portable zip.

Only the path of this folder is written to the agents' config files; the SSH password never is
(each Windows user runs 'python tiptop.py setup').
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

from . import __version__
from .config import ROOT, TiptopError

NAME = "tiptop"
OLD_NAME = "tiptop-ap"
OLD_SKILL = "tiptop-4gl-dev"
SKILL = "tiptop-4gl"
#          agent dir, MCP config file, skills folder (all under the user's home)
AGENTS = {
    "codex": (".codex", ".codex/config.toml", ".codex/skills"),
    "claude-code": (".claude", ".claude.json", ".claude/skills"),
    "antigravity": (".gemini", ".gemini/config/mcp_config.json", ".gemini/config/skills"),
}
EXPORT = ["tiptop.py", "tiptop.config.json", ".mcp.json", ".gitignore", "CLAUDE.md", "AGENTS.md", "README.md", "INSTALL.md",
          "使用說明.html", ".claude/skills/**/*.md", "tiptop_dev/**/*.py", "tiptop_dev/remote/*.4gl", "tests/*.py", "reference/*.md"]


def server_def() -> dict:
    # APPDATA is where the DPAPI credential lives; some agents do not pass it on to MCP servers.
    env = {"APPDATA": os.environ["APPDATA"]} if os.environ.get("APPDATA") else {}
    return {"command": sys.executable, "args": [str(ROOT / "tiptop.py"), "mcp"], "env": env}


def update_json(text: str, stdio_type: bool) -> str:
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict) or not isinstance(data.setdefault("mcpServers", {}), dict):
        raise TiptopError("unexpected structure (mcpServers is not an object)")
    data["mcpServers"][NAME] = ({"type": "stdio"} if stdio_type else {}) | server_def()
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def update_toml(text: str) -> str:
    """Replace or append only our own tables; every other line stays as it is."""
    keep, skipping = [], False
    for line in text.splitlines():
        m = re.match(r"\s*\[{1,2}\s*([^\]]+?)\s*\]", line)
        if m:
            name = m.group(1).replace('"', "").replace("'", "")
            skipping = name == f"mcp_servers.{NAME}" or name.startswith(f"mcp_servers.{NAME}.")
        if not skipping:
            keep.append(line)
    d, s = server_def(), lambda v: json.dumps(v, ensure_ascii=False)  # a JSON string is a valid TOML basic string
    block = [f"[mcp_servers.{NAME}]", f"command = {s(d['command'])}", f"args = [{', '.join(map(s, d['args']))}]",
             "startup_timeout_sec = 30", "tool_timeout_sec = 660"]
    if d["env"]:
        block += ["", f"[mcp_servers.{NAME}.env]"] + [f"{k} = {s(v)}" for k, v in d["env"].items()]
    base = "\n".join(keep).rstrip()
    new = (base + "\n\n" if base else "") + "\n".join(block) + "\n"
    try:
        import tomllib
    except ImportError:  # Python 3.10
        return new
    try:
        tomllib.loads(new)
    except tomllib.TOMLDecodeError as exc:
        raise TiptopError(f"result would not be valid TOML ({exc})") from exc
    return new


def skill_text() -> str:
    text = (ROOT / ".claude" / "skills" / SKILL / "SKILL.md").read_text(encoding="utf-8")
    note = (f"\n> Toolkit folder: `{ROOT}`. `work/`, `backups/`, `logs/` and `tiptop.py` below are inside it. Tool names are "
            "given without prefix; your agent may show them as `mcp__tiptop__build`, `tiptop/build`, etc.\n")
    head, sep, body = text.partition("\n# ")
    title, nl, rest = body.partition("\n")
    return head + sep + title + nl + note + rest


def _write(path: Path, data: bytes, dry: bool) -> str:
    old = path.read_bytes() if path.is_file() else None
    if old == data:
        return f"unchanged  {path}"
    if dry:
        return f"would write {path}"
    path.parent.mkdir(parents=True, exist_ok=True)
    note = ""
    if old is not None:
        bak = path.with_name(f"{path.name}.bak.{dt.datetime.now():%Y%m%d_%H%M%S}")
        shutil.copy2(path, bak)
        note = f"  (backup: {bak.name})"
    tmp = path.with_name(path.name + ".tiptop_tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return f"written    {path}{note}"


def install(targets: list[str], dry: bool = False, home: Path | None = None) -> list[str]:
    home = home or Path.home()
    if targets == ["all"]:
        targets = [a for a, (d, _, _) in AGENTS.items() if (home / d).is_dir()]
        if not targets:
            raise TiptopError("No supported agent found; name one: " + ", ".join(AGENTS))
    for t in targets:
        if t not in AGENTS:
            raise TiptopError(f"Unknown target '{t}'. Valid: all, {', '.join(AGENTS)}")
    out = []
    for t in targets:
        _, cfg_rel, skills_rel = AGENTS[t]
        cfg = home / cfg_rel
        raw = cfg.read_bytes() if cfg.is_file() else b""
        try:
            text = raw.decode("utf-8-sig").replace("\r\n", "\n")
            new = update_toml(text) if t == "codex" else update_json(text, t == "claude-code")
        except (ValueError, TiptopError) as exc:
            raise TiptopError(f"{cfg} was not changed: {exc}") from exc
        if b"\r\n" in raw:
            new = new.replace("\n", "\r\n")
        out.append(f"[{t}]")
        out.append("  " + _write(cfg, new.encode("utf-8"), dry))
        out.append("  " + _write(home / skills_rel / SKILL / "SKILL.md", skill_text().encode("utf-8"), dry))
        if re.search(rf"mcp_servers\.{OLD_NAME}\b" if t == "codex" else rf'"{OLD_NAME}"\s*:', new):
            out.append(f"  WARNING: the old '{OLD_NAME}' server is still enabled here. Disable it: it writes without conflict checks.")
        old_skill = home / skills_rel / OLD_SKILL
        if old_skill.is_dir():
            out.append(f"  WARNING: old skill {old_skill} tells the agent to use '{OLD_NAME}'. Remove it or move it away.")
    return out


def export(dest: str | None = None, host: str | None = None, hostname: str | None = None) -> Path:
    """host/hostname: write the package for another AP server; this workspace's own config is not changed."""
    if host and not re.fullmatch(r"[A-Za-z0-9.-]+", host) or hostname and not re.fullmatch(r"[A-Za-z0-9.-]+", hostname):
        raise TiptopError("Invalid host or hostname")
    cfg = json.loads((ROOT / "tiptop.config.json").read_text(encoding="utf-8"))
    bad = [n for n, e in cfg["envs"].items() if e.get("writable") and n != "toptest"]
    if bad:
        raise TiptopError(f"Not exported: {', '.join(bad)} is writable in tiptop.config.json")
    path = Path(dest) if dest else ROOT / "dist" / f"tiptop-mcp-{__version__}.zip"
    files = sorted({f for pat in EXPORT for f in ROOT.glob(pat) if f.is_file()})
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            data = f.read_bytes()
            if host and host != cfg["host"]:
                old_host = re.escape(cfg["host"]).encode()
                shown = f"{host} ({hostname})" if hostname and f.suffix != ".json" else host
                data = data.replace(f"@{cfg['host']}".encode(), f"@{host}".encode())  # commands: address only
                if hostname and f.suffix != ".json":
                    # Replace an existing "host (old-hostname)" label cleanly instead of duplicating it.
                    data = re.sub(old_host + rb"(?: \([A-Za-z0-9._-]+-ap\))?", shown.encode(), data)
                else:
                    data = data.replace(cfg["host"].encode(), shown.encode())
                if f.name == "tiptop.config.json" and cfg.get("hostkey"):  # the pinned key belongs to the old server
                    data = data.replace(cfg["hostkey"].encode(), b"")
            z.writestr(zipfile.ZipInfo.from_file(f, "tiptop-mcp/" + f.relative_to(ROOT).as_posix()), data, zipfile.ZIP_DEFLATED)
    return path
