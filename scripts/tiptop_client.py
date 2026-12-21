#!/usr/bin/env python3
"""
TIPTOP ERP GP5.0 (Genero 2.02 4GL) remote development client over PuTTY plink/pscp.
Supports reading, searching, backing up, editing/uploading, compiling (.4gl -> .42m),
linking (.42r), and form compiling (.4fd/.per -> .42f) on the AP server.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_HOST = os.environ.get("TIPTOP_HOST", "10.10.10.10")
DEFAULT_USER = os.environ.get("TIPTOP_USER", "tiptop")
DEFAULT_PASS = os.environ.get("TIPTOP_PASS", "tiptop")
DEFAULT_ENV = os.environ.get("TIPTOP_DEFAULT_ENV", "toptest")
PLINK_EXE = os.environ.get("TIPTOP_PLINK", r"C:\Program Files\PuTTY\plink.exe")
PSCP_EXE = os.environ.get("TIPTOP_PSCP", r"C:\Program Files\PuTTY\pscp.exe")
BACKUP_DIR = Path(
    os.environ.get(
        "TIPTOP_BACKUP_DIR",
        r"D:\DEV\Antigravity\TIPTOP\scratch\tiptop-erp-dev\backups",
    )
)

VALID_ENVS = ("toptest", "topprod", "topstd")


class TiptopError(RuntimeError):
    """Raised on connection, safety, or command validation failures."""


def _validate_env(env: str) -> str:
    env = (env or DEFAULT_ENV).strip()
    if env not in VALID_ENVS:
        raise TiptopError(f"Invalid env '{env}'. Must be one of: {', '.join(VALID_ENVS)}")
    return env


def _validate_identifier(value: str, label: str) -> str:
    value = value.strip()
    if not value or not re.fullmatch(r"[A-Za-z0-9_.\-]+", value):
        raise TiptopError(f"Invalid {label}: '{value}'")
    return value


def _check_write_safety(
    env: str,
    remote_path: str,
    allow_prod: bool = False,
    allow_std: bool = False,
) -> None:
    norm_path = posixpath.normpath(remote_path) if remote_path else ""
    if (
        env == "topstd"
        or norm_path == "/u1/topstd"
        or norm_path.startswith("/u1/topstd/")
        or "/topstd/" in norm_path
    ):
        raise TiptopError(
            "Safety guard: 'topstd' is strictly read-only and cannot be modified, compiled, or linked."
        )
    if (
        env == "topprod"
        or norm_path == "/u1/topprod"
        or norm_path.startswith("/u1/topprod/")
        or "/topprod/" in norm_path
    ) and not allow_prod:
        raise TiptopError(
            "Safety guard: modifying or compiling in 'topprod' requires allow_prod=True "
            "(explicit user confirmation). Use 'toptest' by default."
        )
    if (norm_path.endswith("/tiptop") or "/tiptop/" in norm_path) and not allow_std:
        raise TiptopError(
            "Safety guard: modifying or compiling standard '$TOP' (/tiptop/) is blocked by default. "
            "Customize under '$CUST' (/topcust/), or pass allow_std=True only if explicitly instructed."
        )


_SHELL_MUTATE_RE = re.compile(
    r"(?:^|[;&|\s(])(?:rm|mv|cp|chmod|chown|mkdir|rmdir|touch|tee|dd|vi|vim|ed|r\.c2|r\.l2|r\.f2(?:\.4fd|\.per)?|r\.s2|rebuild|fglcomp|fgllink|gsform|fglform)\b"
    r"|sed\s+-i"
    r"|(?:^|[^0-9])>{1,2}",
    re.IGNORECASE,
)


def _check_shell_safety(command: str, env: str, allow_prod: bool = False) -> None:
    cmd = command or ""
    if env == "topstd" or "/u1/topstd" in cmd or "/topstd/" in cmd:
        if _SHELL_MUTATE_RE.search(cmd):
            raise TiptopError(
                "Safety guard: mutating or compile shell commands are strictly forbidden against 'topstd'."
            )
    if (env == "topprod" or "/u1/topprod" in cmd or "/topprod/" in cmd) and not allow_prod:
        raise TiptopError(
            "Safety guard: running shell commands against 'topprod' requires allow_prod=True "
            "(explicit user confirmation). Use 'toptest' by default."
        )


def _run_plink(ksh_script: str, timeout: int = 120) -> tuple[int, str, str]:
    cmd = [
        PLINK_EXE,
        "-batch",
        "-ssh",
        "-pw",
        DEFAULT_PASS,
        f"{DEFAULT_USER}@{DEFAULT_HOST}",
        "ksh -s",
    ]
    payload = ksh_script.replace("\r\n", "\n").encode("utf-8")
    proc = subprocess.run(
        cmd,
        input=payload,
        capture_output=True,
        timeout=timeout,
    )
    stdout = proc.stdout.decode("utf-8", errors="replace")
    stderr = proc.stderr.decode("utf-8", errors="replace")
    return proc.returncode, stdout, stderr


def _run_pscp_get(remote_path: str, local_path: Path, timeout: int = 60) -> None:
    local_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        PSCP_EXE,
        "-batch",
        "-pw",
        DEFAULT_PASS,
        f"{DEFAULT_USER}@{DEFAULT_HOST}:{remote_path}",
        str(local_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace") or proc.stdout.decode(
            "utf-8", errors="replace"
        )
        raise TiptopError(f"pscp download failed for {remote_path}: {err.strip()}")


def _run_pscp_put(local_path: Path, remote_path: str, timeout: int = 60) -> None:
    cmd = [
        PSCP_EXE,
        "-batch",
        "-pw",
        DEFAULT_PASS,
        str(local_path),
        f"{DEFAULT_USER}@{DEFAULT_HOST}:{remote_path}",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace") or proc.stdout.decode(
            "utf-8", errors="replace"
        )
        raise TiptopError(f"pscp upload failed for {remote_path}: {err.strip()}")


def _profile_header(env: str) -> str:
    return f". /u1/usr/profile/profile.{env} >/dev/null 2>&1\n"


_STD_TOPLEVEL_DIRS = frozenset(
    {"config", "bin", "schema", "doc", "tmp", "ora", "ds4gl2", "script", "work", "lib", "sub", "qry"}
)


def resolve_remote_path(path_or_spec: str, env: str = DEFAULT_ENV) -> str:
    """
    Resolve either an absolute path (/u1/toptest/...), an explicit area prefix:
    - cust:config/4ad/0/cpm/cpmi999.4ad -> /u1/<env>/topcust/config/4ad/0/cpm/cpmi999.4ad
    - std:config/top.global              -> /u1/<env>/tiptop/config/top.global
    or a module shorthand:
    - cap/4gl/saapt110.4gl  (c* module except config -> $CUST, otherwise -> $TOP)
    - aap/4gl/aapt110.4gl
    """
    env = _validate_env(env)
    spec = path_or_spec.strip().replace("\\", "/")
    if spec.startswith("/"):
        return posixpath.normpath(spec)
    if spec.startswith("cust:"):
        sub = spec[len("cust:") :].lstrip("/")
        if not sub:
            raise TiptopError(f"Empty path after 'cust:' in '{path_or_spec}'.")
        return posixpath.normpath(posixpath.join("/u1", env, "topcust", sub))
    if spec.startswith("std:"):
        sub = spec[len("std:") :].lstrip("/")
        if not sub:
            raise TiptopError(f"Empty path after 'std:' in '{path_or_spec}'.")
        return posixpath.normpath(posixpath.join("/u1", env, "tiptop", sub))

    parts = [p for p in spec.split("/") if p]
    if len(parts) < 2:
        raise TiptopError(
            f"Path '{path_or_spec}' must be an absolute path, 'cust:<path>', 'std:<path>', or '<module>/<subdir>/<file>'."
        )
    mod = parts[0]
    area = "topcust" if (mod.startswith("c") and mod not in _STD_TOPLEVEL_DIRS) else "tiptop"
    return posixpath.normpath(posixpath.join("/u1", env, area, *parts))


def get_env_info(env: str = DEFAULT_ENV) -> dict[str, Any]:
    env = _validate_env(env)
    script = (
        _profile_header(env)
        + """
