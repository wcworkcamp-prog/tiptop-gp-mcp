"""TIPTOP GP5.0 remote operations: local mirror pull/push with conflict detection, compile/link with
structured errors, automatic link-target discovery, read-only SQL, and guarded shell access."""

from __future__ import annotations

import base64
import datetime as dt
import difflib
import fnmatch
import hashlib
import json
import os
import posixpath
import re
import shlex
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path, PureWindowsPath

from .config import Config, EnvCfg, TiptopError
from .conn import Connection
from .lint import adjust_for_cust, decode_source, lint as lint_source

q = shlex.quote
_ID = re.compile(r"^[A-Za-z0-9_.\-]+$")
_HELPER_SRC = Path(__file__).with_name("remote") / "tq.4gl"
_LIB_MODULES = {"lib", "sub", "qry"}
# c* directories that exist under $TOP; every other c* name is a custom module under $CUST.
_STD_C_DIRS = {"config"}
_MUTATORS = (
    r"(?:rm|rmdir|mkdir|mv|cp|chmod|chown|chgrp|kill|pkill|killall|dd|mkfs\S*|truncate|ln|touch|tee|"
    r"ex|vi|vim|ed|install|unlink|sqlplus|imp|exp|r\.c2|r\.l2|r\.f2\S*|r\.s2?|r\.gf\S*|rebuild\S*|"
    r"fglcomp|fglform|fgllink|fgldbsch|gsform|shutdown|reboot|halt|crontab|passwd|su|sudo|nohup|at)"
)
# A deny-list to catch mistakes, not a sandbox: redirects other than to /dev/null or a file descriptor,
# mutating commands (also when called by path), and in-place edits.
_SHELL_DENY = re.compile(
    rf"(?:^|[\s;&|`(]){_MUTATORS}(?=$|[\s;&|)`])"
    rf"|(?:^|[;&|`(\n]|\bexec|\bxargs(?:\s+-\S+)*)\s*[^\s;&|`(]*/{_MUTATORS}(?=$|[\s;&|)`])"
    r"|\bsed\b[^|;\n]*\s-[a-zA-Z]*i|\bperl\s+-[a-zA-Z]*i|\bunlink\b|\s-(?:delete|fprintf?|fls)\b"
    r"|>(?!>?\s*/dev/null(?=$|[\s;&|)`])|&\s*[\d-])",
)


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _ident(value: str, label: str) -> str:
    value = (value or "").strip()
    if not _ID.match(value):
        raise TiptopError(f"Invalid {label}: {value!r}")
    return value


def _is_crlf(data: bytes | None) -> bool:
    return bool(data) and data.count(b"\r\n") * 2 > data.count(b"\n")


def _normalize(data: bytes, crlf: bool = False) -> bytes:
    """Strip BOM and make line endings uniform in the style the server file already uses
    (many TIPTOP sources are CRLF; converting them would rewrite every line)."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    data = data.replace(b"\r\n", b"\n")
    if data and not data.endswith(b"\n"):
        data += b"\n"
    return data.replace(b"\n", b"\r\n") if crlf else data


_FORBIDDEN_SQL_RE = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|MERGE|UPSERT|REPLACE(?!\s*\()|DROP|ALTER|TRUNCATE|CREATE|"
    r"GRANT|REVOKE|COMMIT|ROLLBACK|SAVEPOINT|LOCK|CALL|EXEC|EXECUTE|BEGIN|DECLARE|"
    r"PRAGMA|SPOOL|HOST|DEFINE|ACCEPT)\b"
    r"|\bFOR\s+UPDATE\b"
    r"|\bINTO\s+OUTFILE\b"
    r"|\b(?:DBMS_|UTL_)[A-Z0-9_$]*",
    re.IGNORECASE,
)


def _strip_sql_comments_and_strings(sql: str) -> tuple[str, str]:
    """Strip SQL comments and return (clean_sql_with_strings, code_only_without_strings)."""
    clean_chars: list[str] = []
    code_chars: list[str] = []
    n = len(sql)
    i = 0
    while i < n:
        ch = sql[i]
        if ch == "'":
            clean_chars.append(ch)
            code_chars.append(ch)
            i += 1
            closed = False
            while i < n:
                c2 = sql[i]
                clean_chars.append(c2)
                if c2 == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        clean_chars.append("'")
                        i += 2
                        continue
                    code_chars.append("'")
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise TiptopError("Unclosed SQL string literal.")
        elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            clean_chars.append(" ")
            code_chars.append(" ")
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            if end == -1:
                raise TiptopError("Unclosed SQL block comment.")
            hint = sql[i + 2:i + 3] == "+"
            clean_chars.append(sql[i:end + 2] if hint else " ")  # keep optimizer hints
            i = end + 2
            code_chars.append(" ")
        else:
            clean_chars.append(ch)
            code_chars.append(ch)
            i += 1
    return "".join(clean_chars), "".join(code_chars)


def _validate_readonly_sql(sql: str) -> str:
    raw = (sql or "").strip()
    if not raw:
        raise TiptopError("SQL query must not be empty.")
    clean_sql, code_only = _strip_sql_comments_and_strings(raw)
    clean_sql = clean_sql.strip().rstrip(";").strip()
    code_only = code_only.strip().rstrip(";").strip()
    if not clean_sql or not code_only:
        raise TiptopError("SQL query must not be empty.")
    if ";" in code_only:
        raise TiptopError("Safety guard: multiple SQL statements or embedded ';' are not allowed.")
    if re.search(r"(?:^|\n)\s*[@!]", code_only):
        raise TiptopError("Safety guard: SQL*Plus script/host directives are not allowed.")
    if not re.match(r"^\s*(?:SELECT|WITH)\b", code_only, re.IGNORECASE):
        raise TiptopError("Safety guard: only read-only SELECT / WITH queries are allowed.")
    m = _FORBIDDEN_SQL_RE.search(code_only)
    if m:
        raise TiptopError(f"Safety guard: forbidden SQL keyword '{m.group(0)}' in read-only query.")
    return clean_sql


def _sqlplus_text(sql: str) -> str:
    """Lay a validated query out so SQL*Plus reads it as one statement: it treats blank lines, a lone '/', lines
    starting with # @ ! and a trailing '-' specially, even inside a string literal."""
    if any("\n" in lit for lit in re.findall(r"'[^']*'", sql)):
        raise TiptopError("sqlplus engine: a string literal may not contain a line break (use chr(10))")
    lines: list[str] = []
    for line in (l.rstrip() for l in sql.replace("\r", "").split("\n")):
        if not line:
            continue
        if lines and (line.lstrip()[0] in "/#@!." or lines[-1].endswith("-")):
            lines[-1] += " " + line
        else:
            lines.append(line)
    if any(len(l.encode("utf-8")) > 2400 for l in lines):
        raise TiptopError("sqlplus engine: a line is longer than 2400 bytes; put line breaks in the query")
    return "\n".join(lines)


def _mentions_env(command: str, env: EnvCfg) -> bool:
    """True if a shell command names the env, or has an absolute path whose wildcards can match its root.
    Catches mistakes and simple variable-built paths; like _SHELL_DENY it is not a sandbox."""
    if env.name.lower() in command.lower() or env.root in command or env.profile in command:
        return True
    root = env.root.strip("/").split("/")
    for tok in re.findall(r"/[^\s;&|()<>\"'`]*", command):
        parts = [re.sub(r"\{.*\}", "*", p) for p in tok.split("/") if p]
        if re.search(r"[*?\[]", "/".join(parts[:len(root)])) and len(parts) >= len(root) \
                and all(fnmatch.fnmatchcase(r, p) for r, p in zip(root, parts)):
            return True
    return False


