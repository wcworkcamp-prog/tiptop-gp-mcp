"""Coding-standard checks for customised TIPTOP sources (.4gl / .per). Pure text, no server access."""

from __future__ import annotations

import re

_CTRL = re.compile(r"\b(COMBOBOX|CHECKBOX|RADIOGROUP)\b", re.I)
_HEADER = re.compile(r"#\s*(?:Modify|Date\s*&\s*Author|\d{8}_AI)", re.I)
_HEADER_END = re.compile(r"^\s*(?:DATABASE|GLOBALS|MAIN|FUNCTION|REPORT)\b", re.I)
_SETUP = re.compile(r"cl_setup\s*\(\s*[\"'](\w+)[\"']\s*\)", re.I)
_FORM = re.compile(r"WITH\s+FORM\s+[\"'](\w+)/42f/(\w+)[\"']", re.I)
TOP_GLOBAL = "../../../tiptop/config/top.global"


def strip_code(line: str) -> str:
    """The line without string literals and without a trailing # or -- comment."""
    out, quote, i = [], None, 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" or line.startswith("--", i):
            break
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def decode_source(data: bytes) -> tuple[str, str]:
    """Decode source for display: UTF-8, else CP950 (Big5), else GB18030, else lossy UTF-8."""
    for enc in ("utf-8", "cp950", "gb18030"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace"), "utf-8-lossy"


def lint(data: bytes, remote: str, limit: int = 80) -> dict:
    issues: list[dict] = []

    def add(severity: str, rule: str, message: str, lines: list[int]) -> None:
        if lines:
            issues.append({"severity": severity, "rule": rule, "message": message,
                           "count": len(lines), "lines": lines[:20]})

    text, encoding = decode_source(data)
    if encoding != "utf-8":
        bad = next(i for i, l in enumerate(data.split(b"\n"), 1) if decode_source(l)[1] != "utf-8")
        add("error", "encoding", f"Not valid UTF-8 (looks like {encoding})", [bad])
    if data.startswith(b"\xef\xbb\xbf"):
        add("error", "bom", "File starts with a UTF-8 BOM", [1])
    crlf = data.count(b"\r\n")
    if crlf and crlf != data.count(b"\n"):
        add("warning", "mixed_line_endings", "CRLF and LF are mixed", [1])

    lines = text.replace("\r\n", "\n").split("\n")
    add("error", "no_tabs", "Tab characters (use 3 spaces)", [i for i, l in enumerate(lines, 1) if "\t" in l])

    if remote.endswith(".4gl"):
        m = re.search(r"/topcust/([^/]+)/", remote)
        cust = m.group(1) if m else None
        braces, indent, globals_, setup, forms = [], [], [], [], []
        in_block = False
        for i, line in enumerate(lines, 1):
            if re.search(r"--start--", line, re.I):
                in_block = True
            elif re.search(r"--end--", line, re.I):
                in_block = False
            code = strip_code(line)
            if "{" in code or "}" in code:
                braces.append(i)
            if not code.strip():
                continue
            if in_block and (len(line) - len(line.lstrip(" "))) % 3:
                indent.append(i)
            if cust:
                if re.match(r"\s*GLOBALS\b", line, re.I) and "top.global" in line and TOP_GLOBAL not in line:
                    globals_.append(i)
                if any(x.upper() != cust.upper() for x in _SETUP.findall(line)):
                    setup.append(i)
                if any(not mod.startswith("c") for mod, _ in _FORM.findall(line)):
                    forms.append(i)
        add("warning", "no_brace_comments", "{ } block comments (comment out with # per line)", braces)
        add("warning", "indent_3_spaces", "Indent is not a multiple of 3 inside a --start--/--end-- block", indent)
        add("error", "top_global_path", f'In $CUST use GLOBALS "{TOP_GLOBAL}"', globals_)
        add("warning", "cl_setup_module", f'cl_setup() module is not "{(cust or "").upper()}"', setup)
        add("info", "with_form_module", "WITH FORM uses a standard form (fine unless the form was customised)", forms)
        header_end = next((idx for idx, l in enumerate(lines) if _HEADER_END.match(l)), len(lines))
        if cust and not any(_HEADER.search(l) for l in lines[:header_end]):
            add("warning", "header_comment", "No '# Modify.........:' / '# Date & Author..:' note before DATABASE/GLOBALS", [1])
    elif remote.endswith(".per"):
        add("warning", "control_notnull", "COMBOBOX/CHECKBOX/RADIOGROUP should be NOT NULL, REQUIRED",
            [i for i, l in enumerate(lines, 1) if _CTRL.search(strip_code(l))
             and not ("NOT NULL" in l.upper() and "REQUIRED" in l.upper())])

    n = {s: sum(x["severity"] == s for x in issues) for s in ("error", "warning", "info")}
    return {"encoding": encoding, "total_lines": len(lines) - (lines[-1] == ""), "errors": n["error"], "warnings": n["warning"],
            "issues": issues[:limit]}


def adjust_for_cust(data: bytes, std_mod: str, cust_mod: str, cust_forms: set[str]) -> tuple[bytes, list[str], list[str]]:
    """Point a standard .4gl at the custom zone. Comment lines are left alone, and WITH FORM is only
    changed for forms that exist in the custom module (otherwise the program could not open them).
    Works on latin-1 text so every other byte is preserved. Returns (data, adjustments, notes)."""
    done: list[str] = []
    notes: list[str] = []
    out = []
    for n, line in enumerate(data.decode("latin-1").split("\n"), 1):
        if not strip_code(line).strip():
            out.append(line)
            continue
        new = re.sub(r"(GLOBALS\s+[\"'])[^\"']*config/top\.global(?=[\"'])", rf"\g<1>{TOP_GLOBAL}", line, flags=re.I)
        new = re.sub(rf"(cl_setup\s*\(\s*[\"']){re.escape(std_mod)}(?=[\"'])", rf"\g<1>{cust_mod.upper()}", new, flags=re.I)

        def form(m: re.Match) -> str:
            if m.group(2).lower() != std_mod:
                return m.group(0)
            if m.group(3) in cust_forms:
                return f"{m.group(1)}{cust_mod}/42f/{m.group(3)}"
            notes.append(f"line {n}: still uses standard form {std_mod}/{m.group(3)} (no copy in {cust_mod})")
            return m.group(0)

        new = re.sub(r"(WITH\s+FORM\s+[\"'])(\w+)/42f/(\w+)", form, new, flags=re.I)
        if new != line:
            done.append(f"line {n}: {new.strip()[:120]}")
        g = re.match(r"\s*GLOBALS\s+[\"']([^\"']+)[\"']", new, re.I)
        if g and "top.global" not in g.group(1):
            notes.append(f"line {n}: check relative path in GLOBALS \"{g.group(1)}\"")
        out.append(new)
    return "\n".join(out).encode("latin-1"), done, notes
