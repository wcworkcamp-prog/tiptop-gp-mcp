---
name: tiptop-4gl-dev
description: >-
  Use this skill whenever the user asks to inspect, modify, debug, compile, or link
  TIPTOP ERP GP5.0 (Genero 2.02 4GL / .per / .4fd) programs or forms on the AP server
  (10.10.10.10). Covers reading remote 4GL/PER/4FD code, copying standard code to $CUST,
  patching with coding-standard checks, compiling with r.c2, linking with r.l2, compiling
  forms with r.f2.4fd/r.f2.per, rebuilding schema with r.s2, and querying Oracle metadata.
---

# TIPTOP ERP GP5.0 (Genero 2.02) Remote Development Skill

## Server & Environment Overview
- **AP Server**: `10.10.10.10` (`tiptop-ap`, RHEL 4 AS x86_64, OpenSSH 3.9p1 — connect via PuTTY `plink.exe`/`pscp.exe`).
- **Account**: `tiptop`
- **Three Physically Isolated Zones** (`/u1/usr/profile/profile.<env>`):
  - `topstd` (Standard reference — **STRICTLY READ-ONLY**, hard-blocked against all writes/compiles/links).
  - `toptest` (Default dev/test zone): `TOP=/u1/toptest/tiptop`, `CUST=/u1/toptest/topcust`, `ORACLE_SID=toptest`.
  - `topprod` (Production — guarded): requires `allow_prod=true` / `--allow-prod` with explicit user confirmation.
- **Genero Runtime/Compiler**: Genero 2.02.10 (`fglrun` in `/u1/genero.run`, `fglcomp` in `/u1/genero.dev`, `gsform` in `/u1/gspe/bin`).
- **Encoding**: UTF-8 without BOM (`LANG=en_US.utf8`, `NLS_LANG=AMERICAN_AMERICA.AL32UTF8`), Unix LF (`\n`). Never upload CRLF (`\r\n`).

## Safety Rules
1. **Default to `toptest`**. Never touch `topprod` without explicit user confirmation (`allow_prod=true`).
2. **`topstd` is strictly read-only**: never modify, compile, or run mutating shell commands on `topstd`.
3. **Never edit `$TOP` (`/tiptop/`) directly**: `$TOP` writes/compiles are blocked by default (`allow_std=false`). Always copy standard programs/forms to `$CUST` (`c*` modules, e.g. `aap` → `cap`, `apm` → `cpm`, `lib` → `clib`) via `tiptop_copy_to_cust`.
4. **Backups**: Every write/patch automatically saves a timestamped local backup in `TIPTOP_BACKUP_DIR`. Pass `remote_backup=true` when a server-side `<name>_YYMMDD` backup (without `.4gl` suffix) is also required.
5. **Non-UTF-8 protection**: `tiptop_patch_file` refuses to overwrite non-UTF-8 files to prevent character corruption.

## Preferred MCP Tools (`tiptop-ap`, 17 tools)
- **Discovery & Read**: `tiptop_info`, `tiptop_list_modules`, `tiptop_find_program`, `tiptop_grep_code`, `tiptop_read_file`, `tiptop_query_dict`, `tiptop_query_sql` (read-only `SELECT`/`WITH`, `topprod` requires `allow_prod=true`)
- **Custom Copy & Edit**: `tiptop_copy_to_cust`, `tiptop_patch_file`, `tiptop_write_file`, `tiptop_lint_4gl`
- **Build & Schema**: `tiptop_compile_4gl` (`r.c2`), `tiptop_link_42r` (`r.l2`, incl. `lib`/`sub`/`qry` `.42x`), `tiptop_compile_form` (`r.f2.4fd`/`r.f2.per`), `tiptop_compile_schema` (`r.s2`), `tiptop_rebuild` (`rebuild` & `rebuild.out`)
- **Diagnostic Shell**: `tiptop_run_shell`

Path shorthands accepted by `tiptop_read_file` / `tiptop_patch_file` / `tiptop_write_file` / `tiptop_lint_4gl`:
- Absolute path: `/u1/toptest/topcust/cap/4gl/saapt110.4gl`
- Area prefix: `cust:config/4ad/0/cpm/cpmi999.4ad`, `std:config/top.global`
- Module shorthand: `cap/4gl/saapt110.4gl` (`c*` modules except `config` → `$CUST`; others → `$TOP`)

## TIPTOP Customization Workflows & Standards
1. **New / Altered Tables & Schema (`r.s2`)**:
   - Naming: custom table `tc_xxx_file` (`tc_xxx001`), altered standard column `ta_xxx001`, index `tic_[tc_]xxx_01`, PK `tpk_[tc_]xxx_01`. Never change standard column Type/Size or repurpose `No Use` columns.
   - Maintain `p_zta` / `p_tabname` (`gat_file`) / `p_feldname` (`gaq_file`), then run `tiptop_compile_schema` (`r.s2 ds`) before compiling 4GL; verify `ds.sch` via `tiptop_query_dict(query_type="table")`.
   - If `top.global`, core tables (e.g. `ima_file`), or shared function signatures changed: compile 4GL/forms first, inspect `rebuild.out`, re-link `lib` / `sub` / `qry` (`.42x`), then re-link dependent programs.
2. **Forms (`.4fd` / `.per`)**:
   - Naming: `page01` (except `info`, `userdefined_field`), `group01`, `folder01`, `dummy01`; `COMBOBOX`/`CHECKBOX`/`RADIOGROUP` must be `NOT NULL, REQUIRED`.
   - Remember `r.f2.4fd` (`gsform`) regenerates **both** `../42f/<form>.42f` and `../per/<form>.per`.
   - Before `r.gf`, ensure `p_per` (`gav_file`), `p_perlang` (`gae_file`), and `p_base_per` (`gax_file`) records exist for the custom form.
3. **Programs & Linking (`p_zz` / `p_link`)**:
   - Before modifying a shared sub-program (e.g. `saapt110` or `sapmt540_sub`), run `tiptop_query_dict(query_type="reverse_link", target="<prog>")` to find every caller in `gal_file`.
   - If multiple programs share one `.4gl` with separate forms (e.g. `apmt540`/`apmt570`/`apmt590`), add new form fields to all shared forms and control visibility dynamically.
   - In `$CUST` `.4gl` files: `GLOBALS "../../../tiptop/config/top.global"`, `cl_setup("C...")`, `OPEN WINDOW ... WITH FORM "c.../42f/..."`.
4. **4GL Coding Standards** (check with `tiptop_lint_4gl`):
   - **3-space indentation**, **no Tabs**.
   - **No `{}` block comments** — comment out old code line-by-line with `#`.
   - Header note: `# Date & Author..: No.<ticket> YY/MM/DD By <author>` or `# Modify.........: No. <ticket> YY/MM/DD By <author>` (and `#yyyymmdd_AI` summary).
   - Wrap modified blocks with `#<ticket> YYMMDD By <author>--start--` / `--end----`.
   - Uppercase SQL keywords, right-aligned wrapping, one `WHERE` condition per line; initialize local variables (`LET l_x = ''`) before use; prefix variables `g_` / `l_` / `p_`.
   - Standard `cl_*` & 4GL built-in functions reference: see [references/tiptop_functions.md](./references/tiptop_functions.md).