echo "HOST=$(hostname)"
echo "OS=$(cat /etc/redhat-release 2>/dev/null || uname -a)"
echo "TOP=$TOP"
echo "CUST=$CUST"
echo "ORACLE_SID=$ORACLE_SID"
echo "FGLDIR=$FGLDIR"
echo "LANG=$LANG"
echo "FGLRUN_VER=$($FGLRUN -V 2>&1 | tr '\n' ' ')"
echo "FGLCOMP_VER=$(/u1/genero.dev/bin/fglcomp -V 2>&1 | tr '\n' ' ')"
"""
    )
    rc, out, err = _run_plink(script)
    if rc != 0 and not out.strip():
        raise TiptopError(f"SSH connection failed (rc={rc}): {err.strip()}")
    info: dict[str, Any] = {"env": env, "server": DEFAULT_HOST, "user": DEFAULT_USER}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip()
    return info


def list_modules(env: str = DEFAULT_ENV, scope: str = "all") -> dict[str, list[str]]:
    env = _validate_env(env)
    script = (
        _profile_header(env)
        + """
if [ "{scope}" = "all" ] || [ "{scope}" = "cust" ]; then
  echo "=== CUST ==="
  ls -d "$CUST"/*/ 2>/dev/null | xargs -n1 basename 2>/dev/null | sort
fi
if [ "{scope}" = "all" ] || [ "{scope}" = "std" ]; then
  echo "=== TOP ==="
  ls -d "$TOP"/*/ 2>/dev/null | xargs -n1 basename 2>/dev/null | sort
fi
""".format(scope=scope)
    )
    rc, out, err = _run_plink(script)
    if rc != 0 and not out.strip():
        raise TiptopError(f"list_modules failed: {err}")
    res: dict[str, list[str]] = {"topcust": [], "tiptop": []}
    cur = None
    for line in out.splitlines():
        s = line.strip()
        if s == "=== CUST ===":
            cur = "topcust"
        elif s == "=== TOP ===":
            cur = "tiptop"
        elif cur and s:
            res[cur].append(s)
    return res


def find_program(query: str, env: str = DEFAULT_ENV, max_results: int = 80) -> list[str]:
    env = _validate_env(env)
    q = _validate_identifier(query.replace("*", ""), "query")
    script = (
        _profile_header(env)
        + f"""
find "$CUST" "$TOP" -maxdepth 5 \\( -name "*{q}*.4gl" -o -name "*{q}*.per" -o -name "*{q}*.4fd" -o -name "*{q}*.42m" -o -name "*{q}*.42r" -o -name "*{q}*.42f" -o -name "*{q}*.42x" -o -name "*{q}*.global" -o -name "*{q}*.sch" -o -name "*{q}*.sql" -o -name "*{q}*.4ad" -o -name "*{q}*.4tm" \\) 2>/dev/null | sort | head -n {int(max_results)}
"""
    )
    rc, out, err = _run_plink(script)
    if rc != 0 and not out.strip():
        raise TiptopError(f"find_program failed: {err}")
    return [line.strip() for line in out.splitlines() if line.strip()]


def grep_code(
    pattern: str,
    module: str | None = None,
    scope: str = "cust",
    file_ext: str = "4gl",
    env: str = DEFAULT_ENV,
    max_results: int = 80,
) -> list[str]:
    env = _validate_env(env)
    ext = _validate_identifier(file_ext, "file_ext")
    if module:
        mod = _validate_identifier(module, "module")
        base_expr = f'"$CUST/{mod}" "$TOP/{mod}"'
    elif scope == "cust":
        base_expr = '"$CUST"'
    elif scope == "std":
        base_expr = '"$TOP"'
    else:
        base_expr = '"$CUST" "$TOP"'

    quoted_pat = shlex.quote(pattern)
    script = (
        _profile_header(env)
        + f"""
for d in {base_expr}; do
  [ -d "$d" ] || continue
  find "$d" -maxdepth 5 -name "*.{ext}" -print0 2>/dev/null | xargs -0 grep -n -F {quoted_pat} 2>/dev/null
done | head -n {int(max_results)}
"""
    )
    rc, out, err = _run_plink(script)
    return [line.rstrip("\r\n") for line in out.splitlines() if line.strip()]


def _decode_source_bytes(raw: bytes) -> tuple[str, str]:
    try:
        return raw.decode("utf-8", errors="strict"), "utf-8"
    except UnicodeDecodeError:
        for enc in ("cp950", "gb18030"):
            try:
                return raw.decode(enc, errors="strict"), enc
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace"), "utf-8-lossy"


def read_remote_file(
    path_or_spec: str,
    env: str = DEFAULT_ENV,
    start_line: int = 1,
    end_line: int = 400,
) -> dict[str, Any]:
    env = _validate_env(env)
    remote_path = resolve_remote_path(path_or_spec, env)
    with tempfile.TemporaryDirectory() as tmpdir:
        local_tmp = Path(tmpdir) / posixpath.basename(remote_path)
        _run_pscp_get(remote_path, local_tmp)
        raw = local_tmp.read_bytes()
    text, encoding = _decode_source_bytes(raw)
    lines = text.splitlines()
    total = len(lines)
    s = max(1, int(start_line))
    e = min(total, int(end_line)) if end_line else total
    numbered = [f"{idx}: {lines[idx - 1]}" for idx in range(s, e + 1)]
    return {
        "remote_path": remote_path,
        "encoding": encoding,
        "total_lines": total,
        "start_line": s,
        "end_line": e,
        "content": "\n".join(numbered),
    }


def pull_file(path_or_spec: str, local_path: str | Path, env: str = DEFAULT_ENV) -> dict[str, Any]:
    env = _validate_env(env)
    remote_path = resolve_remote_path(path_or_spec, env)
    dest = Path(local_path)
    _run_pscp_get(remote_path, dest)
    return {"remote_path": remote_path, "local_path": str(dest.resolve()), "bytes": dest.stat().st_size}


def _backup_remote_if_exists(remote_path: str, env: str) -> str | None:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    rel = remote_path.lstrip("/").replace("/", "__")
    backup_path = BACKUP_DIR / env / f"{ts}__{rel}"
    try:
        _run_pscp_get(remote_path, backup_path)
        return str(backup_path)
    except TiptopError:
        return None


def _remote_yymmdd_backup_path(remote_path: str) -> str:
    yymmdd = datetime.datetime.now().strftime("%y%m%d")
    parent = posixpath.dirname(remote_path)
    base = posixpath.basename(remote_path)
    if base.endswith(".4gl"):
        name = f"{base[:-4]}_{yymmdd}"
    else:
        name = f"{base}_{yymmdd}"
    return posixpath.join(parent, name)


def write_remote_file(
    path_or_spec: str,
    content: str,
    env: str = DEFAULT_ENV,
    backup: bool = True,
    allow_prod: bool = False,
    allow_std: bool = False,
    remote_backup: bool = False,
) -> dict[str, Any]:
    env = _validate_env(env)
    remote_path = resolve_remote_path(path_or_spec, env)
    _check_write_safety(env, remote_path, allow_prod, allow_std)

    backup_file = _backup_remote_if_exists(remote_path, env) if backup else None
    remote_bak_path: str | None = None
    if remote_backup:
        candidate_bak = _remote_yymmdd_backup_path(remote_path)
        bak_script = f"""
if [ -f {shlex.quote(remote_path)} ] && [ ! -f {shlex.quote(candidate_bak)} ]; then
  cp -p {shlex.quote(remote_path)} {shlex.quote(candidate_bak)}
  echo "COPIED"
elif [ -f {shlex.quote(candidate_bak)} ]; then
  echo "EXISTS"
fi
"""
        _, bak_out, _ = _run_plink(bak_script)
        if "COPIED" in bak_out or "EXISTS" in bak_out:
            remote_bak_path = candidate_bak

    clean_text = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if clean_text and not clean_text.endswith("\n"):
        clean_text += "\n"

    remote_tmp = f"{remote_path}.tmp_agy_{os.getpid()}"
    with tempfile.TemporaryDirectory() as tmpdir:
        local_tmp = Path(tmpdir) / posixpath.basename(remote_path)
        local_tmp.write_bytes(clean_text.encode("utf-8"))
        _run_pscp_put(local_tmp, remote_tmp)

    script = f"""
