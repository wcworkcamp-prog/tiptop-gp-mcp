# TIPTOP ERP GP5.0 development workspace

Toolkit to change and compile TIPTOP GP5.0 (Genero 2.02 4GL) code on the AP server, through the `tiptop` MCP
server. Read `.claude/skills/tiptop-4gl/SKILL.md` before any TIPTOP work and follow it.

- Workflow: `pull` → edit the file under `work/` → `lint` / `diff` → `build` (push + r.c2 + r.l2).
- Only `toptest` is writable. Never enable `topprod` in `tiptop.config.json` yourself.
- Use `allow_prod` (reading production), `allow_std`, `allow_write`, `force`, `overwrite` and `compile_schema` only when the user explicitly asked.
- The SSH password is stored DPAPI-encrypted (`python tiptop.py setup`, run by the user); never write it into
  files, commands or chat.
- If the MCP tools are not loaded, the same tools run as `python tiptop.py <tool> key=value`.