class Tiptop:
    def __init__(self, cfg: Config, conn: Connection | None = None):
        self.cfg = cfg
        self.conn = conn or Connection(cfg)
        self.index_file = cfg.work_dir / ".index.json"

    # ------------------------------------------------------------------ basics
    def _hdr(self, env: EnvCfg) -> str:
        return f". {q(env.profile)} >/dev/null 2>&1 </dev/null\numask 002\n"

    def _sh(self, env: EnvCfg, body: str, timeout: int | None = None) -> tuple[int, str, str]:
        rc, out, err = self.conn.run(self._hdr(env) + body, timeout)
        return rc, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    def _cap(self, text: str) -> str:
        n = self.cfg.max_output_chars
        return text if len(text) <= n else text[:n] + f"\n... [truncated {len(text) - n} chars]"

    def _require_writable(self, env: EnvCfg, remote: str | None = None, allow_std: bool = False) -> None:
        if not env.writable:
            raise TiptopError(
                f"Env '{env.name}' is read-only. Writes/compiles there are disabled in tiptop.config.json "
                f"(envs.{env.name}.writable). Only the user can enable it."
            )
        if remote and not allow_std and not (remote + "/").startswith(env.root + "/topcust/"):
            raise TiptopError(
                f"{remote} is standard ($TOP) code, which is protected. Customise a copy under $CUST "
                "(copy_to_cust), or pass allow_std=true only if the user explicitly asked to change $TOP."
            )

    def _require_read_allowed(self, env: EnvCfg, allow_prod: bool = False) -> None:
        if env.require_allow_prod and not allow_prod:
            raise TiptopError(f"Reading '{env.name}' needs allow_prod=true, only after the user confirmed it. "
                              "Use toptest otherwise.")

    def _audit(self, **rec) -> None:
        self.cfg.log_dir.mkdir(parents=True, exist_ok=True)
        rec = {"ts": _now(), **rec}
        with (self.cfg.log_dir / "audit.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------- path model
    def resolve(self, spec: str, env_name: str | None = None) -> tuple[EnvCfg, str]:
        """Accepts '/u1/toptest/topcust/cap/4gl/x.4gl', 'cap/4gl/x.4gl', 'topcust/cap/4gl/x.4gl',
        'cust:config/x', 'std:config/top.global',
        or a local mirror path (work/toptest/...). Returns (env, absolute remote path)."""
        env = self.cfg.env(env_name)
        s = (spec or "").strip().strip('"')
        if not s:
            raise TiptopError("Empty path")
        for prefix, area in (("cust:", "topcust/"), ("std:", "tiptop/")):
            if s.startswith(prefix):
                s = area + s[len(prefix):].lstrip("/\\")
        win = PureWindowsPath(s)
        work = PureWindowsPath(str(self.cfg.work_dir))
        try:
            rel = PureWindowsPath(str(Path(s).resolve())).relative_to(work) if (win.drive or s.startswith(("work/", "work\\"))) else None
        except ValueError:
            rel = None
        if rel is not None:
            parts = rel.parts
            if len(parts) < 2:
                raise TiptopError(f"Not a mirrored file: {spec}")
            env = self.cfg.env(parts[0])
            remote = posixpath.join(env.root, *parts[1:])
        elif s.startswith("/"):
            remote = posixpath.normpath(s)
            for e in self.cfg.envs.values():
                if remote.startswith(e.root + "/"):
                    env = e
                    break
            else:
                raise TiptopError(f"{remote} is outside every TIPTOP env root")
        else:
            parts = [p for p in s.replace("\\", "/").split("/") if p]
            if parts[0] in ("topcust", "tiptop"):
                remote = posixpath.join(env.root, *parts)
            elif len(parts) >= 2:
                remote = posixpath.join(env.root, self._area(parts[0]), *parts)
            else:
                raise TiptopError(f"Use '<module>/<subdir>/<file>' or an absolute path, got {spec!r}")
        remote = posixpath.normpath(remote)
        if ".." in remote.split("/") or not remote.startswith(env.root + "/"):
            raise TiptopError(f"Path escapes env root: {remote}")
        return env, remote

    def local_path(self, env: EnvCfg, remote: str) -> Path:
        return self.cfg.work_dir / env.name / Path(*remote[len(env.root) + 1:].split("/"))

    @staticmethod
    def _area(module: str) -> str:
        return "topcust" if module.startswith("c") and module not in _STD_C_DIRS else "tiptop"

    def _module_dir(self, env: EnvCfg, module: str) -> str:
        mod = _ident(module, "module")
        return posixpath.join(env.root, self._area(mod), mod)

    # ------------------------------------------------------------ mirror index
    def _index(self) -> dict:
        if self.index_file.is_file():
            return json.loads(self.index_file.read_text(encoding="utf-8"))
        return {}

    def _save_index(self, idx: dict) -> None:
        self.index_file.parent.mkdir(parents=True, exist_ok=True)
        self.index_file.write_text(json.dumps(idx, indent=1, ensure_ascii=False), encoding="utf-8")

    def _git(self, *args: str) -> subprocess.CompletedProcess | None:
        try:
            return subprocess.run(["git", "-C", str(self.cfg.work_dir), *args], capture_output=True,
                                  text=True, encoding="utf-8", errors="replace")
        except OSError:
            return None

    def _git_commit(self, path: Path, msg: str) -> None:
        wd = self.cfg.work_dir
        if not (wd / ".git").exists():
            wd.mkdir(parents=True, exist_ok=True)
            if not self._git("init", "-q"):
                return
            for k, v in (("core.autocrlf", "false"), ("core.quotepath", "false"),
                         ("user.name", "tiptop-claude"), ("user.email", "tiptop-claude@localhost")):
                self._git("config", k, v)
            (wd / ".gitattributes").write_text("* -text\n", encoding="utf-8")
            (wd / ".gitignore").write_text(".index.json\n", encoding="utf-8")
            self._git("add", ".gitattributes", ".gitignore")
        self._git("add", "--", str(path))
        self._git("commit", "-q", "-m", msg, "--", str(path))

    # --------------------------------------------------------- remote file I/O
    def _fetch(self, env: EnvCfg, remote: str) -> tuple[bytes | None, str | None]:
        body = f"""P={q(remote)}
if [ -f "$P" ]; then
  echo "__MD5__ $(md5sum < "$P" | cut -c1-32)"
  echo __DATA__
  perl -MMIME::Base64 -e 'local $/; print encode_base64(<STDIN>)' < "$P"
else
  echo __MISSING__
fi
"""
        rc, out, err = self._sh(env, body)
        if "__MISSING__" in out:
            return None, None
        if "__DATA__" not in out:
            raise TiptopError(f"Read failed for {remote}: {err.strip() or out.strip()}")
        head, data = out.split("__DATA__", 1)
        md5 = head.split("__MD5__", 1)[1].split()[0]
        content = base64.b64decode(data)
        if _md5(content) != md5:
            raise TiptopError(f"Transfer checksum mismatch for {remote}")
        return content, md5

    def _store(self, env: EnvCfg, remote: str, data: bytes, expect_md5: str) -> str:
        """Atomically write data; refuses if remote md5 != expect_md5 ('NONE' = must not exist)."""
        b64 = base64.encodebytes(data).decode()
        body = f"""P={q(remote)}; EXP={q(expect_md5)}; TMP="$P.claude_tmp.$$"
[ -d "$(dirname "$P")" ] || {{ echo "__NODIR__"; exit 4; }}
if [ -f "$P" ]; then CUR=$(md5sum < "$P" | cut -c1-32); else CUR=NONE; fi
if [ "$CUR" != "$EXP" ]; then echo "__CONFLICT__ $CUR"; exit 9; fi
perl -MMIME::Base64 -e 'local $/; print decode_base64(<STDIN>)' > "$TMP" <<'__B64_END__' || {{ rm -f "$TMP"; exit 3; }}
{b64}__B64_END__
if [ -f "$P" ]; then chmod --reference="$P" "$TMP" 2>/dev/null; else chmod 664 "$TMP"; fi
mv -f "$TMP" "$P" || exit 5
echo "__MD5__ $(md5sum < "$P" | cut -c1-32)"
"""
        rc, out, err = self._sh(env, body)
        if "__CONFLICT__" in out:
            cur = out.split("__CONFLICT__", 1)[1].split()[0]
            raise TiptopError(f"CONFLICT: {remote} changed on the server (md5 now {cur}, expected {expect_md5}).")
        if "__NODIR__" in out:
            raise TiptopError(f"Remote directory does not exist for {remote}")
        if rc != 0 or "__MD5__" not in out:
            raise TiptopError(f"Write failed for {remote} (rc={rc}): {err.strip() or out.strip()}")
        new_md5 = out.split("__MD5__", 1)[1].split()[0]
        if new_md5 != _md5(data):
            raise TiptopError(f"Post-write checksum mismatch for {remote}")
        return new_md5

    def _backup(self, env: EnvCfg, remote: str, data: bytes) -> Path:
        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = self.cfg.backup_dir / env.name / f"{ts}__{remote.strip('/').replace('/', '__')}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return dest

    # ================================================================== tools
    def info(self, env_name=None) -> dict:
        env = self.cfg.env(env_name)
        rc, out, err = self._sh(env, f"""echo "HOST=$(hostname)"
echo "OS=$(cat /etc/redhat-release 2>/dev/null)"
echo "TOP=$TOP"; echo "CUST=$CUST"; echo "ORACLE_SID=$ORACLE_SID"; echo "FGLDIR=$FGLDIR"
echo "FGLPROFILE=$FGLPROFILE"; echo "LANG=$LANG"
echo "FGLCOMP=$(FGLDIR={q(self.cfg.genero_dev)} {q(self.cfg.genero_dev)}/bin/fglcomp -V 2>&1 | head -1)"
""")
        res = {"env": env.name, "writable": env.writable, "server": self.cfg.host}
        for line in out.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                res[k] = v.strip()
        return res

    def list_modules(self, env_name=None, scope: str = "all", allow_prod: bool = False) -> dict:
        env = self.cfg.env(env_name)
        self._require_read_allowed(env, allow_prod)
        areas = {"all": ("CUST", "TOP"), "cust": ("CUST",), "std": ("TOP",)}.get(scope)
        if not areas:
            raise TiptopError("scope must be all, cust or std")
        rc, out, err = self._sh(env, "".join(
            f'cd "${a}" || exit 2\nfor d in */; do [ -d "$d" ] && echo "{a} ${{d%/}}"; done\n' for a in areas) + "exit 0\n")
        if rc != 0:
            raise TiptopError(f"Could not list modules: {err.strip()}")
        rows = [l.split(" ", 1) for l in out.splitlines() if " " in l]
        return {"env": env.name, **{{"CUST": "topcust", "TOP": "tiptop"}[a]: sorted(m for k, m in rows if k == a)
                                    for a in areas}}

    def find(self, query: str, env_name=None, kinds: str = "4gl,per,4fd,42r,42f,42x,global,sch,sql,4ad,4tm",
             limit: int = 80,             allow_prod: bool = False) -> dict:
        env = self.cfg.env(env_name)
        self._require_read_allowed(env, allow_prod)
        qy = _ident(query.replace("*", ""), "query")
        exts = [_ident(k.strip().lstrip("."), "kind") for k in kinds.split(",") if k.strip()]
        names = " -o ".join(f'-name "*{qy}*.{e}"' for e in exts)
        exclude_42m = "" if "42m" in exts else '| grep -v "/42m/" '
        rc, out, err = self._sh(env, f'find "$CUST" "$TOP" -maxdepth 5 \\( {names} \\) -type f 2>/dev/null '
                                     f'{exclude_42m}| sort | head -n {int(limit)}')
        return {"env": env.name, "files": [l for l in out.splitlines() if l.strip()]}

    def grep(self, pattern: str, env_name=None, module: str | None = None, scope: str = "cust",
             ext: str = "4gl", regex: bool = False, ignore_case: bool = False, context: int = 0,
             limit: int = 100, allow_prod: bool = False) -> dict:
        env = self.cfg.env(env_name)
        self._require_read_allowed(env, allow_prod)
        exts = [_ident(e.strip().lstrip("."), "ext") for e in ext.split(",") if e.strip()]
        if module:
            mod = _ident(module, "module")
            bases = f'"$CUST/{mod}" "$TOP/{mod}"'
        else:
            bases = {"cust": '"$CUST"', "std": '"$TOP"', "all": '"$CUST" "$TOP"'}.get(scope)
            if not bases:
                raise TiptopError("scope must be cust, std or all")
        names = " -o ".join(f'-name "*.{e}"' for e in exts)
        flags = ("-E" if regex else "-F") + (" -i" if ignore_case else "") + (f" -C {int(context)}" if context else "")
        rc, out, err = self._sh(env, f"""for d in {bases}; do [ -d "$d" ] || continue
  find "$d" -maxdepth 5 \\( {names} \\) -type f 2>/dev/null | grep -v "/42m/" | xargs grep -n -H {flags} -e {q(pattern)} 2>/dev/null
done | head -n {int(limit) + 1}""", timeout=300)
        lines = out.splitlines()
        return {"env": env.name, "truncated": len(lines) > limit, "matches": lines[:limit]}

    def read(self, path: str, env_name=None, start: int = 1, end: int = 400,
             allow_prod: bool = False) -> dict:
        env, remote = self.resolve(path, env_name)
        self._require_read_allowed(env, allow_prod)
        data, md5 = self._fetch(env, remote)
        if data is None:
            raise TiptopError(f"Not found: {remote}")
        text, enc = decode_source(data)
        lines = text.replace("\r\n", "\n").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        s, e = max(1, int(start)), min(len(lines), int(end) if end else len(lines))
        return {"remote_path": remote, "md5": md5, "encoding": enc, "total_lines": len(lines), "range": [s, e],
                "content": self._cap("\n".join(f"{i}\t{lines[i - 1]}" for i in range(s, e + 1)))}

    def pull(self, path: str, env_name=None, force: bool = False, allow_prod: bool = False) -> dict:
        env, remote = self.resolve(path, env_name)
        self._require_read_allowed(env, allow_prod)
        local = self.local_path(env, remote)
        idx = self._index()
        key = f"{env.name}:{remote}"
        if local.is_file() and key in idx and not force and _md5(local.read_bytes()) != idx[key]["md5"]:
            raise TiptopError(f"Local copy {local} has unpushed edits. Push them, or pull with force=true to discard.")
        data, md5 = self._fetch(env, remote)
        if data is None:
            raise TiptopError(f"Not found: {remote}")
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(data)
        idx[key] = {"md5": md5, "pulled_at": _now()}
        self._save_index(idx)
        self._git_commit(local, f"pull {env.name} {remote} ({md5[:8]})")
        enc = decode_source(data)[1]
        if enc != "utf-8":
            enc = f"NOT utf-8, looks like {enc} (edit carefully; bytes are preserved)"
        return {"env": env.name, "remote_path": remote, "local_path": str(local), "md5": md5,
                "lines": data.count(b"\n"), "encoding": enc, "line_endings": "CRLF" if _is_crlf(data) else "LF"}

    def status(self, env_name: str | None = None, check_remote: bool = False) -> dict:
        idx = self._index()
        rows = []
        for key, meta in idx.items():
            en, remote = key.split(":", 1)
            if env_name and en != env_name:
                continue
            env = self.cfg.env(en)
            local = self.local_path(env, remote)
            row = {"env": en, "remote_path": remote, "local_path": str(local)}
            row["local"] = "missing" if not local.is_file() else (
                "modified" if _md5(local.read_bytes()) != meta["md5"] else "clean")
            if check_remote:
                rc, out, _ = self._sh(env, f'[ -f {q(remote)} ] && md5sum < {q(remote)} | cut -c1-32 || echo NONE')
                row["remote"] = "unchanged" if out.strip() == meta["md5"] else "CHANGED on server"
            rows.append(row)
        return {"files": rows}

    def diff(self, path: str, env_name=None, allow_prod: bool = False) -> dict:
        env, remote = self.resolve(path, env_name)
        self._require_read_allowed(env, allow_prod)
        local = self.local_path(env, remote)
        if not local.is_file():
            raise TiptopError(f"No local copy for {remote}; pull it first")
        data, md5 = self._fetch(env, remote)
        old, enc = decode_source(data or b"")
        new, local_enc = decode_source(_normalize(local.read_bytes()))
        a, b = old.replace("\r\n", "\n").splitlines(keepends=True), new.splitlines(keepends=True)
        d = "".join(difflib.unified_diff(a, b, f"server:{remote}", f"local:{local.name}", n=3))
        res = {"remote_path": remote, "remote_md5": md5, "encoding": enc, "diff": self._cap(d) or "(no differences)"}
        if data is not None and local_enc != enc:
            res["warning"] = f"Encoding differs: server {enc}, local {local_enc}. Pushing would change the file's encoding."
        return res

    def push(self, path: str, env_name=None, force: bool = False, reason: str = "",
             allow_std: bool = False, crlf_if_new: bool = False, remote_backup: bool | None = None) -> dict:
        env, remote = self.resolve(path, env_name)
        self._require_writable(env, remote, allow_std)
        local = self.local_path(env, remote)
        if not local.is_file():
            raise TiptopError(f"No local copy at {local}; pull it first (or write it there for a new file)")
        idx = self._index()
        key = f"{env.name}:{remote}"
        base_md5 = idx.get(key, {}).get("md5")
        cur, cur_md5 = self._fetch(env, remote)
        new = _normalize(local.read_bytes(), crlf=_is_crlf(cur) if cur is not None else crlf_if_new)
        if new != local.read_bytes():
            local.write_bytes(new)  # keep mirror == what the server will hold
        if cur is not None and base_md5 and cur_md5 != base_md5 and not force:
            raise TiptopError(
                f"CONFLICT: {remote} was changed on the server since it was pulled "
                f"(pulled {base_md5[:8]}, now {cur_md5[:8]}). Run tiptop_diff, merge, or push with force=true."
            )
        if cur is not None and not base_md5 and not force:
            raise TiptopError(f"{remote} exists on the server but was never pulled; pull it first.")
        if cur is not None and cur_md5 == _md5(new):
            return {"remote_path": remote, "changed": False, "md5": cur_md5}
        backup = self._backup(env, remote, cur) if cur is not None else None
        extra = {}
        if cur is not None and (self.cfg.remote_backup_default if remote_backup is None else remote_backup):
            extra = self._remote_backup(env, remote)
        new_md5 = self._store(env, remote, new, cur_md5 or "NONE")
        idx[key] = {"md5": new_md5, "pulled_at": idx.get(key, {}).get("pulled_at"), "pushed_at": _now()}
        self._save_index(idx)
        self._git_commit(local, f"push {env.name} {remote} ({new_md5[:8]}) {reason}".strip())
        self._audit(op="push", env=env.name, path=remote, before=cur_md5, after=new_md5,
                    backup=str(backup) if backup else None, reason=reason, **extra)
        return {"remote_path": remote, "changed": True, "md5": new_md5, "previous_md5": cur_md5,
                "backup": str(backup) if backup else None, **extra}

    def _remote_backup(self, env: EnvCfg, remote: str) -> dict:
        """Keep the day's first version next to the file as <name>_YYMMDD (x.4gl -> x_YYMMDD). The local backup
        is already taken, so a failure here is reported but does not stop the push."""
        dst = f"{remote.removesuffix('.4gl')}_{dt.datetime.now():%y%m%d}"
        rc, out, err = self._sh(env, f"""if [ -e {q(dst)} ]; then echo __EXISTS__; exit 0; fi
cp -p {q(remote)} {q(dst)} && cmp -s {q(remote)} {q(dst)} && echo __COPIED__
""")
        if "__COPIED__" in out:
            return {"remote_backup": dst}
        if "__EXISTS__" in out:
            return {"remote_backup": dst, "remote_backup_note": "already existed today; kept unchanged"}
        return {"remote_backup_error": f"could not create {dst}: {err.strip()[:300]}"}

    def patch(self, path: str, old: str, new: str, env_name=None, replace_all: bool = False,
              allow_std: bool = False, remote_backup: bool | None = None) -> dict:
        """Edit the local mirror (pulling first if needed) then push."""
        env, remote = self.resolve(path, env_name)
        self._require_writable(env, remote, allow_std)
        local = self.local_path(env, remote)
        if not local.is_file():
            self.pull(remote, env.name, allow_prod=True)  # writable was checked above
        raw = local.read_bytes()
        try:  # match on LF text so a multi-line 'old' also works in CRLF sources
            text = raw.decode("utf-8").replace("\r\n", "\n")
        except UnicodeDecodeError as exc:
            raise TiptopError(f"{remote} is not UTF-8 ({exc}); refusing to patch it as text") from exc
        old_n, new_n = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
        n = text.count(old_n)
        if n == 0:
            raise TiptopError("old text not found in the file")
        if n > 1 and not replace_all:
            raise TiptopError(f"old text matches {n} times; add context or set replace_all=true")
        text = text.replace(old_n, new_n, -1 if replace_all else 1)
        local.write_bytes(_normalize(text.encode("utf-8"), crlf=_is_crlf(raw)))
        res = self.push(remote, env.name, reason="patch", allow_std=allow_std, remote_backup=remote_backup)
        res["replacements"] = n if replace_all else 1
        return res

    def backups(self, path: str, env_name=None) -> dict:
        env, remote = self.resolve(path, env_name)
        suffix = "__" + remote.strip("/").replace("/", "__")
        d = self.cfg.backup_dir / env.name
        files = sorted((str(p) for p in d.glob(f"*{suffix}")), reverse=True) if d.is_dir() else []
        return {"remote_path": remote, "backups": files}

    def restore(self, backup_file: str, env_name=None, allow_std: bool = False) -> dict:
        b = Path(backup_file)
        if not b.is_file() or self.cfg.backup_dir.resolve() not in b.resolve().parents:
            raise TiptopError("backup_file must be a file inside the backups folder (see tiptop_backups)")
        env = self.cfg.env(b.parent.name)
        remote = "/" + b.name.split("__", 1)[1].replace("__", "/")
        env, remote = self.resolve(remote, env.name)
        self._require_writable(env, remote, allow_std)
        local = self.local_path(env, remote)
        self.pull(remote, env.name, force=True, allow_prod=True)
        local.write_bytes(b.read_bytes())
        res = self.push(remote, env.name, reason=f"restore {b.name}", allow_std=allow_std)
        res["restored_from"] = str(b)
        return res

    # --------------------------------------------------------- compile & link
    def _split_target(self, path: str | None, module: str | None, prog: str | None, env_name):
        if path:
            env, remote = self.resolve(path, env_name)
            parts = remote.split("/")
            if len(parts) < 4 or parts[-2] != "4gl" or not parts[-1].endswith(".4gl"):
                raise TiptopError("compile expects a <module>/4gl/<prog>.4gl file")
            return env, parts[-3], parts[-1][:-4]
        if not (module and prog):
            raise TiptopError("Give path, or module + prog")
        return self.cfg.env(env_name), _ident(module, "module"), _ident(prog.removesuffix(".4gl"), "prog")

    def compile(self, path: str | None = None, env_name=None, module: str | None = None,
                prog: str | None = None, allow_std: bool = False) -> dict:
        env, mod, prg = self._split_target(path, module, prog, env_name)
        mdir = self._module_dir(env, mod)
        self._require_writable(env, mdir, allow_std)
        body = f"""cd {q(mdir + '/4gl')} || {{ echo "__NODIR__"; exit 2; }}
T0=$(perl -e 'print time'); OUT=/tmp/claude_rc2.$$
r.c2 {q(prg)} </dev/null >$OUT 2>&1; RC=$?
echo "__RC__ $RC"; grep -v '^|' $OUT | grep -v '^ *$' | head -n 15; rm -f $OUT
E=../42m/{mod}_{prg}.err; M=../42m/{mod}_{prg}.42m
if [ -s "$E" ]; then
  echo "__ERRS__"
  awk '{{ if (substr($0,1,1)=="|") {{ if (!shown) {{ print "S\\t" n "\\t" last; shown=1 }}; print "E\\t" n "\\t" $0 }} else {{ n++; last=$0; shown=0 }} }}' "$E" | head -n 400
fi
if [ -f "$M" ] && [ $(perl -e 'print ((stat shift)[9])' "$M") -ge $T0 ]; then echo "__BUILT__ $(ls -l "$M")"; fi
"""
        rc, out, err = self._sh(env, body)
        if "__NODIR__" in out:
            raise TiptopError(f"No such directory {mdir}/4gl")
        errors: list[dict] = []
        if "__ERRS__" in out:
            cur = None
            for line in out.split("__ERRS__", 1)[1].splitlines():
                parts = line.split("\t", 2)
                if len(parts) < 3:
                    continue
                kind, n, txt = parts
                if kind == "S":
                    cur = {"line": int(n), "source": txt.rstrip(), "message": "", "code": None}
                    errors.append(cur)
                elif kind == "E" and cur is not None:
                    body_txt = txt[1:].strip()
                    m = re.search(r"See error number\s+(-?\d+)", body_txt)
                    if m:
                        cur["code"] = int(m.group(1))
                    elif body_txt and not re.fullmatch(r"[\s_^~]*", body_txt):
                        cur["message"] = (cur["message"] + " " + body_txt).strip()
        built = "__BUILT__" in out
        summary = out.split("__RC__", 1)[-1].split("__ERRS__")[0].split("__BUILT__")[0].strip()
        # fglcomp -M prints "file:line:col:line2:col2:error:(code) msg" - take columns from it
        for m in re.finditer(r":(\d+):(\d+):\d+:\d+:(error|warning):\((-?\d+)\)\s*(.*)", summary):
            ln, col, kind, code = int(m.group(1)), int(m.group(2)), m.group(3), int(m.group(4))
            hit = next((e for e in errors if e["line"] == ln and "column" not in e), None)
            if hit:
                hit["column"], hit["severity"] = col, kind
            elif kind == "warning":
                errors_warn = {"line": ln, "column": col, "severity": "warning", "code": code, "message": m.group(5)}
                errors.append(errors_warn)
        summary = "rc=" + summary
        res = {"success": built and not errors, "env": env.name, "module": mod, "program": prg,
               "source": f"{mdir}/4gl/{prg}.4gl", "errors": errors, "output": self._cap(summary)}
        if built:
            res["artifact"] = out.split("__BUILT__", 1)[1].strip().splitlines()[0]
        self._audit(op="compile", env=env.name, module=mod, program=prg, success=res["success"],
                    errors=len(errors))
        return res

    def link_targets(self, module: str, obj: str, env_name=None) -> list[str]:
        """Program IDs whose link list (gal_file) contains <module>/<obj>."""
        mod = _ident(module, "module")
        if mod in _LIB_MODULES:
            return [mod]
        rows = self.sql(f"select distinct gal01 from gal_file where gal03 = '{_ident(obj, 'object')}' "
                        f"and upper(gal02) = '{mod.upper()}' order by gal01", env_name, 200, engine="xml", allow_prod=True)["rows"]
        return [r["gal01"] for r in rows if r.get("gal01")]

    def link(self, programs: list[str], env_name=None) -> dict:
        env = self.cfg.env(env_name)
        self._require_writable(env)
        progs = [_ident(p.removesuffix(".42r"), "program") for p in programs]
        if not progs:
            raise TiptopError("No programs to link")
        # r.l2 lib|sub|qry prints no "successfully", so look at the .42x library it should have written.
        lib_check = """X="$TOP/%s/42m/%s.42x"
if [ ! -s "$X" ]; then echo __NO42X__; elif [ $(perl -e 'print ((stat shift)[9])' "$X") -lt $T0 ]; then echo __OLD42X__; fi
"""
        body = "".join(f"""cd "$TOP"; T0=$(perl -e 'print time'); r.l2 {q(p)} </dev/null >/tmp/claude_rl2.$$ 2>&1; echo "__LINK__ {p} $?"
tail -n 12 /tmp/claude_rl2.$$; rm -f /tmp/claude_rl2.$$
""" + (lib_check % (p, p) if p in _LIB_MODULES else "") for p in progs)
        rc, out, err = self._sh(env, body, timeout=max(180, 60 * len(progs)))
        results = []
        for chunk in out.split("__LINK__ ")[1:]:
            head, _, text = chunk.partition("\n")
            name, code = (head.split() + ["?"])[:2]
            ok = code == "0" and ("successfully" in text or name in _LIB_MODULES) and \
                "Fail" not in text and "No Such Program" not in text and "__NO42X__" not in text
            item = {"program": name, "success": ok, "output": re.sub(r"__\w+42X__\n?", "", text).strip()[-1500:]}
            if "__NO42X__" in text:
                item["error"] = f"$TOP/{name}/42m/{name}.42x is missing or empty after r.l2"
            elif "__OLD42X__" in text:
                item["warning"] = f"$TOP/{name}/42m/{name}.42x was not rewritten by this r.l2; check the output"
            results.append(item)
        self._audit(op="link", env=env.name, programs=progs, success=all(r["success"] for r in results))
        return {"env": env.name, "success": bool(results) and all(r["success"] for r in results),
                "results": results}

    def build(self, path: str, env_name=None, link: str = "auto", max_auto_links: int = 20,
              allow_std: bool = False, remote_backup: bool | None = None) -> dict:
        """push (if the mirror copy changed) -> compile -> link the programs that use this module."""
        env, remote = self.resolve(path, env_name)
        res: dict = {"remote_path": remote}
        local = self.local_path(env, remote)
        if local.is_file():
            res["push"] = self.push(remote, env.name, reason="build", allow_std=allow_std,
                                    remote_backup=remote_backup)
        env2, mod, prg = self._split_target(remote, None, None, env.name)
        res["compile"] = self.compile(remote, env.name, allow_std=allow_std)
        if not res["compile"]["success"]:
            res["success"] = False
            return res
        if link == "none":
            res["success"] = True
            return res
        targets = self.link_targets(mod, prg, env.name) if link == "auto" else \
            [p.strip() for p in link.split(",") if p.strip()]
        if not targets:
            res["link"] = {"skipped": f"No program in gal_file links {mod.upper()}/{prg}; give link='<prog_id>'"}
            res["success"] = True
            return res
        if link == "auto" and len(targets) > max_auto_links:
            res["link"] = {"skipped": f"{len(targets)} programs link {prg}; pass link='a,b,c' explicitly",
                           "candidates": targets}
            res["success"] = True
            return res
        res["link"] = self.link(targets, env.name)
        res["success"] = res["link"]["success"]
        return res

    def compile_form(self, path: str | None = None, env_name=None, module: str | None = None,
                     form: str | None = None, mode: str = "auto", allow_std: bool = False) -> dict:
        if mode not in ("auto", "4fd", "per"):
            raise TiptopError("mode must be auto, 4fd or per")
        if path:
            env, remote = self.resolve(path, env_name)
            parts = remote.split("/")
            mod, form = parts[-3], parts[-1].rsplit(".", 1)[0]
        else:
            env, mod = self.cfg.env(env_name), _ident(module or "", "module")
        frm = _ident((form or "").removesuffix(".4fd").removesuffix(".per"), "form")
        mdir = self._module_dir(env, mod)
        self._require_writable(env, mdir, allow_std)
        body = f"""D={q(mdir)}; F={q(frm)}; MODE={q(mode)}; T0=$(perl -e 'print time')
if [ "$MODE" = "auto" ]; then
  if [ -s "$D/4fd/$F.4fd" ]; then MODE=4fd
  elif [ -s "$D/per/$F.per" ]; then MODE=per
  else echo "__NOFORM__"; exit 2; fi
fi
if [ "$MODE" = "4fd" ]; then cd "$D/4fd" && r.f2.4fd "$F" </dev/null >/tmp/claude_rf.$$ 2>&1; RC=$?
else cd "$D/per" && r.f2.per "$F" </dev/null >/tmp/claude_rf.$$ 2>&1; RC=$?
fi
echo "__RC__ $MODE $RC"; tail -n 30 /tmp/claude_rf.$$; rm -f /tmp/claude_rf.$$
for E in "$D/42f/$F.err" "$D/per/$F.err" "$D/4fd/$F.err"; do
  if [ -s "$E" ] && [ $(perl -e 'print ((stat shift)[9])' "$E") -ge $T0 ]; then echo "__ERRFILE__ $E"; cat "$E" | head -n 3000; fi
done
G="$D/42f/$F.42f"; if [ -f "$G" ] && [ $(perl -e 'print ((stat shift)[9])' "$G") -ge $T0 ]; then echo "__BUILT__ $(ls -l "$G")"; fi
"""
        rc, out, err = self._sh(env, body)
        if "__NOFORM__" in out:
            raise TiptopError(f"Neither {mdir}/4fd/{frm}.4fd nor {mdir}/per/{frm}.per exists")
        from .errparse import parse_err
        errors = []
        if "__ERRFILE__" in out:
            errtxt = out.split("__ERRFILE__", 1)[1].split("\n", 1)[1].split("__BUILT__")[0]
            errors = parse_err(errtxt)
        built = "__BUILT__" in out
        res = {"success": built and not errors, "env": env.name, "module": mod, "form": frm, "errors": errors,
               "output": self._cap(out.split("__ERRFILE__")[0].split("__BUILT__")[0].replace("__RC__", "rc:").strip())}
        if "rc: 4fd" in res["output"]:
            res["note"] = "r.f2.4fd (gsform) regenerates both ../42f/<form>.42f and ../per/<form>.per"
        self._audit(op="compile_form", env=env.name, module=mod, form=frm, success=res["success"])
        return res

    # ------------------------------------------------------------------- data
    def _run_sqlplus(self, env: EnvCfg, wrapped_sql: str, prefer_ro: bool = True) -> str:
        # Credentials go in through stdin, never on the command line; -R 3 disables HOST, SPOOL and scripts.
        env_upper = env.name.upper()
        ro_user = os.environ.get(f"TIPTOP_RO_USER_{env_upper}") or os.environ.get("TIPTOP_RO_USER", "")
        ro_pass = os.environ.get(f"TIPTOP_RO_PASS_{env_upper}") or os.environ.get("TIPTOP_RO_PASS", "")
        ro_src = os.environ.get(f"TIPTOP_RO_SRC_{env_upper}") or os.environ.get("TIPTOP_RO_SRC", "")
        ro_override = ""
        if prefer_ro and ro_user and ro_pass:
            ro_override = (
                f"DB_USER={q(ro_user)}\nDB_PASS={q(ro_pass)}\n"
                + (f"DB_SRC={q(ro_src)}\n" if ro_src else "")
            )
        body = f"""DB_USER=$(grep -E '^[[:space:]]*dbi\\.database\\.ds\\.username[[:space:]]*=' "$FGLPROFILE" 2>/dev/null | head -n1 | awk -F= '{{v=$2; sub(/#.*/,"",v); gsub(/[" \\t\\r]/,"",v); print v}}')
DB_PASS=$(grep -E '^[[:space:]]*dbi\\.database\\.ds\\.password[[:space:]]*=' "$FGLPROFILE" 2>/dev/null | head -n1 | awk -F= '{{v=$2; sub(/#.*/,"",v); gsub(/[" \\t\\r]/,"",v); print v}}')
DB_SRC=$(grep -E '^[[:space:]]*dbi\\.database\\.ds\\.source[[:space:]]*=' "$FGLPROFILE" 2>/dev/null | head -n1 | awk -F= '{{v=$2; sub(/#.*/,"",v); gsub(/[" \\t\\r]/,"",v); print v}}')
{ro_override}DB_USER=${{DB_USER:-ds}}
DB_PASS=${{DB_PASS:-ds}}
DB_SRC=${{DB_SRC:-$ORACLE_SID}}
{{ cat <<__CONN_EOF__
SET DEFINE OFF SQLBLANKLINES ON PAGESIZE 50000 FEEDBACK OFF LINESIZE 32767 TRIMSPOOL ON LONG 1000000 COLSEP ' | ' HEADING ON
WHENEVER SQLERROR EXIT 1
CONNECT ${{DB_USER}}/${{DB_PASS}}@${{DB_SRC}}
__CONN_EOF__
cat <<'__SQL_EOF__'
{_sqlplus_text(wrapped_sql)};
EXIT;
__SQL_EOF__
}} | sqlplus -S -R 3 /nolog
"""
        rc, out, err = self._sh(env, body, timeout=120)
        # A failed CONNECT does not trigger WHENEVER SQLERROR, so also look for SP2-/ORA- error lines.
        if rc != 0 or re.search(r"(?m)^SP2-\d+", out) or re.search(r"(?m)^ERROR:\s*\nORA-\d+", out):
            raise TiptopError(f"SQL error (sqlplus, rc={rc}): {(out + err).strip()[:1500]}")
        return self._cap(out.strip())

    def _sql_xml(self, env: EnvCfg, wrapped: str, max_rows: int) -> dict:
        src = _HELPER_SRC.read_bytes()
        ver = _md5(src)
        h = self.cfg.remote_helper_dir
        body = f"""mkdir -p {q(h)} && cd {q(h)} || exit 2
if [ "$(cat tq.ver 2>/dev/null)" != "{ver}" ] || [ ! -f tq.42m ]; then
  perl -MMIME::Base64 -e 'local $/; print decode_base64(<STDIN>)' > tq.4gl <<'__B64_END__'
{base64.encodebytes(src).decode()}__B64_END__
  rm -f tq.42m tq.err; (FGLDIR={q(self.cfg.genero_dev)}; export FGLDIR; fglcomp tq.4gl) >/dev/null 2>&1
  [ -f tq.42m ] || {{ echo "__TQ_ERROR__ helper compile failed"; cat tq.err; exit 3; }}
  echo "{ver}" > tq.ver
fi
fglrun tq.42m {q(wrapped)} 2>&1
"""
        rc, out, err = self._sh(env, body)
        if "__TQ_ERROR__" in out:
            raise TiptopError("SQL error: " + out.split("__TQ_ERROR__", 1)[1].strip()[:1500])
        if "__TQ_END__" not in out:
            raise TiptopError(f"SQL helper failed: {(out + err).strip()[:1500]}")
        rows = []
        for chunk in out.split("__TQ_END__")[0].split("__TQ_ROW__")[1:]:
            try:
                el = ET.fromstring(chunk.strip())
            except ET.ParseError as exc:
                raise TiptopError(f"XML_ROW_OVERFLOW: XML row truncated or invalid (>4000 bytes or control char): {exc}") from exc
            rows.append({c.tag.lower(): (c.text or "") for c in el})
        trunc = len(rows) > max_rows
        return {"env": env.name, "engine": "xml", "row_count": min(len(rows), max_rows),
                "truncated": trunc, "rows": rows[:max_rows]}

    def sql(self, query: str, env_name=None, max_rows: int = 200, engine: str = "auto",
            allow_prod: bool = False) -> dict:
        env = self.cfg.env(env_name)
        self._require_read_allowed(env, allow_prod)
        if engine not in ("auto", "xml", "sqlplus"):
            raise TiptopError("engine must be auto, xml or sqlplus")
        sq = _validate_readonly_sql(query)
        lim = max(1, min(int(max_rows), 5000))
        wrapped = f"SELECT * FROM (\n{sq}\n) WHERE ROWNUM <= {lim + 1}"
        if engine == "sqlplus":
            text = self._run_sqlplus(env, wrapped, prefer_ro=True)
            return {"env": env.name, "engine": "sqlplus", "max_rows": lim, "result": text}
        too_long = len(wrapped.encode("utf-8")) > 3900
        if too_long:
            if engine == "xml":
                raise TiptopError("Query too long for xml engine (max ~3900 bytes); use engine='sqlplus' or 'auto'")
            text = self._run_sqlplus(env, wrapped, prefer_ro=True)
            return {"env": env.name, "engine": "sqlplus", "max_rows": lim,
                    "fallback_reason": "query exceeds 3900 bytes (tq.4gl VARCHAR(4000) limit)", "result": text}
        try:
            return self._sql_xml(env, wrapped, lim)
        except TiptopError as exc:
            msg = str(exc)
            is_wide_or_xml = any(k in msg for k in (
                "XML_ROW_OVERFLOW", "ORA-19011", "ORA-06502", "ORA-22835", "-4334", "buffer too small",
            ))
            if engine == "auto" and is_wide_or_xml:
                text = self._run_sqlplus(env, wrapped, prefer_ro=True)
                return {"env": env.name, "engine": "sqlplus", "max_rows": lim,
                        "fallback_reason": msg[:300], "result": text}
            raise

    def table(self, name: str, env_name=None, lang: str = "0", allow_prod: bool = False) -> dict:
        env = self.cfg.env(env_name)
        self._require_read_allowed(env, allow_prod)
        t = _ident(name, "table").lower()
        lg = _ident(lang, "lang")
        cols = self.sql(
            "select c.column_id, lower(c.column_name) col, c.data_type, c.data_length, c.data_precision, "
            "c.data_scale, c.nullable, (select max(g.gaq03) from gaq_file g where g.gaq01 = lower(c.column_name) "
            f"and g.gaq02 = '{lg}') descr from user_tab_columns c where c.table_name = upper('{t}') "
            "order by c.column_id", env_name, 1000, engine="xml", allow_prod=allow_prod)["rows"]
        if not cols:
            raise TiptopError(f"Table {t} not found in schema ds")
        pk = self.sql("select lower(cc.column_name) col from user_constraints k, user_cons_columns cc "
                      f"where k.table_name = upper('{t}') and k.constraint_type = 'P' "
                      "and cc.constraint_name = k.constraint_name order by cc.position", env_name,
                      engine="xml", allow_prod=allow_prod)["rows"]
        try:
            tdesc = self.sql(f"select gat03 from gat_file where gat01 = '{t}' and gat02 = '{lg}'", env_name,
                             engine="xml", allow_prod=allow_prod)["rows"]
        except TiptopError:
            tdesc = []
        _, sch_out, _ = self._sh(env, f'grep -c "^{t}\\^" "$FGLDBPATH/ds.sch" 2>/dev/null || echo 0')
        try:
            sch_count = int(sch_out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            sch_count = None
        return {"table": t, "description": tdesc[0].get("gat03") if tdesc else None,
                "primary_key": [r["col"] for r in pk],
                "ds_sch_columns": sch_count,
                "columns": [{"name": c["col"], "type": c["data_type"], "length": c.get("data_length"),
                             "precision": c.get("data_precision") or None, "scale": c.get("data_scale") or None,
                             "nullable": c.get("nullable") == "Y", "desc": c.get("descr") or None} for c in cols]}

    def program(self, prog_id: str, env_name=None, lang: str = "0", allow_prod: bool = False) -> dict:
        env = self.cfg.env(env_name)
        p = _ident(prog_id, "program").lower()
        names = self.sql(f"select gaz03, gaz05 from gaz_file where gaz01 = '{p}' and gaz02 = '{_ident(lang, 'lang')}'",
                         env.name, engine="xml", allow_prod=allow_prod)["rows"]
        zz = self.sql(f"select zz08 from zz_file where zz01 = '{p}'", env.name, engine="xml", allow_prod=allow_prod)["rows"]
        gal = self.sql(f"select lower(gal02) m, gal03 o from gal_file where gal01 = '{p}' order by gal02, gal03",
                       env.name, 500, engine="xml", allow_prod=allow_prod)["rows"]
        objs = []
        for r in gal:
            mod = r["m"]
            src = posixpath.join(env.root, self._area(mod), mod, "4gl", r["o"] + ".4gl")
            objs.append({"module": mod, "object": r["o"], "source": src})
        return {"env": env.name, "program": p, "name": names[0]["gaz03"] if names else None,
                "run_command": zz[0].get("zz08") if zz else None, "link_objects": objs}

    def shell(self, command: str, env_name=None, allow_write: bool = False, timeout: int = 120,
              allow_prod: bool = False) -> dict:
        env = self.cfg.env(env_name)
        self._require_read_allowed(env, allow_prod)
        for e in self.cfg.envs.values():
            if not allow_prod and e.require_allow_prod and _mentions_env(command, e):
                raise TiptopError(f"Command refers to '{e.name}'; that needs allow_prod=true, only after the user confirmed it.")
        if not allow_write and _SHELL_DENY.search(command):
            raise TiptopError("Command looks like it modifies something; tiptop_shell is read-only by default. "
                              "Use the dedicated tools (push/compile/link), or pass allow_write=true if the user asked.")
        if allow_write:
            self._require_writable(env)
            for e in self.cfg.envs.values():
                if not e.writable and re.search(rf"{re.escape(e.root)}(?![\w.-])|{re.escape(e.profile)}", command):
                    raise TiptopError(f"allow_write=true commands may not touch read-only env '{e.name}'")
            self._audit(op="shell_write", env=env.name, command=command)
        rc, out, err = self._sh(env, command, timeout=timeout)
        return {"env": env.name, "exit_code": rc, "stdout": self._cap(out), "stderr": self._cap(err)}

    # ---------------------------------------------------------- customisation
    def copy_to_cust(self, std_path: str, cust_module: str | None = None, env_name=None,
                     overwrite: bool = False, reason: str = "") -> dict:
        """Copy a standard .4gl/.per/.4fd into $CUST through the local mirror and push()."""
        env, src = self.resolve(std_path, env_name)
        parts = src[len(env.root) + 1:].split("/")
        if len(parts) != 4 or parts[0] != "tiptop" or (
                parts[2] not in ("4gl", "per", "4fd") and not parts[3].endswith(".global")):
            raise TiptopError("std_path must be a standard file: <module>/{4gl,per,4fd}/<file> or <module>/<dir>/<file>.global, e.g. aap/4gl/saapt110.4gl")
        _, std, sub, fname = parts
        mod = _ident(cust_module or ("c" + std[1:] if std.startswith("a") else "c" + std), "cust_module").lower()
        if self._area(mod) != "topcust":
            raise TiptopError(f"'{mod}' is not a custom (c*) module")
        mdir = self._module_dir(env, mod)
        dst = f"{mdir}/{sub}/{fname}"
        self._require_writable(env, dst)
        data, src_md5 = self._fetch(env, src)
        if data is None:
            raise TiptopError(f"Not found: {src}")
        cur, _ = self._fetch(env, dst)
        if cur is not None and not overwrite:
            raise TiptopError(f"{dst} already exists. Pull and edit that one; overwrite=true would replace the "
                              "existing customisation with a fresh standard copy (backed up first).")
        local = self.local_path(env, dst)
        meta = self._index().get(f"{env.name}:{dst}")
        if local.is_file() and (not meta or _md5(local.read_bytes()) != meta["md5"]):
            raise TiptopError(f"Local copy {local} has unpushed edits; push or remove it first.")
        rc, out, err = self._sh(env, f"""[ -d {q(mdir)} ] || {{ echo __NOMOD__; exit 2; }}
mkdir -p {q(mdir + '/' + sub)} || exit 3
for f in {q(mdir)}/42f/*.42f {q(mdir)}/4fd/*.4fd {q(mdir)}/per/*.per; do [ -f "$f" ] && echo "__F__ ${{f##*/}}"; done
exit 0
""")
        if "__NOMOD__" in out:
            raise TiptopError(f"Custom module directory {mdir} does not exist; pass cust_module")
        if rc != 0:
            raise TiptopError(f"Could not prepare {mdir}/{sub}: {err.strip()}")
        forms = {l.split(None, 1)[1].rsplit(".", 1)[0] for l in out.splitlines() if l.startswith("__F__ ")}
        if cur is not None:
            self.pull(dst, env.name, allow_prod=True)  # baseline for the conflict check and git history
        new, done, notes = data, [], []
        if sub == "4gl":
            new, done, notes = adjust_for_cust(data, std, mod, forms)
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(data)
        self._git_commit(local, f"standard copy {env.name} {src} ({src_md5[:8]})")
        local.write_bytes(new)
        try:
            pushed = self.push(dst, env.name, reason=reason or f"copy_to_cust from {src}", crlf_if_new=_is_crlf(data))
        except TiptopError:
            if cur is None:
                local.unlink()
            else:
                local.write_bytes(cur)
            raise
        res = {"source": src, "destination": dst, "local_path": str(local), "overwrote": cur is not None,
               "adjustments": done, "notes": notes, "push": pushed}
        if sub == "4gl":
            obj = fname.rsplit(".", 1)[0]
            try:
                res["still_linked_to_standard"] = self.link_targets(std, obj, env.name)
                res["next"] = (f"Programs in still_linked_to_standard link {std.upper()}/{obj}. They only use this copy "
                               f"after the user changes the module to {mod.upper()} in p_link (gal_file).")
            except TiptopError as exc:
                res["notes"].append(f"link list not checked: {exc}")
        return res

    def lint(self, path: str, env_name=None, server: bool = False, allow_prod: bool = False) -> dict:
        """Check the local mirror copy if there is one (so edits are checked before push), else the server file."""
        env, remote = self.resolve(path, env_name)
        if not remote.endswith((".4gl", ".per", ".4fd")):
            raise TiptopError("lint checks .4gl, .per and .4fd files")
        local = self.local_path(env, remote)
        use_local = local.is_file() and not server
        if not use_local:
            self._require_read_allowed(env, allow_prod)
        data = local.read_bytes() if use_local else self._fetch(env, remote)[0]
        if data is None:
            raise TiptopError(f"Not found: {remote}")
        return {"remote_path": remote, "checked": str(local) if use_local else "server", **lint_source(data, remote)}

    def dictionary(self, kind: str, target: str = "", env_name=None, lang: str = "0", max_rows: int = 200,
                   allow_prod: bool = False) -> dict:
        self._require_read_allowed(self.cfg.env(env_name), allow_prod)
        t = (target or "").strip().replace("*", "%")
        if not re.fullmatch(r"[A-Za-z0-9_.%\-]*", t) or (not t and kind != "module"):
            raise TiptopError(f"Invalid target: {target!r}")
        lg = _ident(lang, "lang")
        low = t.lower()
        obj = low.removesuffix(".4gl").removesuffix(".42m")
        queries = {
            "reverse_link": {"programs": "select g.gal01 program, g.gal02 module, g.gal03 object, g.gal04 active, "
                                         "z.zz08 run_command from gal_file g left join zz_file z on z.zz01 = g.gal01 "
                                         f"where g.gal03 {'like' if '%' in obj else '='} '{obj}' order by g.gal01"},
            "message": {"messages": "select ze01 code, ze03 message from ze_file "
                                    f"where ze01 like '{t}' and ze02 = '{lg}' order by ze01"},
            "qry": {"queries": f"select gab01, gab02, gab03, gab05 from gab_file where gab01 like '{t}' order by gab01"},
            "module": {"modules": "select gao01 module, gao02 path, gao03, gao04 run_path from gao_file "
                                  f"where gao01 like '{t.upper() or '%'}' order by gao01"},
            "form": {"programs": "select gax01, gax02, gax03, gax04, gax05 from gax_file "
                                 f"where gax01 = '{low}' or gax02 = '{low}'",
                     "labels": "select gae02 field, gae04 label, gae11 customised from gae_file "
                               f"where gae01 = '{low}' and gae03 = '{lg}' order by gae02",
                     "fields": "select gav02 field, gav08, gav11, gav12, gav28, gav29 from gav_file "
                               f"where gav01 = '{low}' order by gav02"},
        }
        if kind not in queries:
            raise TiptopError(f"kind must be one of: {', '.join(queries)}")
        res: dict = {"env": self.cfg.env(env_name).name, "kind": kind, "target": t}
        for name, sql in queries[kind].items():
            got = self.sql(sql, env_name, max_rows, engine="xml", allow_prod=allow_prod)
            res[name] = got["rows"]
            if got["truncated"]:
                res.setdefault("truncated", []).append(name)
        return res

    def compile_schema(self, env_name=None, db: str = "ds", table: str | None = None) -> dict:
        """r.s2 deletes <db>.* before regenerating, so keep a copy and put it back if the result is bad."""
        env = self.cfg.env(env_name)
        self._require_writable(env)
        db = _ident(db, "db")
        if not re.fullmatch(r"\w+", db):
            raise TiptopError(f"Invalid db: {db!r}")
        tbl = _ident(table, "table").lower() if table else ""
        bak = f"{self.cfg.remote_helper_dir}/schema_backup/{env.name}_{db}_{dt.datetime.now():%Y%m%d_%H%M%S}"
        body = f"""D=$FGLDBPATH; S="$D/{db}.sch"; B={q(bak)}
case "$D" in {q(env.root)}/*) ;; *) echo "__STOP__ FGLDBPATH=$D is outside {env.root}"; exit 2;; esac
[ -s "$S" ] || {{ echo "__STOP__ $S does not exist"; exit 2; }}
mkdir -p "$B" && cp -p "$D"/{db}.* "$B"/ && cmp -s "$S" "$B/{db}.sch" || {{ echo "__STOP__ backup failed"; exit 3; }}
OLD=$(wc -l < "$S")
restore() {{ cp "$B"/{db}.* "$D"/ && chmod 666 "$D"/{db}.* 2>/dev/null; cmp -s "$S" "$B/{db}.sch" && echo __RESTORED__ || echo __RESTORE_FAILED__; }}
trap 'restore; exit 1' HUP INT TERM
OUT=/tmp/claude_rs2.$$
r.s2 {q(db)} </dev/null >$OUT 2>&1; RC=$?
NEW=0; [ -s "$S" ] && NEW=$(wc -l < "$S")
echo "__RC__ $RC" $OLD $NEW
if [ $RC -ne 0 ] || [ $((NEW * 10)) -lt $((OLD * 9)) ] || ! grep Successful $OUT >/dev/null; then restore; fi
echo __OUT__; tail -n 30 $OUT; rm -f $OUT
echo __TBL__; [ -n "{tbl}" ] && grep "^{tbl}^" "$S" | cut -d^ -f2
exit 0
"""
        rc, out, err = self._sh(env, body, timeout=600)
        if "__STOP__" in out:
            raise TiptopError(out.split("__STOP__", 1)[1].strip())
        if "__RC__" not in out or "__TBL__" not in out:
            raise TiptopError(f"Schema rebuild did not finish. Previous schema is saved in {bak} on the server. "
                              f"{(err or out).strip()[:800]}")
        code, old, new = (int(x) for x in out.split("__RC__", 1)[1].split()[:3])
        ok = "__RESTORE" not in out
        res = {"success": ok, "env": env.name, "db": db, "exit_code": code, "columns_before": old,
               "columns_after": new, "server_backup": bak,
               "output": self._cap(out.split("__OUT__", 1)[1].split("__TBL__")[0].strip())}
        if not ok:
            res["schema_restored"] = "__RESTORED__" in out
        if tbl:
            res["table"] = {"name": tbl, "columns_in_schema": out.split("__TBL__", 1)[1].split()}
        self._audit(op="compile_schema", env=env.name, db=db, success=ok, server_backup=bak)
        return res

    def rebuild_status(self, env_name=None, tail: int = 40, allow_prod: bool = False) -> dict:
        env = self.cfg.env(env_name)
        self._require_read_allowed(env, allow_prod)
        rc, out, err = self._sh(env, f"""cd "$TOP/tmp" || exit 2
ls -lt rebuild.*.out 2>/dev/null | head -n 5; echo __OUT__
L=$(ls -t rebuild.*.out 2>/dev/null | head -n 1); [ -n "$L" ] && cat "$L"; echo __ERR__
[ -f rebuild.err ] && tail -n {int(tail)} rebuild.err
exit 0
""")
        if "__ERR__" not in out:
            raise TiptopError(f"Could not read rebuild logs: {err.strip()}")
        files, rest = out.split("__OUT__", 1)
        latest, errs = rest.split("__ERR__", 1)
        return {"env": env.name, "recent": files.strip().splitlines(), "latest": self._cap(latest.strip()),
                "rebuild_err_tail": self._cap(errs.strip())}

    def rebuild(self, mode: str = "status", modules: list[str] | None = None,
                shared_libs: list[str] | None = None, env_name=None,
                allow_std: bool = False, confirm_destructive: bool = False,
                allow_prod: bool = False) -> dict:
        """Inspect rebuild logs or batch-compile/link modules over the shared SSH session."""
        env = self.cfg.env(env_name)
        m = (mode or "status").strip().lower()
        if m == "status":
            res = self.rebuild_status(env.name, allow_prod=allow_prod)
            res["mode"] = m
            res["success"] = True
            return res

        mods = [_ident(x, "module") for x in (modules or [])]
        libs = [_ident(x, "shared_lib") for x in (shared_libs or [])]
        for lb in libs:
            if lb not in _LIB_MODULES:
                raise TiptopError(f"Invalid shared_lib '{lb}'; must be lib, sub, or qry.")

        if m in ("compile_modules", "link_modules"):
            if not mods and not (m == "link_modules" and libs):
                raise TiptopError("Specify at least one module in 'modules' (or 'shared_libs' for link_modules).")
            for mod in mods:
                self._require_writable(env, self._module_dir(env, mod), allow_std)
            if libs:
                self._require_writable(env, env.root + "/tiptop/", allow_std=True)

            results: list[dict] = []
            skipped: dict[str, list[str]] = {}
            failed = 0
            if m == "compile_modules":
                for mod in mods:
                    mdir = self._module_dir(env, mod)
                    _, out, _ = self._sh(
                        env,
                        f"""echo "=== 4GL ==="
ls {q(mdir + '/4gl')}/*.4gl 2>/dev/null | xargs -n1 basename 2>/dev/null | sed 's/\\.4gl$//' | sort
echo "=== 4FD ==="
ls {q(mdir + '/4fd')}/*.4fd 2>/dev/null | xargs -n1 basename 2>/dev/null | sed 's/\\.4fd$//' | sort
echo "=== PER ==="
ls {q(mdir + '/per')}/*.per 2>/dev/null | xargs -n1 basename 2>/dev/null | sed 's/\\.per$//' | sort
""",
                        timeout=60,
                    )
                    section, fgls, f4fds, pers = None, [], [], set()
                    for line in out.splitlines():
                        s = line.strip()
                        if s == "=== 4GL ===":
                            section = "4gl"
                        elif s == "=== 4FD ===":
                            section = "4fd"
                        elif s == "=== PER ===":
                            section = "per"
                        elif s and section == "4gl":
                            fgls.append(s)
                        elif s and section == "4fd":
                            f4fds.append(s)
                        elif s and section == "per":
                            pers.add(s)
                    for p in fgls:
                        r = self.compile(env_name=env.name, module=mod, prog=p, allow_std=allow_std)
                        item = {"type": "4gl", "module": mod, "name": p, "success": r["success"]}
                        if not r["success"]:
                            item["errors"] = r.get("errors", [])
                            failed += 1
                        results.append(item)
                    f4fd_set = set(f4fds)
                    for f in f4fds:
                        r = self.compile_form(env_name=env.name, module=mod, form=f, mode="4fd", allow_std=allow_std)
                        item = {"type": "4fd", "module": mod, "name": f, "success": r["success"]}
                        if not r["success"]:
                            item["errors"] = r.get("errors", [])
                            failed += 1
                        results.append(item)
                    for f in sorted(pers - f4fd_set):
                        r = self.compile_form(env_name=env.name, module=mod, form=f, mode="per", allow_std=allow_std)
                        item = {"type": "per", "module": mod, "name": f, "success": r["success"]}
                        if not r["success"]:
                            item["errors"] = r.get("errors", [])
                            failed += 1
                        results.append(item)
            else:
                if libs:
                    r = self.link(libs, env.name)
                    for item in r["results"]:
                        results.append({"type": "shared_lib", "name": item["program"], "success": item["success"]})
                        if not item["success"]:
                            failed += 1
                for mod in mods:
                    mdir = self._module_dir(env, mod)
                    _, out, _ = self._sh(
                        env,
                        f"ls {q(mdir + '/4gl')}/*.4gl 2>/dev/null | xargs -n1 basename 2>/dev/null | sed 's/\\.4gl$//' | sort\n",
                        timeout=60,
                    )
                    names = [x.strip() for x in out.splitlines() if x.strip()]
                    # Most .4gl files are sub-programs: only objects that are a program id in gal_file can be linked.
                    ids = {r["gal01"].lower() for r in self.sql(
                        f"select distinct gal01 from gal_file where upper(gal02) = '{mod.upper()}' and gal03 = gal01",
                        env.name, 5000, engine="xml", allow_prod=True)["rows"] if r.get("gal01")}
                    progs = [x for x in names if x.lower() in ids]
                    if len(progs) < len(names):
                        skipped[mod] = [x for x in names if x.lower() not in ids]
                    if progs:
                        r = self.link(progs, env.name)
                        for item in r["results"]:
                            results.append({"type": "42r", "module": mod, "name": item["program"], "success": item["success"]})
                            if not item["success"]:
                                failed += 1
            self._audit(op="rebuild", mode=m, env=env.name, modules=mods, shared_libs=libs,
                        total=len(results), failed=failed)
            res = {"success": bool(results) and failed == 0, "env": env.name, "mode": m, "total": len(results),
                   "failed": failed, "results": results}
            if skipped:
                res["skipped_not_programs"] = skipped
            if not results:
                res["note"] = "Nothing to compile or link in these modules"
            return res

        if m == "full_rebuild":
            if not confirm_destructive:
                raise TiptopError(
                    "TIPTOP 'rebuild' deletes existing .42m/.42f in target modules before compiling. "
                    "Pass confirm_destructive=true only if you explicitly intend to run full rebuild."
                )
            if not mods:
                raise TiptopError("Specify target modules (e.g. ['cap']) or ['all'] for full_rebuild.")
            self._require_writable(env, env.root + "/tiptop/", allow_std=True)
            if not allow_std and any(self._area(x) != "topcust" for x in mods):
                raise TiptopError("full_rebuild on non-custom modules or 'all' requires allow_std=true.")
            sys_str = " ".join(mods)
            rc, out, err = self._sh(
                env,
                f"""PAGER=cat rebuild c <<EOF_RB
$TOP
$CUST
clf
{sys_str}
1
EOF_RB
""",
                timeout=600,
            )
            self._audit(op="rebuild", mode=m, env=env.name, modules=mods, success=rc == 0)
            return {"success": rc == 0, "exit_code": rc, "env": env.name, "mode": m,
                    "output": self._cap((out + ("\n[stderr]\n" + err if err.strip() else "")).strip())}

        raise TiptopError("Invalid mode. Must be one of: status, compile_modules, link_modules, full_rebuild.")