set -e
if [ -f {shlex.quote(remote_path)} ]; then
  chmod --reference={shlex.quote(remote_path)} {shlex.quote(remote_tmp)} 2>/dev/null || chmod 664 {shlex.quote(remote_tmp)}
else
  chmod 664 {shlex.quote(remote_tmp)}
fi
mv -f {shlex.quote(remote_tmp)} {shlex.quote(remote_path)}
ls -l {shlex.quote(remote_path)}
"""
    rc, out, err = _run_plink(script)
    if rc != 0:
        raise TiptopError(f"Failed to finalize remote write {remote_path}: {err or out}")
    res_dict: dict[str, Any] = {
        "remote_path": remote_path,
        "backup_path": backup_file,
        "bytes": len(clean_text.encode("utf-8")),
        "ls": out.strip(),
    }
    if remote_bak_path:
        res_dict["remote_backup_path"] = remote_bak_path
    return res_dict


def patch_remote_file(
    path_or_spec: str,
    target: str,
    replacement: str,
    env: str = DEFAULT_ENV,
    replace_all: bool = False,
    allow_prod: bool = False,
    allow_std: bool = False,
    remote_backup: bool = False,
) -> dict[str, Any]:
    env = _validate_env(env)
    remote_path = resolve_remote_path(path_or_spec, env)
    _check_write_safety(env, remote_path, allow_prod, allow_std)

    with tempfile.TemporaryDirectory() as tmpdir:
        local_tmp = Path(tmpdir) / posixpath.basename(remote_path)
        _run_pscp_get(remote_path, local_tmp)
        raw = local_tmp.read_bytes()
    try:
        original = raw.decode("utf-8", errors="strict").replace("\r\n", "\n")
    except UnicodeDecodeError as exc:
        raise TiptopError(
            f"Refusing to patch non-UTF-8 file {remote_path} ({exc}); "
            "pull locally and convert encoding explicitly to avoid character corruption."
        ) from exc

    norm_target = target.replace("\r\n", "\n")
    norm_repl = replacement.replace("\r\n", "\n")
    count = original.count(norm_target)
    if count == 0:
        raise TiptopError(f"Target snippet not found in {remote_path}.")
    if count > 1 and not replace_all:
        raise TiptopError(
            f"Target snippet matched {count} times in {remote_path}; pass replace_all=True or provide more context."
        )

    updated = original.replace(norm_target, norm_repl) if replace_all else original.replace(norm_target, norm_repl, 1)
    res = write_remote_file(
        remote_path,
        updated,
        env=env,
        backup=True,
        allow_prod=allow_prod,
        allow_std=allow_std,
        remote_backup=remote_backup,
    )
    res["replacements"] = count if replace_all else 1
    return res


def push_file(
    local_path: str | Path,
    path_or_spec: str,
    env: str = DEFAULT_ENV,
    backup: bool = True,
    allow_prod: bool = False,
    allow_std: bool = False,
) -> dict[str, Any]:
    src = Path(local_path)
    if not src.is_file():
        raise TiptopError(f"Local file not found: {src}")
    content = src.read_bytes().decode("utf-8", errors="replace")
    return write_remote_file(
        path_or_spec, content, env=env, backup=backup, allow_prod=allow_prod, allow_std=allow_std
    )


def _resolve_module_dir(module: str, env: str) -> str:
    mod = _validate_identifier(module, "module")
    area = "topcust" if (mod.startswith("c") and mod not in _STD_TOPLEVEL_DIRS) else "tiptop"
    return posixpath.join("/u1", env, area, mod)


def compile_4gl(
    module: str,
    prog: str,
    env: str = DEFAULT_ENV,
    allow_prod: bool = False,
    allow_std: bool = False,
) -> dict[str, Any]:
    env = _validate_env(env)
    mod = _validate_identifier(module, "module")
    prog_name = _validate_identifier(prog.removesuffix(".4gl"), "program")
    mod_dir = _resolve_module_dir(mod, env)
    _check_write_safety(env, mod_dir, allow_prod, allow_std)

    script = (
        _profile_header(env)
        + f"""
cd {shlex.quote(mod_dir + '/4gl')} || exit 2
r.c2 {shlex.quote(prog_name)} < /dev/null
rc=$?
echo "=== RC=$rc ==="
if [ -s "../42m/{mod}_{prog_name}.err" ]; then
  echo "=== ERR ==="
  cat "../42m/{mod}_{prog_name}.err"
fi
if [ -f "../42m/{mod}_{prog_name}.42m" ]; then
  echo "=== ARTIFACT ==="
  ls -la "../42m/{mod}_{prog_name}.42m"
fi
exit $rc
"""
    )
    rc, out, err = _run_plink(script, timeout=180)
    return {
        "success": rc == 0,
        "exit_code": rc,
        "env": env,
        "module": mod,
        "program": prog_name,
        "dir": f"{mod_dir}/4gl",
        "output": (out + ("\n[stderr]\n" + err if err.strip() else "")).strip(),
    }


def link_42r(
    prog: str,
    module: str | None = None,
    env: str = DEFAULT_ENV,
    allow_prod: bool = False,
    allow_std: bool = False,
) -> dict[str, Any]:
    env = _validate_env(env)
    prog_name = _validate_identifier(prog.removesuffix(".42r").removesuffix(".4gl"), "program")
    target_path = _resolve_module_dir(module, env) if module else f"/u1/{env}/"
    _check_write_safety(env, target_path, allow_prod, allow_std)

    if module:
        work_dir = _resolve_module_dir(module, env) + "/4gl"
    else:
        work_dir = f"/u1/{env}/tiptop"

    script = (
        _profile_header(env)
        + f"""
cd {shlex.quote(work_dir)} || cd "$TOP" || exit 2
r.l2 {shlex.quote(prog_name)} < /dev/null
rc=$?
echo "=== RC=$rc ==="
exit $rc
"""
    )
    rc, out, err = _run_plink(script, timeout=180)
    combined = (out + ("\n[stderr]\n" + err if err.strip() else "")).strip()
    if prog_name in ("lib", "sub", "qry"):
        x_check_script = (
            _profile_header(env)
            + f'ls -la "$TOP/{prog_name}/42m/{prog_name}.42x" 2>&1\n'
        )
        x_rc, x_out, _ = _run_plink(x_check_script, timeout=30)
        if x_out.strip():
            combined += f"\n=== 42X ARTIFACT ===\n{x_out.strip()}"
        ok = (
            rc == 0
            and x_rc == 0
            and f"{prog_name}.42x" in x_out
            and "No such file" not in x_out
            and "Fail!" not in combined
            and "No Such Program ID" not in combined
        )
    else:
        ok = rc == 0 and "generated successfully!" in combined
        if "Fail! No Executable Program" in combined or "No Such Program ID" in combined:
            ok = False
    return {
        "success": ok,
        "exit_code": rc,
        "env": env,
        "program": prog_name,
        "dir": work_dir,
        "output": combined,
    }


def compile_form(
    module: str,
    form_name: str,
    mode: str = "auto",
    env: str = DEFAULT_ENV,
    allow_prod: bool = False,
    allow_std: bool = False,
) -> dict[str, Any]:
    env = _validate_env(env)
    mod = _validate_identifier(module, "module")
    form = _validate_identifier(form_name.removesuffix(".4fd").removesuffix(".per"), "form_name")
    if mode not in ("auto", "4fd", "per"):
        raise TiptopError("mode must be 'auto', '4fd', or 'per'")
    mod_dir = _resolve_module_dir(mod, env)
    _check_write_safety(env, mod_dir, allow_prod, allow_std)

    script = (
        _profile_header(env)
        + f"""
MOD_DIR={shlex.quote(mod_dir)}
MODE={shlex.quote(mode)}
FORM={shlex.quote(form)}
if [ "$MODE" = "auto" ]; then
  if [ -s "$MOD_DIR/4fd/${{FORM}}.4fd" ]; then
    MODE=4fd
  elif [ -s "$MOD_DIR/per/${{FORM}}.per" ]; then
    MODE=per
  else
    echo "Neither $MOD_DIR/4fd/${{FORM}}.4fd nor $MOD_DIR/per/${{FORM}}.per exists."
    exit 2
  fi
