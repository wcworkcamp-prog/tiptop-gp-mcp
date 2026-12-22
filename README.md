# TIPTOP GP5.0 dev toolkit for Claude Code

Lets Claude read, modify, compile (`r.c2`), link (`r.l2`) and compile forms for TIPTOP ERP GP5.0 /
Genero 2.02 on the AP server, through an MCP server (`tiptop`) and a skill (`tiptop-4gl`).
Python 3 standard library only, plus PuTTY `plink`.

## Setup (once per Windows user)
Requirements: Python 3 on PATH as `python` (tick "Add python.exe to PATH" in the installer), PuTTY
(`plink` at `C:\Program Files\PuTTY\plink.exe` or on PATH).

```powershell
git clone https://github.com/wcworkcamp-prog/tiptop-gp-mcp.git D:\TIPTOP   # any local folder works
cd D:\TIPTOP
python tiptop.py setup                  # type the SSH password; stored DPAPI-encrypted for your Windows user only
python tiptop.py info                   # check the connection
```
Open Claude Code in that folder and approve the `tiptop` MCP server when asked. The `tiptop-4gl` skill
loads automatically from `.claude/skills/`.

- Never copy `%APPDATA%\tiptop-claude\credential.bin` to another person: it only decrypts for the Windows user who made it.
- Keep `topprod` / `topstd` `"writable": false` in `tiptop.config.json`. `"require_allow_prod": true` makes every read of
  that env ask for `allow_prod=true`; `"remote_backup_default": true` keeps a daily `<name>_YYMMDD` copy on the server at push.
- Everyone shares the `tiptop` SSH account and `logs/audit.jsonl` stays on each PC, so tag every change in the
  code (`#FUN-xxxxxxx` / `#MOD-...` + date + your name) to keep it traceable.
- Update with `git pull`, then restart Claude Code so the MCP server reloads.

Optional, so Claude doesn't ask before each call: add to `.claude/settings.local.json`
```json
{ "permissions": { "allow": [
  "mcp__tiptop__info", "mcp__tiptop__list_modules", "mcp__tiptop__find", "mcp__tiptop__grep", "mcp__tiptop__read",
  "mcp__tiptop__pull", "mcp__tiptop__status", "mcp__tiptop__diff", "mcp__tiptop__program",
  "mcp__tiptop__table", "mcp__tiptop__sql", "mcp__tiptop__backups",
  "mcp__tiptop__dict", "mcp__tiptop__lint", "mcp__tiptop__rebuild_status",
  "mcp__tiptop__push", "mcp__tiptop__patch", "mcp__tiptop__build", "mcp__tiptop__compile",
  "mcp__tiptop__link", "mcp__tiptop__compile_form"
] } }
```
(`shell`, `restore`, `rebuild`, `copy_to_cust` and `compile_schema` are left to ask each time.)

## Other AI agents
`python tiptop.py export` writes `dist/tiptop-mcp-<version>.zip` (no passwords, no `work/`). On the other PC follow its
`INSTALL.md`: `python tiptop.py install all` registers the server and skill in Codex, Claude Code and Antigravity.

The AP server address and login in this repository are placeholders (`10.10.10.10`, `tiptop` / `tiptop`). Set the real
`host`, `user` and `hostkey` in `tiptop.config.json` and run `python tiptop.py setup` for your password first; see
`INSTALL.md` (中文) for the full steps. `reference/tiptop_functions.md` lists the standard `cl_*` functions.

## What is better than the Antigravity skill
| | Antigravity `tiptop-ap` | this toolkit |
|---|---|---|
| Password | hard-coded in script + JSON, passed with `-pw` on the command line | DPAPI-encrypted per Windows user; given to plink only through a temp `-pwfile` deleted right after login |
| Host key | not pinned | pinned (`hostkey` in config) |
| Speed | new SSH login per call, 3 logins per write | one shared plink session; ~0.2 s per call |
| Editing | blind remote text replace | local mirror (`work/`, git history) edited with normal tools; `diff` before push |
| Concurrent edits | overwrites silently | md5 baseline: push refuses if the server file changed since pull |
| Line endings | forces LF (rewrites every line of CRLF sources) | keeps each file's existing CRLF/LF |
| Compile errors | raw `.err` text | `errors[]` with line, column, error code, message, source line |
| Link | you must know the program id | `build` finds every program linking the object from `gal_file` and links them |
| DB | text output from sqlplus | read-only `sql`, `table` (columns + gaq_file field names + PK), `program` (gaz/zz/gal), `dict` via the server's own fglprofile login |
| Customising | `copy_to_cust`, changes every `WITH FORM` | also ported here; keeps standard forms that have no custom copy and lists programs still linked to the standard object |
| Schema (`r.s2`) | no protection, although `r.s2` deletes the old schema first | backup first, automatic restore if it fails |
| Safety | topprod guard by parameter | topprod reads need `allow_prod`, per-env `writable` switch in config, `$TOP` protected unless `allow_std`, read-only shell guard, audit log, `backups` + `restore` |

## Layout
- `tiptop.py` — CLI + `mcp` entry point · `tiptop.config.json` — host, envs, paths (no secrets)
- `tiptop_dev/` — `conn.py` (shared plink), `ops.py` (operations), `tools.py` (tool schemas), `server.py` (MCP),
  `cred.py` (DPAPI), `lint.py` (coding standard + custom-zone rewrite), `errparse.py`, `remote/tq.4gl` (read-only SQL helper, auto-deployed to `~tiptop/.claude_tiptop`)
- `tests/` — `python -m unittest discover tests` (offline, against a fake AP tree in Git Bash)
- `work/` mirror (git) · `backups/` pre-push copies · `logs/audit.jsonl`
