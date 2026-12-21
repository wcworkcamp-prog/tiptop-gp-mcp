# TIPTOP ERP GP5.0 development workspace

This folder is the toolkit Claude uses to change and compile TIPTOP GP5.0 (Genero 2.02 4GL) code on the
AP server 10.10.10.10 (tiptop-ap) (RHEL 4, user `tiptop`). Use the `tiptop-4gl` skill and the `mcp__tiptop__*` tools.

- Workflow: `pull` → edit the file under `work/` → `build` (push + r.c2 + r.l2). Details in
  `.claude/skills/tiptop-4gl/SKILL.md`.
- Only `toptest` is writable. Never enable `topprod` in `tiptop.config.json` yourself.
- The SSH password is stored DPAPI-encrypted (`python tiptop.py setup`); never write it into files or commands.
- Toolkit code: `tiptop_dev/` (stdlib-only Python 3). `python tiptop.py tools` lists the CLI tools.
- `work/`, `backups/`, `logs/` are local data, not part of the toolkit source.