fi
if [ "$MODE" = "4fd" ]; then
  cd "$MOD_DIR/4fd" || exit 2
  r.f2.4fd "$FORM" < /dev/null
  rc=$?
else
  cd "$MOD_DIR/per" || exit 2
  r.f2.per "$FORM" < /dev/null
  rc=$?
fi
echo "=== MODE=$MODE RC=$rc ==="
if [ -s "$MOD_DIR/42f/${{FORM}}.err" ]; then
  echo "=== ERR ==="
  cat "$MOD_DIR/42f/${{FORM}}.err"
fi
if [ -f "$MOD_DIR/42f/${{FORM}}.42f" ]; then
  echo "=== ARTIFACT ==="
  ls -la "$MOD_DIR/42f/${{FORM}}.42f"
fi
exit $rc
"""
    )
    rc, out, err = _run_plink(script, timeout=180)
    combined = (out + ("\n[stderr]\n" + err if err.strip() else "")).strip()
    ok = rc == 0 and "=== ARTIFACT ===" in combined and "=== ERR ===" not in combined
    res_form: dict[str, Any] = {
        "success": ok,
        "exit_code": rc,
        "env": env,
        "module": mod,
        "form": form,
        "output": combined,
    }
    if "=== MODE=4fd" in combined:
        res_form["note"] = "r.f2.4fd (gsform) regenerates both ../42f/<form>.42f and ../per/<form>.per (overwriting manual .per edits)."
    return res_form


def run_shell(
    command: str,
    env: str = DEFAULT_ENV,
    timeout: int = 120,
    allow_prod: bool = False,
) -> dict[str, Any]:
    env = _validate_env(env)
    _check_shell_safety(command, env, allow_prod)
    script = _profile_header(env) + command.rstrip() + "\n"
    rc, out, err = _run_plink(script, timeout=timeout)
    return {
        "exit_code": rc,
        "env": env,
        "stdout": out,
        "stderr": err,
    }


def _infer_cust_module(std_module: str) -> str:
    mod = _validate_identifier(std_module, "std_module").lower()
    if mod.startswith("c"):
        return mod
    if mod.startswith("a") and len(mod) >= 2:
        return "c" + mod[1:]
    return "c" + mod


def copy_to_cust(
    std_path: str,
    cust_module: str | None = None,
    env: str = DEFAULT_ENV,
    overwrite: bool = False,
    adjust_cust_refs: bool = True,
    allow_prod: bool = False,
) -> dict[str, Any]:
    """
    Copy a standard $TOP file (e.g. aap/4gl/saapt110.4gl or apm/4fd/apmt540.4fd)
    into $CUST/<cust_module>/<subdir>/<file>, applying standard 4GL custom-zone adjustments.
    """
    env = _validate_env(env)
    if env == "topstd":
        raise TiptopError("Safety guard: 'topstd' is strictly read-only.")
    if env == "topprod" and not allow_prod:
        raise TiptopError(
            "Safety guard: copying into 'topprod' $CUST requires allow_prod=True."
        )

    spec = std_path.strip().replace("\\", "/")
    if spec.startswith("/"):
        src_remote = posixpath.normpath(spec)
    else:
        parts = [p for p in spec.split("/") if p]
        if len(parts) < 3:
            raise TiptopError(
                f"Path '{std_path}' must be '<module>/<subdir>/<file>' or absolute '/u1/{env}/tiptop/...'."
            )
        src_remote = posixpath.join("/u1", env, "tiptop", *parts)

    prefix = f"/u1/{env}/tiptop/"
    if not src_remote.startswith(prefix):
        raise TiptopError(
            f"Source path '{src_remote}' must reside under standard '$TOP' ({prefix})."
        )
    rel_parts = src_remote[len(prefix) :].split("/")
    if len(rel_parts) < 3:
        raise TiptopError(f"Expected '<module>/<subdir>/<file>' under {prefix}, got '{src_remote}'.")

    std_mod = rel_parts[0]
    sub_rel = "/".join(rel_parts[1:])
    target_mod = _validate_identifier(cust_module, "cust_module").lower() if cust_module else _infer_cust_module(std_mod)
    if not target_mod.startswith("c"):
        raise TiptopError(f"Target custom module '{target_mod}' should start with 'c' (e.g. cap, cpm, clib).")

    dst_remote = posixpath.join("/u1", env, "topcust", target_mod, sub_rel)
    _check_write_safety(env, dst_remote, allow_prod=allow_prod, allow_std=False)

    check_script = (
        _profile_header(env)
        + f"""
if [ ! -f {shlex.quote(src_remote)} ]; then
  echo "ERR_SRC_MISSING"
  exit 2
fi
if [ ! -d {shlex.quote(f'/u1/{env}/topcust/{target_mod}')} ]; then
  echo "ERR_CUST_MOD_MISSING"
  exit 3
fi
if [ -f {shlex.quote(dst_remote)} ]; then
  echo "EXISTS"
else
  echo "NEW"
fi
"""
    )
    rc, out, err = _run_plink(check_script)
    if "ERR_SRC_MISSING" in out:
        raise TiptopError(f"Standard source file does not exist: {src_remote}")
    if "ERR_CUST_MOD_MISSING" in out:
        raise TiptopError(
            f"Custom module directory '/u1/{env}/topcust/{target_mod}' does not exist on server."
        )
    if rc != 0:
        raise TiptopError(f"Pre-check failed: {err or out}")
    exists = "EXISTS" in out
    if exists and not overwrite:
        raise TiptopError(
            f"Destination already exists in $CUST: {dst_remote}. Pass overwrite=True to replace it (auto-backed up)."
        )

    dst_parent = posixpath.dirname(dst_remote)
    _run_plink(_profile_header(env) + f"mkdir -p {shlex.quote(dst_parent)}\n")

    with tempfile.TemporaryDirectory() as tmpdir:
        local_tmp = Path(tmpdir) / posixpath.basename(src_remote)
        _run_pscp_get(src_remote, local_tmp)
        raw_bytes = local_tmp.read_bytes()

    adjustments: list[str] = []
    if src_remote.endswith(".4gl") and adjust_cust_refs:
        text = raw_bytes.decode("utf-8", errors="strict")
        text = text.replace("\r\n", "\n")

        new_text, n1 = re.subn(
            r'(GLOBALS\s+")(?:\.\./)+tiptop/config/top\.global(")',
            r"\1../../../tiptop/config/top.global\2",
            text,
            flags=re.IGNORECASE,
        )
        new_text, n2 = re.subn(
            r'(GLOBALS\s+")(?:\.\./)*config/top\.global(")',
            r"\1../../../tiptop/config/top.global\2",
            new_text,
            flags=re.IGNORECASE,
        )
        if n1 + n2 > 0:
            adjustments.append("Ensured top.global points to ../../../tiptop/config/top.global")

        std_upper = std_mod.upper()
        cust_upper = target_mod.upper()
        new_text, n3 = re.subn(
            rf'(cl_setup\s*\(\s*["\']){re.escape(std_upper)}(["\']\s*\))',
            rf"\g<1>{cust_upper}\g<2>",
            new_text,
            flags=re.IGNORECASE,
        )
        if n3 > 0:
            adjustments.append(f'Updated cl_setup("{std_upper}") -> cl_setup("{cust_upper}") ({n3}x)')

        new_text, n4 = re.subn(
            rf'(WITH\s+FORM\s+["\']){re.escape(std_mod)}(/42f/)',
            rf"\g<1>{target_mod}\g<2>",
            new_text,
            flags=re.IGNORECASE,
        )
        if n4 > 0:
            adjustments.append(f'Updated WITH FORM "{std_mod}/42f/..." -> "{target_mod}/42f/..." ({n4}x)')

        write_res = write_remote_file(
            dst_remote, new_text, env=env, backup=exists, allow_prod=allow_prod, allow_std=False
        )
    else:
        backup_file = _backup_remote_if_exists(dst_remote, env) if exists else None
        remote_tmp = f"{dst_remote}.tmp_agy_{os.getpid()}"
        with tempfile.TemporaryDirectory() as tmpdir:
            local_tmp = Path(tmpdir) / posixpath.basename(dst_remote)
            local_tmp.write_bytes(raw_bytes)
            _run_pscp_put(local_tmp, remote_tmp)
        finalize_script = f"""
