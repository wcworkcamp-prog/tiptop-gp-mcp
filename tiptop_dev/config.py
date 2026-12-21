"""Project configuration (tiptop.config.json at the project root). No secrets live here."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = Path(os.environ.get("TIPTOP_CONFIG", ROOT / "tiptop.config.json"))


class TiptopError(RuntimeError):
    """Connection, safety, or validation failure with a message meant for the caller."""


@dataclass
class EnvCfg:
    name: str
    profile: str
    root: str
    writable: bool
    require_allow_prod: bool = False


@dataclass
class Config:
    host: str
    user: str
    hostkey: str
    plink: str
    default_env: str
    envs: dict[str, EnvCfg]
    genero_dev: str
    remote_helper_dir: str
    work_dir: Path
    backup_dir: Path
    log_dir: Path
    remote_backup_default: bool = False
    command_timeout: int = 180
    max_output_chars: int = 60000
    raw: dict = field(default_factory=dict)

    def env(self, name: str | None) -> EnvCfg:
        name = (name or self.default_env).strip()
        if name not in self.envs:
            raise TiptopError(f"Unknown env '{name}'. Valid: {', '.join(self.envs)}")
        return self.envs[name]


def _abs(p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else ROOT / path


def _plink(configured: str) -> str:
    """The configured plink if it exists, else plink.exe from PATH (PuTTY installed elsewhere)."""
    if configured and Path(configured).is_file():
        return configured
    return shutil.which("plink") or configured


def load() -> Config:
    data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    envs = {
        k: EnvCfg(
            k,
            v["profile"],
            v["root"].rstrip("/"),
            bool(v.get("writable", False)),
            bool(v.get("require_allow_prod", k == "topprod")),
        )
        for k, v in data["envs"].items()
    }
    return Config(
        host=data["host"],
        user=data["user"],
        hostkey=data.get("hostkey", ""),
        plink=_plink(data.get("plink", "")),
        default_env=data.get("default_env", "toptest"),
        envs=envs,
        genero_dev=data.get("genero_dev", "/u1/genero.dev"),
        remote_helper_dir=data["remote_helper_dir"],
        work_dir=_abs(data.get("work_dir", "work")),
        backup_dir=_abs(data.get("backup_dir", "backups")),
        log_dir=_abs(data.get("log_dir", "logs")),
        remote_backup_default=bool(data.get("remote_backup_default", False)),
        command_timeout=int(data.get("command_timeout", 180)),
        max_output_chars=int(data.get("max_output_chars", 60000)),
        raw=data,
    )
