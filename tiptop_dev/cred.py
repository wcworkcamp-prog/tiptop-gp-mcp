"""SSH password storage encrypted with Windows DPAPI (only this Windows user can decrypt it).

Lookup order: env var TIPTOP_PASS -> %APPDATA%\\tiptop-claude\\credential.bin.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
from pathlib import Path

from .config import TiptopError

CRED_FILE = Path(os.environ.get("APPDATA", str(Path.home()))) / "tiptop-claude" / "credential.bin"
_ENTROPY = b"tiptop-claude-dev-v1"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _Blob:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _crypt(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    out = _Blob()
    inp, ent = _blob(data), _blob(_ENTROPY)
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(inp), None, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out))  # UI_FORBIDDEN
    if not ok:
        raise TiptopError(f"DPAPI {'encrypt' if protect else 'decrypt'} failed (error {ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def save_password(password: str) -> Path:
    CRED_FILE.parent.mkdir(parents=True, exist_ok=True)
    CRED_FILE.write_bytes(_crypt(password.encode("utf-8"), True))
    return CRED_FILE


def load_password() -> str:
    env = os.environ.get("TIPTOP_PASS")
    if env:
        return env
    if CRED_FILE.is_file():
        return _crypt(CRED_FILE.read_bytes(), False).decode("utf-8")
    raise TiptopError(
        "No TIPTOP SSH credential stored. Run once in a terminal:  python tiptop.py setup"
    )


def import_from_antigravity() -> Path:
    """Copy the password from Antigravity's mcp_config.json into the DPAPI store."""
    cfg = Path.home() / ".gemini" / "config" / "mcp_config.json"
    data = json.loads(cfg.read_text(encoding="utf-8"))
    for srv in data.get("mcpServers", {}).values():
        pw = srv.get("env", {}).get("TIPTOP_PASS")
        if pw:
            return save_password(pw)
    raise TiptopError(f"No TIPTOP_PASS found in {cfg}")