set -e
chmod 664 {shlex.quote(remote_tmp)}
mv -f {shlex.quote(remote_tmp)} {shlex.quote(dst_remote)}
ls -l {shlex.quote(dst_remote)}
"""
        rc2, out2, err2 = _run_plink(finalize_script)
        if rc2 != 0:
            raise TiptopError(f"Failed to finalize copy to {dst_remote}: {err2 or out2}")
        write_res = {
            "remote_path": dst_remote,
            "backup_path": backup_file,
            "bytes": len(raw_bytes),
            "ls": out2.strip(),
        }

    return {
        "source": src_remote,
        "destination": dst_remote,
        "cust_module": target_mod,
        "overwrote": exists,
        "adjustments": adjustments,
        "write_result": write_res,
        "next_reminders": [
            "Check p_zz (zz_file) and p_link (gal_file) if this is a main program or shared sub-program.",
            "For customized forms (.4fd/.per), copy p_per/p_perlang settings before running r.gf.",
        ],
    }


def compile_schema(
    db_name: str = "ds",
    env: str = DEFAULT_ENV,
    table_check: str | None = None,
    allow_prod: bool = False,
) -> dict[str, Any]:
    """Run TIPTOP r.s2 <db_name> to regenerate <db_name>.sch under $FGLDBPATH."""
    env = _validate_env(env)
    _check_write_safety(env, f"/u1/{env}/", allow_prod=allow_prod, allow_std=True)
    db = _validate_identifier(db_name, "db_name")
    if not re.fullmatch(r"[A-Za-z0-9_]+", db):
        raise TiptopError(f"Invalid db_name '{db_name}': only alphanumeric and underscore allowed.")

    tbl_cmd = ""
    if table_check:
        tbl = _validate_identifier(table_check, "table_check").lower()
        tbl_cmd = (
            f'echo "=== TABLE_CHECK:{tbl} ==="\n'
            f'grep -E "^{tbl}\\^" "$FGLDBPATH/{db}.sch" 2>/dev/null | head -n 120\n'
        )

    script = (
        _profile_header(env)
        + f"""
r.s2 {shlex.quote(db)} < /dev/null
rc=$?
echo "=== RC=$rc ==="
if [ -s "$FGLDBPATH/{db}.sch" ]; then
  echo "=== SCH_ARTIFACT ==="
  ls -la "$FGLDBPATH/{db}.sch"
fi
{tbl_cmd}
exit $rc
"""
    )
    rc, out, err = _run_plink(script, timeout=180)
    combined = (out + ("\n[stderr]\n" + err if err.strip() else "")).strip()
    ok = rc == 0 and "=== SCH_ARTIFACT ===" in combined and "Successful." in combined
    return {
        "success": ok,
        "exit_code": rc,
        "env": env,
        "db_name": db,
        "output": combined,
    }


def _validate_query_target(target: str) -> str:
    val = target.strip()
    if not val or not re.fullmatch(r"[A-Za-z0-9_.*%-]+", val):
        raise TiptopError(f"Invalid query target: '{target}'")
    return val.replace("'", "''")


def _run_sqlplus(sql_body: str, env: str, prefer_ro: bool = False) -> str:
    env_upper = env.upper()
    ro_user = os.environ.get(f"TIPTOP_RO_USER_{env_upper}") or os.environ.get("TIPTOP_RO_USER", "")
    ro_pass = os.environ.get(f"TIPTOP_RO_PASS_{env_upper}") or os.environ.get("TIPTOP_RO_PASS", "")
    ro_src = os.environ.get(f"TIPTOP_RO_SRC_{env_upper}") or os.environ.get("TIPTOP_RO_SRC", "")

    ro_override = ""
    if prefer_ro and ro_user and ro_pass:
        ro_override = (
            f"DB_USER={shlex.quote(ro_user)}\n"
            f"DB_PASS={shlex.quote(ro_pass)}\n"
            + (f"DB_SRC={shlex.quote(ro_src)}\n" if ro_src else "")
        )

    script = (
        _profile_header(env)
        + """
DB_USER=$(grep -E '^[[:space:]]*dbi\\.database\\.ds\\.username[[:space:]]*=' "$FGLPROFILE" 2>/dev/null | head -n1 | awk -F= '{v=$2; sub(/#.*/,"",v); gsub(/[" \t\r]/,"",v); print v}')
DB_PASS=$(grep -E '^[[:space:]]*dbi\\.database\\.ds\\.password[[:space:]]*=' "$FGLPROFILE" 2>/dev/null | head -n1 | awk -F= '{v=$2; sub(/#.*/,"",v); gsub(/[" \t\r]/,"",v); print v}')
DB_SRC=$(grep -E '^[[:space:]]*dbi\\.database\\.ds\\.source[[:space:]]*=' "$FGLPROFILE" 2>/dev/null | head -n1 | awk -F= '{v=$2; sub(/#.*/,"",v); gsub(/[" \t\r]/,"",v); print v}')
"""
        + ro_override
        + """
DB_USER=${DB_USER:-ds}
DB_PASS=${DB_PASS:-ds}
DB_SRC=${DB_SRC:-$ORACLE_SID}
sqlplus -S "${DB_USER}/${DB_PASS}@${DB_SRC}" << 'EOF_SQL'
SET PAGESIZE 200 FEEDBACK OFF LINESIZE 240 TRIMSPOOL ON COLSEP ' | ' HEADING ON
"""
        + sql_body.strip()
        + "\nEXIT;\nEOF_SQL\n"
    )
    rc, out, err = _run_plink(script, timeout=60)
    if rc != 0 and not out.strip():
        raise TiptopError(f"sqlplus failed (rc={rc}): {err.strip()}")
    return (out + ("\n[stderr]\n" + err if err.strip() else "")).strip()


_FORBIDDEN_SQL_RE = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|MERGE|UPSERT|REPLACE|DROP|ALTER|TRUNCATE|CREATE|"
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
            i = end + 2
            clean_chars.append(" ")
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
    clean_sql = clean_sql.strip()
    code_only = code_only.strip()
    if clean_sql.endswith(";"):
        clean_sql = clean_sql[:-1].rstrip()
    if code_only.endswith(";"):
        code_only = code_only[:-1].rstrip()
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


def query_sql(
    sql: str,
    env: str = DEFAULT_ENV,
    limit: int = 100,
    allow_prod: bool = False,
) -> dict[str, Any]:
    """Run a strictly read-only Oracle SELECT/WITH query against TIPTOP ds."""
    env = _validate_env(env)
    if env == "topprod" and not allow_prod:
        raise TiptopError(
            "Safety guard: running SQL queries against 'topprod' requires allow_prod=True "
            "(explicit user confirmation). Use 'toptest' by default."
        )
    lim = max(1, min(int(limit), 500))
    clean_sql = _validate_readonly_sql(sql)
    wrapped_sql = f"SELECT * FROM (\n{clean_sql}\n) WHERE ROWNUM <= {lim};"
    return {
        "env": env,
        "limit": lim,
        "sql": clean_sql,
        "result": _run_sqlplus(wrapped_sql, env, prefer_ro=True),
    }


def query_dict(
    query_type: str,
    target: str = "",
    lang: str = "2",
    env: str = DEFAULT_ENV,
    limit: int = 80,
) -> dict[str, Any]:
    """Read-only Oracle TIPTOP metadata query (p_zz, p_link, p_zta/schema, p_ze, p_qry, p_zmd, p_per)."""
    env = _validate_env(env)
    qtype = (query_type or "").strip().lower()
    lim = max(1, min(int(limit), 300))
    lang_clean = _validate_identifier(lang, "lang")

    if qtype == "program":
        prog = _validate_query_target(target).lower()
        sql = f"""
