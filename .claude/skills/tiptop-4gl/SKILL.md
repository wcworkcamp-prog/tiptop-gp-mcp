---
name: tiptop-4gl
description: Use for any work on TIPTOP ERP GP5.0 programs on the AP server 10.10.10.10 (tiptop-ap) (Genero 2.02 4GL .4gl, forms .per/.4fd, link .42r) - reading, searching, modifying, compiling (r.c2), linking (r.l2), form compiling, batch rebuild, looking up programs/tables/fields in the DB, or fixing compile errors.
---

# TIPTOP GP5.0 / Genero 2.02 development

Tools come from the `tiptop` MCP server (`mcp__tiptop__*`). If they are not loaded, the same tools run from
the CLI, run from the project root: `python tiptop.py <tool> key=value ...` (`python tiptop.py tools` lists them).

## Change workflow (always this order)
1. **Locate**: `program prog_id=aapt110` gives the name and every linked 4GL with its source path;
   `find`, `grep` search source, `list_modules` lists the module directories. Customised code lives in `$CUST` (`c*` modules: `cap` overrides `aap`, etc.).
   If a program has both an `aap/4gl/x.4gl` and a `cap/4gl/x.4gl`, the `cap` one is what gets linked
   (check `program` → `link_objects`). Change the custom copy, never `$TOP` standard code, unless the user says so.
   Before changing a shared object, `dict kind=reverse_link target=saapt110` lists every program that links it.
   **No custom copy yet?** `copy_to_cust std_path=aap/4gl/saapt110.4gl` creates it in `$CUST` and the mirror and fixes
   `top.global`, `cl_setup` and `WITH FORM` (only for forms already in the custom module). Read its `notes`, and tell
   the user which programs in `still_linked_to_standard` need the module changed in `p_link`; until then they keep
   running the standard object. For a customised form also mention `p_per` / `p_perlang`.
2. **Pull**: `pull path=cap/4gl/saapt110.4gl` → local mirror `work/toptest/topcust/cap/4gl/saapt110.4gl`.
3. **Edit the local mirror file** with the normal Read/Edit tools (exact, reviewable edits). Keep the
   file's encoding (UTF-8) and its line endings (many sources are CRLF; push keeps each file's style).
   Mark changes with the site's convention: a tag comment such as `#FUN-xxxxxxx` / `#MOD-...` + date + author,
   following what nearby code does:
   - **Header note**: append the new modification line at the **last line** of the header comment block
     (immediately before `DATABASE` / `GLOBALS`, not at the top or middle of the header).
   - **New `FUNCTION`**: always append newly added `FUNCTION`s at the **end of the `.4gl` file**.
   - **Author**: default to lowercase `by AI` (e.g. `#FUN-2612001 261223 by AI`); use the specified person
     only when the user explicitly names one.
   Then run `lint path=<same path>` (it checks the mirror copy) and fix what
   your own lines caused; leave older findings alone.
4. **Build**: `build path=<same path>` = push (conflict-checked, backed up) → `r.c2` → `r.l2` for every
   program whose `gal_file` link list contains this object. On errors you get `errors[]` with
   `line`, `column`, `code`, `message`, `source` → fix in the mirror, build again. Use `link=none` to
   compile only, or `link=aapt110,aapt120` to choose.
   After table/column changes, `compile_schema table=<table>` (r.s2) must run before the 4GL compiles. It replaces
   the schema everyone in the env compiles with, so only when the user asked.
5. Forms: pull/edit the `.4fd` or `.per`, `push`, then `compile_form path=...`.
   `r.f2.4fd` also regenerates the `.per`, so manual `.per` edits are lost when a `.4fd` exists.
6. Report to the user: what changed (`diff` before building is a good review), compile/link results.

## Safety rules
- Default env `toptest` is the only writable env. `topprod`/`topstd` are read-only by config
  (`tiptop.config.json` → `envs.<env>.writable`); never edit that file to enable them yourself - only the user may.
- Reading `topprod` (every tool that returns its source, data or logs, and `shell` commands that refer to it) needs
  `allow_prod=true`. Set it only after the user explicitly confirmed reading production; otherwise use `toptest`.
