"""Parse Genero 2.02 fglcomp/fglform .err files into structured errors.

An .err file is the full source with diagnostic lines starting with '|' inserted right after
the offending line, e.g.

    EXECUTE p1 USING l_sql INTO l_x
| The variable 'l_sql' in its current form is too complex to be used in this statement.
| See error number -4334.
"""

from __future__ import annotations

import re

_CODE = re.compile(r"See error number\s+(-?\d+)", re.I)
_POINTER = re.compile(r"^\|[\s_^~]*$")


def parse_err(text: str) -> list[dict]:
    errors: list[dict] = []
    lineno = 0
    last_src = ""
    cur: dict | None = None
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw.startswith("|"):
            if cur is None:
                cur = {"line": lineno, "source": last_src.rstrip(), "message": "", "code": None}
                errors.append(cur)
            if _POINTER.match(raw):
                caret = raw.find("^")
                if caret > 0:
                    cur["column"] = caret
                continue
            body = raw[1:].strip()
            m = _CODE.search(body)
            if m:
                cur["code"] = int(m.group(1))
            elif body:
                cur["message"] = (cur["message"] + " " + body).strip()
        else:
            cur = None
            lineno += 1
            last_src = raw
    return errors


def context(source_lines: list[str], line: int, radius: int = 3) -> str:
    lo, hi = max(1, line - radius), min(len(source_lines), line + radius)
    return "\n".join(
        f"{'>' if i == line else ' '}{i:6d}: {source_lines[i - 1]}" for i in range(lo, hi + 1)
    )