SELECT zz01, zz011, zz02, zz08 FROM zz_file WHERE zz01 = '{prog}';
SELECT gax01, gax02, gax03, gax04, gax05 FROM gax_file WHERE gax01 = '{prog}';
SELECT gal02, gal03, gal04 FROM gal_file WHERE gal01 = '{prog}' AND ROWNUM <= {lim} ORDER BY gal02, gal03;
"""
    elif qtype == "reverse_link":
        mod42m = _validate_query_target(target).lower().removesuffix(".42m").removesuffix(".4gl")
        sql = f"""
SELECT g.gal01 AS prog_id, NVL(z.zz011, '-') AS zz_mod, g.gal02 AS link_mod, g.gal03 AS obj_42m, g.gal04 AS active, z.zz08
FROM gal_file g
LEFT JOIN zz_file z ON g.gal01 = z.zz01
WHERE g.gal03 = '{mod42m}' AND ROWNUM <= {lim}
ORDER BY g.gal01;
"""
    elif qtype == "table":
        tbl_lower = _validate_query_target(target).lower()
        tbl_upper = tbl_lower.upper()
        sql = f"""
SELECT gat01, gat02, gat03 FROM gat_file WHERE gat01 LIKE '{tbl_lower}' AND gat02 = '{lang_clean}' AND ROWNUM <= 20;
SELECT c.column_name, c.data_type, c.data_length, c.data_precision, c.data_scale, q.gaq03
FROM user_tab_columns c
LEFT JOIN gaq_file q ON LOWER(c.column_name) = q.gaq01 AND q.gaq02 = '{lang_clean}'
WHERE c.table_name = '{tbl_upper}'
ORDER BY c.column_id;
"""
        sql_out = _run_sqlplus(sql, env)
        sch_script = (
            _profile_header(env)
            + f'grep -E "^{tbl_lower}\\^" "$FGLDBPATH/ds.sch" 2>/dev/null | wc -l; '
            + f'grep -E "^{tbl_lower}\\^" "$FGLDBPATH/ds.sch" 2>/dev/null | head -n {lim}\n'
        )
        _, sch_out, _ = _run_plink(sch_script, timeout=30)
        return {
            "env": env,
            "query_type": qtype,
            "target": target,
            "oracle_result": sql_out,
            "ds_sch_check": sch_out.strip(),
        }
    elif qtype == "ze":
        code = _validate_query_target(target)
        sql = f"""
SELECT ze01, ze02, ze03 FROM ze_file
WHERE ze01 LIKE '{code}' AND ze02 = '{lang_clean}' AND ROWNUM <= {lim}
ORDER BY ze01;
"""
    elif qtype == "qry":
        qname = _validate_query_target(target)
        sql = f"""
SELECT gab01, gab02, gab03, gab05 FROM gab_file
WHERE gab01 LIKE '{qname}' AND ROWNUM <= {lim}
ORDER BY gab01;
"""
    elif qtype == "module":
        if target.strip():
            mod_u = _validate_query_target(target).upper()
            where = f"WHERE gao01 LIKE '{mod_u}'"
        else:
            where = ""
        sql = f"""
SELECT gao01, gao02, gao03, gao04 FROM gao_file {where} ORDER BY gao01;
"""
    elif qtype == "form":
        frm = _validate_query_target(target).lower()
        sql = f"""
SELECT gax01, gax02, gax03, gax04, gax05 FROM gax_file WHERE gax02 = '{frm}' OR gax01 = '{frm}';
SELECT gav02, gav08, gav11, gav12, gav28, gav29 FROM gav_file WHERE gav01 = '{frm}' AND ROWNUM <= {lim} ORDER BY gav02;
SELECT gae02, gae03, gae04 FROM gae_file WHERE gae01 = '{frm}' AND gae03 = '{lang_clean}' AND ROWNUM <= {lim} ORDER BY gae02;
"""
    else:
        raise TiptopError(
            "Invalid query_type. Must be one of: program, reverse_link, table, ze, qry, module, form."
        )

    return {
        "env": env,
        "query_type": qtype,
        "target": target,
        "result": _run_sqlplus(sql, env),
    }


def rebuild_modules(
    mode: str = "status",
    modules: list[str] | None = None,
    shared_libs: list[str] | None = None,
    env: str = DEFAULT_ENV,
    allow_prod: bool = False,
    allow_std: bool = False,
    confirm_destructive: bool = False,
) -> dict[str, Any]:
    """
    Inspect TIPTOP rebuild logs or safely batch-compile/link modules.
    Modes:
    - status (read-only): show latest $TOP/tmp/rebuild.*.out and rebuild.err tail
    - compile_modules: non-destructively run r.c2 and r.f2 across specified modules
    - link_modules: link optional shared_libs (lib/sub/qry) and all .4gl programs in modules
    - full_rebuild: run interactive TIPTOP 'rebuild c' (requires confirm_destructive=True; deletes existing .42m/.42f before compile)
    """
    env = _validate_env(env)
    m = (mode or "status").strip().lower()

    if m == "status":
        script = (
            _profile_header(env)
            + """
echo "=== RECENT REBUILD OUT FILES ==="
ls -lt "$TOP"/tmp/rebuild.*.out 2>/dev/null | head -n 5
LATEST=$(ls -t "$TOP"/tmp/rebuild.*.out 2>/dev/null | head -n 1)
if [ -n "$LATEST" ] && [ -f "$LATEST" ]; then
  echo "=== LATEST: $LATEST ==="
  cat "$LATEST"
fi
if [ -f "$TOP/tmp/rebuild.err" ]; then
  echo "=== REBUILD.ERR TAIL (40 lines) ==="
  tail -n 40 "$TOP/tmp/rebuild.err"
fi
"""
        )
        rc, out, err = _run_plink(script, timeout=60)
        return {"success": rc == 0, "env": env, "mode": m, "output": (out + err).strip()}

    mods = [_validate_identifier(x, "module") for x in (modules or [])]
    libs = [_validate_identifier(x, "shared_lib") for x in (shared_libs or [])]
    for lb in libs:
        if lb not in ("lib", "sub", "qry"):
            raise TiptopError(f"Invalid shared_lib '{lb}'; must be lib, sub, or qry.")

    if m in ("compile_modules", "link_modules"):
        if not mods and not (m == "link_modules" and libs):
            raise TiptopError("Specify at least one module in 'modules' (or 'shared_libs' for link_modules).")
        for mod in mods:
            _check_write_safety(env, _resolve_module_dir(mod, env), allow_prod, allow_std)
        if libs:
            _check_write_safety(env, f"/u1/{env}/", allow_prod, allow_std=True)

        results: list[dict[str, Any]] = []
        failed = 0
        if m == "compile_modules":
            for mod in mods:
                mod_dir = _resolve_module_dir(mod, env)
                list_script = (
                    _profile_header(env)
                    + f"""
