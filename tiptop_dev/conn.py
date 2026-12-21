"""SSH transport over PuTTY plink with connection sharing.

One long-lived "upstream" plink (-share -N) holds the authenticated SSH session; every command
runs as a "downstream" plink that reuses it, so there is no handshake/auth per call and the
password is never put on a command line (it goes through a short-lived -pwfile that is deleted
as soon as the upstream is connected). The server is OpenSSH 3.9 on RHEL 4, which plink handles.
"""

from __future__ import annotations

import atexit
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import cred
from .config import Config, TiptopError

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Connection:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._upstream: subprocess.Popen | None = None
        self._lock = threading.Lock()
        atexit.register(self.close)

    # -- plumbing ---------------------------------------------------------------
    def _base(self) -> list[str]:
        if not Path(self.cfg.plink).is_file():
            raise TiptopError(f"plink not found at {self.cfg.plink} (set 'plink' in tiptop.config.json)")
        args = [self.cfg.plink, "-ssh", "-batch", "-noagent", "-share"]
        if self.cfg.hostkey:
            args += ["-hostkey", self.cfg.hostkey]
        return args + [f"{self.cfg.user}@{self.cfg.host}"]

    def _probe(self) -> bool:
        try:
            p = subprocess.run(
                self._base() + ["echo __tiptop_ok__"],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=15, creationflags=_NO_WINDOW,
            )
            return b"__tiptop_ok__" in p.stdout
        except subprocess.TimeoutExpired:
            return False

    def _start_upstream(self) -> None:
        password = cred.load_password()
        fd, pwfile = tempfile.mkstemp(prefix="tt_", suffix=".pw")
        last_err = ""
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(password)
            errlog = tempfile.TemporaryFile()
            self._upstream = subprocess.Popen(
                self._base() + ["-pwfile", pwfile, "-N"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errlog,
                creationflags=_NO_WINDOW,
            )
            deadline = time.time() + 30
            while time.time() < deadline:
                if self._upstream.poll() is not None:
                    errlog.seek(0)
                    last_err = errlog.read().decode("utf-8", "replace").strip()
                    break
                if self._probe():
                    return
                time.sleep(0.5)
        finally:
            try:
                os.remove(pwfile)
            except OSError:
                pass
        self.close()
        raise TiptopError(f"Could not open SSH session to {self.cfg.host}: {last_err or 'timed out'}")

    def ensure(self) -> None:
        with self._lock:
            if self._upstream and self._upstream.poll() is None:
                return
            if self._probe():  # an upstream left by an earlier process is still usable
                return
            self._start_upstream()

    def close(self) -> None:
        if self._upstream and self._upstream.poll() is None:
            self._upstream.terminate()
            try:
                self._upstream.wait(5)
            except subprocess.TimeoutExpired:
                self._upstream.kill()
        self._upstream = None

    # -- public -----------------------------------------------------------------
    def run(self, script: str, timeout: int | None = None) -> tuple[int, bytes, bytes]:
        """Run a ksh script on the server (fed on stdin). Returns (rc, stdout, stderr) as bytes."""
        timeout = timeout or self.cfg.command_timeout
        payload = script.replace("\r\n", "\n").encode("utf-8")
        for attempt in (1, 2):
            self.ensure()
            try:
                p = subprocess.run(
                    self._base() + ["ksh -s"], input=payload, capture_output=True,
                    timeout=timeout, creationflags=_NO_WINDOW,
                )
            except subprocess.TimeoutExpired as exc:
                raise TiptopError(f"Remote command timed out after {timeout}s") from exc
            transport_fail = p.returncode != 0 and not p.stdout and (
                b"FATAL" in p.stderr.upper() or b"authentication" in p.stderr.lower()
                or b"connection" in p.stderr.lower()
            )
            if transport_fail and attempt == 1:
                self.close()
                continue
            return p.returncode, p.stdout, p.stderr
        raise TiptopError("unreachable")