- `push`/`patch`/`build` create a local backup under `backups/<env>/` and (when `remote_backup_default=true` or `remote_backup=true`) a server-side `<name>_YYMMDD` backup of the day's first version before overwriting. Tell the user if the result has `remote_backup_error`.
- `sql` uses `engine='auto'` by default (rows as objects through `DBMS_XMLGEN`, with automatic fallback to `sqlplus` text output for wide tables or >3900-byte queries). `TIPTOP_RO_USER_*` is used by the `sqlplus` engine only.
- `rebuild` supports `status`, `compile_modules`, `link_modules`, and `full_rebuild` (requires `confirm_destructive=true`) over the shared SSH session.
  `link_modules` links only objects that are program ids in `gal_file` and lists the rest in `skipped_not_programs`. Run `full_rebuild` only when
  the user explicitly asked: it deletes compiled files first and stops after 10 minutes, so a large module can be left half built.
- Legacy non-UTF-8 files (CP950/Big5, GB18030) decode cleanly in `read`/`diff`/`lint` while `pull` preserves raw bytes and `patch` refuses non-UTF-8 to prevent corruption.
  Do not edit such a file as text either: the Edit tool would save it in another encoding (`diff` then warns). Ask the user first.
- Standard `$TOP` files are protected in every writing/compiling tool; `allow_std=true` only when the user explicitly
  asked to change standard code. The same goes for `copy_to_cust overwrite=true`, which replaces a customisation.
- `push` refuses when the server copy changed since `pull` (someone else edited it). Then run `diff`,
  re-`pull` (force=true discards local edits) and re-apply, rather than `force=true`, unless the user decides.
- Every push saves the previous server version in `backups/<env>/` and is logged to `logs/audit.jsonl`;
  `work/` is a git repo with a commit per pull/push. `backups` + `restore` undo a push.
- `shell` is read-only (destructive commands are refused); use `allow_write=true` only when the user asked
  (always refused on read-only envs). The refusal is a pattern check, not a sandbox.
- `sql` is read-only (single SELECT/WITH, through DBMS_XMLGEN). Don't run heavy full-table queries on
  large tables (e.g. `apa_file`, `tlf_file`) without a WHERE clause; `max_rows` defaults to 200.

## TIPTOP facts that matter
- Paths: `/u1/<env>/tiptop/<mod>/{4gl,42m,42r,per,4fd,42f}` (std) and `/u1/<env>/topcust/<mod>/...` (custom).
- `r.c2 <obj>` runs in `<mod>/4gl`, copies to `../42m/<mod>_<obj>.4gl`, compiles with
  `-I $TOP/config/include [-I $CUST/config/include]` → `../42m/<mod>_<obj>.42m` or `.err`.
- `r.l2 <prog_id>` builds the `.42r` from the `gal_file` list (gal01 prog id, gal02 module, gal03 object).
  `lib`/`sub`/`qry` are linked as `r.l2 lib|sub|qry`.
- Useful tables: `zz_file` (zz01 prog id, zz08 run command), `gaz_file` (gaz01 prog, gaz02 lang, gaz03 name),
  `gaq_file` (gaq01 field id, gaq02 lang, gaq03 field name), `gat_file` (table names), `gal_file` (link list).
  `dict` looks up messages (`ze_file`), query windows (`gab_file`), modules (`gao_file`) and form settings.
  Lang codes: `0` 繁體, `2` 简体. `table name=apa_file` gives columns + Chinese field names + PK.
- Genero 2.02 limits: no `base.SqlHandle`; `STRING` cannot be used in `USING`/`INTO` of some SQL statements
  (error -4334, use `VARCHAR`/`CHAR`); -4369 = undefined symbol. For other codes run
  `shell command="fglerr <code>"` if available, or read the message. Programs use TIPTOP globals (`g_lang`, `g_user`, `g_plant`, `g_success`) and helpers
  (`cl_err`, `cl_used`, `cl_set_comp_entry`, `cl_null`) - follow the surrounding code's patterns.