echo "=== 4GL ==="
ls {shlex.quote(mod_dir + '/4gl')}/*.4gl 2>/dev/null | xargs -n1 basename 2>/dev/null | sed 's/\\.4gl$//' | sort
echo "=== 4FD ==="
ls {shlex.quote(mod_dir + '/4fd')}/*.4fd 2>/dev/null | xargs -n1 basename 2>/dev/null | sed 's/\\.4fd$//' | sort
echo "=== PER ==="
ls {shlex.quote(mod_dir + '/per')}/*.per 2>/dev/null | xargs -n1 basename 2>/dev/null | sed 's/\\.per$//' | sort
"""
                )
                _, out, _ = _run_plink(list_script, timeout=60)
                section = None
                fgls, f4fds, pers = [], [], set()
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
                    r = compile_4gl(mod, p, env=env, allow_prod=allow_prod, allow_std=allow_std)
                    results.append({"type": "4gl", "module": mod, "name": p, "success": r["success"]})
                    if not r["success"]:
                        failed += 1
                f4fd_set = set(f4fds)
                for f in f4fds:
                    r = compile_form(mod, f, mode="4fd", env=env, allow_prod=allow_prod, allow_std=allow_std)
                    results.append({"type": "4fd", "module": mod, "name": f, "success": r["success"]})
                    if not r["success"]:
                        failed += 1
                for f in sorted(pers - f4fd_set):
                    r = compile_form(mod, f, mode="per", env=env, allow_prod=allow_prod, allow_std=allow_std)
                    results.append({"type": "per", "module": mod, "name": f, "success": r["success"]})
                    if not r["success"]:
                        failed += 1
        else:
            for lb in libs:
                r = link_42r(lb, env=env, allow_prod=allow_prod, allow_std=allow_std)
                results.append({"type": "shared_lib", "name": lb, "success": r["success"]})
                if not r["success"]:
                    failed += 1
            for mod in mods:
                mod_dir = _resolve_module_dir(mod, env)
                _, out, _ = _run_plink(
                    _profile_header(env)
                    + f"ls {shlex.quote(mod_dir + '/4gl')}/*.4gl 2>/dev/null | xargs -n1 basename 2>/dev/null | sed 's/\\.4gl$//' | sort\n",
                    timeout=60,
                )
                for p in [x.strip() for x in out.splitlines() if x.strip()]:
                    r = link_42r(p, module=mod, env=env, allow_prod=allow_prod, allow_std=allow_std)
                    results.append({"type": "42r", "module": mod, "name": p, "success": r["success"]})
                    if not r["success"]:
                        failed += 1
        return {
            "success": failed == 0,
            "env": env,
            "mode": m,
            "total": len(results),
            "failed": failed,
            "results": results,
        }

    if m == "full_rebuild":
        if not confirm_destructive:
            raise TiptopError(
                "TIPTOP 'rebuild' deletes existing .42m/.42f in target modules before compiling. "
                "Pass confirm_destructive=True only if you explicitly intend to run full rebuild."
            )
        if not mods:
            raise TiptopError("Specify target modules (e.g. ['cap']) or ['all'] for full_rebuild.")
        _check_write_safety(env, f"/u1/{env}/", allow_prod=allow_prod, allow_std=True)
        if not allow_std and any(not x.startswith("c") for x in mods):
            raise TiptopError("full_rebuild on non-custom modules or 'all' requires allow_std=True.")
        sys_str = " ".join(mods)
        script = (
            _profile_header(env)
            + f"""
PAGER=cat rebuild c << EOF_RB
$TOP
$CUST
clf
{sys_str}
1
EOF_RB
"""
        )
        rc, out, err = _run_plink(script, timeout=600)
        return {
            "success": rc == 0,
            "exit_code": rc,
            "env": env,
            "mode": m,
            "output": (out + ("\n[stderr]\n" + err if err.strip() else "")).strip(),
        }

    raise TiptopError("Invalid mode. Must be one of: status, compile_modules, link_modules, full_rebuild.")


def _strip_4gl_strings(line: str) -> str:
    """Remove single- and double-quoted strings from a 4GL line for structural checks."""
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\" and i + 1 < len(line):
                i += 2
                continue
            if ch == quote:
                quote = None
        else:
            if ch in ('"', "'"):
                quote = ch
            else:
                out.append(ch)
        i += 1
    return "".join(out)


def lint_4gl(path_or_spec: str, env: str = DEFAULT_ENV, max_issues: int = 80) -> dict[str, Any]:
    """
    Check a remote .4gl, .per, or .4fd file against TIPTOP custom coding standards:
    - No tabs; 3-space indentation (checked strictly inside --start--..--end---- blocks, summarized overall)
    - No {} block comments in .4gl (use per-line #)
    - Custom zone checks when under /topcust/: top.global path, cl_setup("C..."), WITH FORM "c.../42f/..."
    - Header & custom modification tags (# Modify / # Date & Author / #yyyymmdd_AI)
    - .4fd/.per naming & NOT NULL/REQUIRED checks on COMBOBOX/CHECKBOX/RADIOGROUP
    """
    env = _validate_env(env)
    remote_path = resolve_remote_path(path_or_spec, env)
    with tempfile.TemporaryDirectory() as tmpdir:
        local_tmp = Path(tmpdir) / posixpath.basename(remote_path)
        _run_pscp_get(remote_path, local_tmp)
        raw = local_tmp.read_bytes()

    text, encoding = _decode_source_bytes(raw)
    lines = text.splitlines()
    issues: list[dict[str, Any]] = []
    cap = max(10, int(max_issues))

    def add_issue(severity: str, line_no: int | None, rule: str, message: str) -> None:
        if len(issues) < cap:
            issues.append(
                {"severity": severity, "line": line_no, "rule": rule, "message": message}
            )

    if encoding != "utf-8":
        add_issue("warning", None, "encoding", f"File is {encoding}, not strict UTF-8.")
    if "\r\n" in raw.decode("latin1", errors="ignore"):
        add_issue("warning", None, "line_ending", "File contains CRLF line endings; Unix LF is required.")

    tab_lines: list[int] = []
    brace_lines: list[int] = []
    non3_indent_custom: list[int] = []
    non3_indent_all = 0
    in_custom_block = False
    has_header_author_or_mod = False
    is_cust_file = "/topcust/" in remote_path
    cust_mod_match = re.search(r"/topcust/([^/]+)/", remote_path)
    cust_mod = cust_mod_match.group(1) if cust_mod_match else ""

    if remote_path.endswith(".4gl"):
        for idx, line in enumerate(lines, start=1):
            if idx <= 60 and re.search(r"#\s*(?:Modify|Date\s*&\s*Author|\d{8}_AI)", line, re.IGNORECASE):
                has_header_author_or_mod = True
            if "\t" in line:
                tab_lines.append(idx)
            stripped = line.lstrip(" ")
            if re.search(r"--start--", line, re.IGNORECASE):
                in_custom_block = True
            elif re.search(r"--end--", line, re.IGNORECASE):
                in_custom_block = False

            if line and not stripped.startswith("#"):
                lead_spaces = len(line) - len(stripped)
                if lead_spaces % 3 != 0:
                    non3_indent_all += 1
                    if in_custom_block:
                        non3_indent_custom.append(idx)

            code_no_str = _strip_4gl_strings(line)
            code_no_comment = code_no_str.split("#", 1)[0]
            if "{" in code_no_comment or "}" in code_no_comment:
                brace_lines.append(idx)

            if is_cust_file:
                if "top.global" in line and not stripped.startswith("#"):
                    if "../../../tiptop/config/top.global" not in line:
                        add_issue(
                            "error",
                            idx,
                            "top_global_path",
                            'top.global in $CUST must be GLOBALS "../../../tiptop/config/top.global".',
                        )
                if cust_mod and not stripped.startswith("#"):
                    m_setup = re.search(r'cl_setup\s*\(\s*["\']([A-Za-z0-9_]+)["\']\s*\)', line, re.IGNORECASE)
                    if m_setup and m_setup.group(1).upper() != cust_mod.upper():
                        add_issue(
                            "warning",
                            idx,
                            "cl_setup_module",
                            f'cl_setup("{m_setup.group(1)}") does not match custom module "{cust_mod.upper()}".',
                        )
                    m_form = re.search(r'WITH\s+FORM\s+["\']([^"\']+)["\']', line, re.IGNORECASE)
                    if m_form and "/42f/" in m_form.group(1):
                        form_mod = m_form.group(1).split("/", 1)[0]
                        if form_mod != cust_mod and not form_mod.startswith("c"):
                            add_issue(
                                "warning",
                                idx,
                                "with_form_module",
                                f'WITH FORM "{m_form.group(1)}" points to standard module "{form_mod}" instead of "{cust_mod}".',
                            )

        if not has_header_author_or_mod and is_cust_file:
            add_issue(
                "warning",
                1,
                "header_comment",
                "Missing custom header note (# Date & Author..: / # Modify...: / #yyyymmdd_AI).",
            )
        if tab_lines:
            add_issue(
                "error",
                tab_lines[0],
                "no_tabs",
                f"Tab characters found on {len(tab_lines)} line(s): {tab_lines[:10]} (tabs forbidden; use 3 spaces).",
            )
        if brace_lines:
            add_issue(
                "warning",
                brace_lines[0],
                "no_brace_comments",
                f"Brace '{{'/'}}' found outside strings on {len(brace_lines)} line(s): {brace_lines[:10]} (use per-line # comments).",
            )
        if non3_indent_custom:
            add_issue(
                "warning",
                non3_indent_custom[0],
                "indent_3_spaces",
                f"Custom block lines not indented by multiples of 3 spaces: {non3_indent_custom[:10]}.",
            )
    elif remote_path.endswith((".4fd", ".per")):
        for idx, line in enumerate(lines, start=1):
            if "\t" in line:
                tab_lines.append(idx)
            if remote_path.endswith(".per"):
                m_ctrl = re.search(r"\b(COMBOBOX|CHECKBOX|RADIOGROUP)\b", line, re.IGNORECASE)
                if m_ctrl and ("NOT NULL" not in line.upper() or "REQUIRED" not in line.upper()):
                    add_issue(
                        "warning",
                        idx,
                        "per_control_notnull",
                        f"{m_ctrl.group(1).upper()} should usually set NOT NULL, REQUIRED per TIPTOP spec.",
                    )
        if tab_lines:
            add_issue(
                "warning",
                tab_lines[0],
                "no_tabs",
                f"Tab characters found on {len(tab_lines)} line(s): {tab_lines[:10]}.",
            )

    errors = sum(1 for x in issues if x["severity"] == "error")
    warnings = sum(1 for x in issues if x["severity"] == "warning")
    return {
        "remote_path": remote_path,
        "encoding": encoding,
        "total_lines": len(lines),
        "errors": errors,
        "warnings": warnings,
        "non_3_space_lines_total": non3_indent_all,
        "issues": issues,
    }


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="TIPTOP ERP GP5.0 remote dev CLI")
    p.add_argument("--env", default=DEFAULT_ENV, choices=VALID_ENVS, help="TIPTOP environment (default: toptest)")
    p.add_argument("--allow-prod", action="store_true", help="Explicitly allow actions in topprod")
    p.add_argument("--allow-std", action="store_true", help="Explicitly allow modifying/compiling $TOP (/tiptop/)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info", help="Check connection and environment variables")
    lm = sub.add_parser("modules", help="List modules in topcust and tiptop")
    lm.add_argument("--scope", default="all", choices=("all", "cust", "std"))

    fp = sub.add_parser("find", help="Find files matching a program/form name")
    fp.add_argument("query")
    fp.add_argument("--limit", type=int, default=80)

    gp = sub.add_parser("grep", help="Search source code with grep -F")
    gp.add_argument("pattern")
    gp.add_argument("--module", default=None)
    gp.add_argument("--scope", default="cust", choices=("cust", "std", "all"))
    gp.add_argument("--ext", default="4gl")
    gp.add_argument("--limit", type=int, default=80)

    rd = sub.add_parser("read", help="Read remote file with line numbers")
    rd.add_argument("path")
    rd.add_argument("--start", type=int, default=1)
    rd.add_argument("--end", type=int, default=400)

    pl = sub.add_parser("pull", help="Download remote file to local path")
    pl.add_argument("remote_path")
    pl.add_argument("local_path")

    ps = sub.add_parser("push", help="Upload local file to remote path (with backup)")
    ps.add_argument("local_path")
    ps.add_argument("remote_path")

    pt = sub.add_parser("patch", help="Replace exact snippet in remote file")
    pt.add_argument("remote_path")
    pt.add_argument("--target", required=True)
    pt.add_argument("--replacement", required=True)
    pt.add_argument("--all", action="store_true")

    c4 = sub.add_parser("compile", help="Compile 4GL module with r.c2")
    c4.add_argument("module")
    c4.add_argument("prog")

    l4 = sub.add_parser("link", help="Link program .42r with r.l2")
    l4.add_argument("prog")
    l4.add_argument("--module", default=None)

    cf = sub.add_parser("form", help="Compile form (.4fd or .per) to .42f")
    cf.add_argument("module")
    cf.add_argument("form_name")
    cf.add_argument("--mode", default="auto", choices=("auto", "4fd", "per"))

    rn = sub.add_parser("shell", help="Run shell command with TIPTOP profile loaded")
    rn.add_argument("command")
    rn.add_argument("--timeout", type=int, default=120)

    cc = sub.add_parser("copy-cust", help="Copy a standard $TOP file into $CUST custom module")
    cc.add_argument("std_path")
    cc.add_argument("--cust-module", default=None)
    cc.add_argument("--overwrite", action="store_true")
    cc.add_argument("--no-adjust", action="store_true")

    sc = sub.add_parser("schema", help="Run r.s2 to regenerate database .sch file")
    sc.add_argument("--db", default="ds")
    sc.add_argument("--table-check", default=None)

    qd = sub.add_parser("dict", help="Query TIPTOP Oracle dictionary/setup tables (read-only)")
    qd.add_argument("query_type", choices=("program", "reverse_link", "table", "ze", "qry", "module", "form"))
    qd.add_argument("target", nargs="?", default="")
    qd.add_argument("--lang", default="2")
    qd.add_argument("--limit", type=int, default=80)

    qs = sub.add_parser("sql", help="Run a strictly read-only Oracle SELECT/WITH query")
    qs.add_argument("sql")
    qs.add_argument("--limit", type=int, default=100)

    rb = sub.add_parser("rebuild", help="Check rebuild status or batch-compile/link modules")
    rb.add_argument("--mode", default="status", choices=("status", "compile_modules", "link_modules", "full_rebuild"))
    rb.add_argument("--modules", nargs="*", default=None)
    rb.add_argument("--shared-libs", nargs="*", default=None)
    rb.add_argument("--confirm-destructive", action="store_true")

    ln = sub.add_parser("lint", help="Lint a remote .4gl/.per/.4fd file against TIPTOP custom coding standards")
    ln.add_argument("path")
    ln.add_argument("--max-issues", type=int, default=80)
    return p


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = _build_parser().parse_args()
    try:
        if args.cmd == "info":
            res = get_env_info(args.env)
        elif args.cmd == "modules":
            res = list_modules(args.env, args.scope)
        elif args.cmd == "find":
            res = find_program(args.query, args.env, args.limit)
        elif args.cmd == "grep":
            res = grep_code(args.pattern, args.module, args.scope, args.ext, args.env, args.limit)
        elif args.cmd == "read":
            res = read_remote_file(args.path, args.env, args.start, args.end)
            print(f"# {res['remote_path']} ({res['start_line']}-{res['end_line']} / {res['total_lines']})")
            print(res["content"])
            return 0
        elif args.cmd == "pull":
            res = pull_file(args.remote_path, args.local_path, args.env)
        elif args.cmd == "push":
            res = push_file(
                args.local_path,
                args.remote_path,
                args.env,
                allow_prod=args.allow_prod,
                allow_std=args.allow_std,
            )
        elif args.cmd == "patch":
            res = patch_remote_file(
                args.remote_path,
                args.target,
                args.replacement,
                args.env,
                args.all,
                args.allow_prod,
                args.allow_std,
            )
        elif args.cmd == "compile":
            res = compile_4gl(args.module, args.prog, args.env, args.allow_prod, args.allow_std)
        elif args.cmd == "link":
            res = link_42r(args.prog, args.module, args.env, args.allow_prod, args.allow_std)
        elif args.cmd == "form":
            res = compile_form(
                args.module, args.form_name, args.mode, args.env, args.allow_prod, args.allow_std
            )
        elif args.cmd == "shell":
            res = run_shell(args.command, args.env, timeout=args.timeout, allow_prod=args.allow_prod)
        elif args.cmd == "copy-cust":
            res = copy_to_cust(
                args.std_path,
                args.cust_module,
                args.env,
                args.overwrite,
                not args.no_adjust,
                args.allow_prod,
            )
        elif args.cmd == "schema":
            res = compile_schema(args.db, args.env, args.table_check, args.allow_prod)
        elif args.cmd == "dict":
            res = query_dict(args.query_type, args.target, args.lang, args.env, args.limit)
        elif args.cmd == "sql":
            res = query_sql(args.sql, args.env, args.limit, args.allow_prod)
        elif args.cmd == "rebuild":
            res = rebuild_modules(
                args.mode,
                args.modules,
                args.shared_libs,
                args.env,
                args.allow_prod,
                args.allow_std,
                args.confirm_destructive,
            )
        elif args.cmd == "lint":
            res = lint_4gl(args.path, args.env, args.max_issues)
        else:
            raise TiptopError(f"Unknown command: {args.cmd}")
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if (not isinstance(res, dict) or res.get("success", True)) else 1
    except TiptopError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
