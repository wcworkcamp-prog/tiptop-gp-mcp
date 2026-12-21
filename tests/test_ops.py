"""Offline tests: every remote script runs in the local Git Bash against a throw-away fake AP tree.

    python -m unittest discover tests
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiptop_dev import config, lint, ops  # noqa: E402
from tiptop_dev.config import EnvCfg, TiptopError  # noqa: E402
from tiptop_dev.tools import TOOLS  # noqa: E402

_GIT = shutil.which("git")
BASH = next((str(p) for up in (Path(_GIT).parents if _GIT else []) for p in [up / "bin" / "bash.exe"] if p.is_file()),
            None) or shutil.which("bash")

STD_4GL = (b'# Prog. Version..: 5.0\r\nGLOBALS "../../config/top.global"\r\nMAIN\r\n   IF (NOT cl_setup("AAP")) THEN\r\n'
           b'#  OPEN WINDOW w WITH FORM "aap/42f/aapt110"\r\n   OPEN WINDOW w WITH FORM "aap/42f/aapt110"\r\n'
           b'   OPEN WINDOW w WITH FORM "aap/42f/aapt120"\r\nEND MAIN\r\n')


class LocalConn:
    def __init__(self):
        self.scripts = []

    def run(self, script, timeout=None):
        self.scripts.append(script)
        p = subprocess.run([BASH, "-s"], input=script.encode(), capture_output=True, timeout=60)
        return p.returncode, p.stdout, p.stderr

    def close(self):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.gettempdir()).resolve() / f"tt{uuid.uuid4().hex}"  # no "_": backup names use "__"
        self.tmp.mkdir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        base = "/" + self.tmp.drive[0].lower() + self.tmp.as_posix()[2:] if self.tmp.drive else str(self.tmp)
        cfg = config.load()
        cfg.work_dir, cfg.backup_dir, cfg.log_dir = (self.tmp / d for d in ("work", "backups", "logs"))
        cfg.remote_helper_dir = f"{base}/helper"
        cfg.envs = {n: EnvCfg(n, f"{base}/profile.{n}", f"{base}/{n}", n == "toptest", n == "topprod") for n in ("toptest", "topprod")}
        for n in cfg.envs:
            for d in ("tiptop/aap/4gl", "tiptop/aap/4fd", "tiptop/schema", "tiptop/tmp", "tiptop/config", "topcust/cap/42f", "bin"):
                (self.tmp / n / d).mkdir(parents=True)
            (self.tmp / f"profile.{n}").write_text(
                f"TOP={base}/{n}/tiptop; CUST={base}/{n}/topcust; FGLDBPATH=$TOP/schema; PATH={base}/{n}/bin:$PATH\n"
                "export TOP CUST FGLDBPATH PATH\n", newline="\n")
        self.top, self.cust = self.tmp / "toptest/tiptop", self.tmp / "toptest/topcust"
        (self.top / "aap/4gl/saapt110.4gl").write_bytes(STD_4GL)
        self.base, self.conn = base, LocalConn()
        self.tt = ops.Tiptop(cfg, self.conn)
        self.tt.link_targets = lambda module, obj, env=None: ["aapt110"]


class Guards(Base):
    def test_shell_denylist(self):
        for c in ("rm x", "/bin/rm x", "ls | xargs /bin/rm", "mkdir x", "r.s2 ds", "rebuild c", "echo a > f", "echo a 1> f",
                  "echo a >> f", "ls 2>/dev/null > f", "find . -delete", "find . -exec rm {} \\;", "perl -e 'unlink q(x)'",
                  "sed -n -i s/a/b/ f", "echo a &>f"):
            self.assertTrue(ops._SHELL_DENY.search(c), c)
        for c in ("ls -l 2>/dev/null", "ls >/dev/null 2>&1", "grep -n foo $CUST/cap/4gl/x.4gl | head", "sed -n 1,5p f",
                  "echo hi >&2", "find . -name '*.4gl' -mtime -3", "cat $TOP/ora/bin/r.s2", "fglrun -V", "tail -5 $TOP/tmp/rebuild.err"):
            self.assertFalse(ops._SHELL_DENY.search(c), c)

    def test_shell_write_only_on_writable_env(self):
        for env, cmd in (("topprod", "touch /tmp/x"), ("toptest", f"touch {self.base}/topprod/x"),
                         ("toptest", f". {self.base}/profile.topprod; touch x")):
            with self.assertRaises(TiptopError):
                self.tt.shell(cmd, env, allow_write=True)
        self.assertEqual(self.conn.scripts, [])
        self.assertEqual(self.tt.shell("touch $CUST/ok", allow_write=True)["exit_code"], 0)
        self.assertTrue((self.cust / "ok").exists())

    def test_std_is_protected(self):
        self.tt.pull("aap/4gl/saapt110.4gl")
        for call in (lambda: self.tt.push("aap/4gl/saapt110.4gl"), lambda: self.tt.build("aap/4gl/saapt110.4gl"),
                     lambda: self.tt.patch("aap/4gl/saapt110.4gl", "MAIN", "X"), lambda: self.tt.compile(module="aap", prog="x"),
                     lambda: self.tt.compile_form(module="aap", form="x"), lambda: self.tt.push("cust:../tiptop/aap/4gl/saapt110.4gl")):
            with self.assertRaisesRegex(TiptopError, "standard"):
                call()
        self.tt.patch("aap/4gl/saapt110.4gl", "END MAIN", "#x\nEND MAIN", allow_std=True)
        self.assertIn(b"#x\r\nEND MAIN\r\n", (self.top / "aap/4gl/saapt110.4gl").read_bytes())

    def test_resolve(self):
        for spec, want in (("config/top.global", "tiptop/config/top.global"), ("std:config/a", "tiptop/config/a"),
                           ("cust:config/a", "topcust/config/a"), ("cap/4gl/a.4gl", "topcust/cap/4gl/a.4gl")):
            self.assertEqual(self.tt.resolve(spec)[1], f"{self.base}/toptest/{want}")

    def test_schemas_match_functions(self):
        import inspect
        for t in TOOLS:
            params = inspect.signature(getattr(ops.Tiptop, t["fn"])).parameters
            self.assertEqual(set(t["args"]), set(t["schema"]["properties"]), t["name"])
            self.assertLessEqual(set(t["args"].values()), set(params), t["name"])


class CopyToCust(Base):
    DST = "cap/4gl/saapt110.4gl"

    def test_new_copy_then_edit(self):
        (self.cust / "cap/42f/aapt110.42f").write_text("x")
        res = self.tt.copy_to_cust("aap/4gl/saapt110.4gl")
        got = (self.cust / self.DST).read_bytes()
        self.assertEqual(got.count(b"\r\n"), got.count(b"\n"))
        self.assertIn(b'GLOBALS "../../../tiptop/config/top.global"', got)
        self.assertIn(b'cl_setup("CAP")', got)
        self.assertIn(b'#  OPEN WINDOW w WITH FORM "aap/42f/aapt110"', got)
        self.assertIn(b'   OPEN WINDOW w WITH FORM "cap/42f/aapt110"', got)
        self.assertIn(b'WITH FORM "aap/42f/aapt120"', got)
        self.assertEqual((len(res["adjustments"]), len(res["notes"])), (3, 1))
        self.assertEqual(res["still_linked_to_standard"], ["aapt110"])
        self.assertEqual((self.top / "aap/4gl/saapt110.4gl").read_bytes(), STD_4GL)
        self.tt.patch(self.DST, "MAIN\n   IF", "MAIN\n   #x\n   IF")  # multi-line match in a CRLF file
        got = (self.cust / self.DST).read_bytes()
        self.assertIn(b"MAIN\r\n   #x\r\n   IF", got)
        self.assertEqual(got.count(b"\r\n"), got.count(b"\n"))

    def test_existing_copy(self):
        (self.cust / "cap/4gl").mkdir()
        (self.cust / self.DST).write_bytes(b"custom\n")
        with self.assertRaisesRegex(TiptopError, "already exists"):
            self.tt.copy_to_cust("aap/4gl/saapt110.4gl")
        self.tt.pull(self.DST)
        local = self.tt.local_path(*self.tt.resolve(self.DST))
        local.write_bytes(b"my edit\n")
        with self.assertRaisesRegex(TiptopError, "unpushed"):
            self.tt.copy_to_cust("aap/4gl/saapt110.4gl", overwrite=True)
        local.write_bytes(b"custom\n")
        res = self.tt.copy_to_cust("aap/4gl/saapt110.4gl", overwrite=True)
        self.assertEqual(Path(res["push"]["backup"]).read_bytes(), b"custom\n")
        self.tt.restore(res["push"]["backup"])
        self.assertEqual((self.cust / self.DST).read_bytes(), b"custom\n")

    def test_refusals(self):
        for args in (("aap/4gl/none.4gl",), ("cap/4gl/x.4gl",), ("std:config/top.global",), ("aap/4gl/saapt110.4gl", "aap"),
                     ("aap/4gl/saapt110.4gl", "cxx"), ("aap/4gl/saapt110.4gl", None, "topprod")):
            with self.assertRaises(TiptopError, msg=str(args)):
                self.tt.copy_to_cust(*args)


class Schema(Base):
    OLD = b"".join(b"apa_file^apa%02d^201^2^1^\n" % i for i in range(20))

    def run_with(self, script):
        (self.top / "schema/ds.sch").write_bytes(self.OLD)
        (self.top / "schema/ds_idx.sch").write_bytes(b"other")
        (self.tmp / "toptest/bin/r.s2").write_text("#!/bin/sh\ncd $FGLDBPATH; rm -f $1.*\n" + script, newline="\n")
        return self.tt.compile_schema(table="apa_file")

    def test_success(self):
        res = self.run_with("i=0; while [ $i -lt 21 ]; do echo \"apa_file^new$i^1^1^1^\" >> $1.sch; i=$((i+1)); done; echo ...... Successful.")
        self.assertTrue(res["success"], res)
        self.assertEqual((res["columns_before"], res["columns_after"], len(res["table"]["columns_in_schema"])), (20, 21, 21))

    def test_failures_restore_old_schema(self):
        for script in ("echo ...... Failed.; exit 1", "echo a^b > $1.sch; echo Successful."):
            res = self.run_with(script)
            self.assertFalse(res["success"])
            self.assertTrue(res["schema_restored"], res)
            self.assertEqual((self.top / "schema/ds.sch").read_bytes(), self.OLD)

    def test_refused_on_prod(self):
        with self.assertRaises(TiptopError):
            self.tt.compile_schema("topprod")


class Lint(Base):
    def test_rules(self):
        src = (b'GLOBALS "../../config/top.global"\nMAIN\n\tLET a = "{x}"  # {ok}\n{ old }\n'
               b'#T1 --start--\n  LET a = 1\n   LET b = 1\n#T1 --end----\n  LET c = 1\n   IF (NOT cl_setup("AAP")) THEN\n')
        got = {i["rule"]: i["lines"] for i in lint.lint(src, "/u1/toptest/topcust/cap/4gl/x.4gl")["issues"]}
        self.assertEqual(got, {"no_tabs": [3], "no_brace_comments": [4], "indent_3_spaces": [6], "top_global_path": [1],
                               "cl_setup_module": [10], "header_comment": [1]})

    def test_uses_mirror_copy_first(self):
        self.assertEqual(self.tt.lint("aap/4gl/saapt110.4gl")["checked"], "server")
        self.tt.pull("aap/4gl/saapt110.4gl")
        self.assertNotEqual(self.tt.lint("aap/4gl/saapt110.4gl")["checked"], "server")

    def test_rebuild_status(self):
        (self.top / "tmp/rebuild.01010101.out").write_text("done\n", newline="\n")
        self.assertEqual(self.tt.rebuild_status()["latest"], "done")


class Enhancements(Base):
    def test_cp950_read_diff_lint(self):
        big5 = "# 測試註解\nMAIN\n   DISPLAY 'OK'\nEND MAIN\n".encode("cp950")
        p = self.cust / "cap/4gl/big5test.4gl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(big5)
        r = self.tt.read("cap/4gl/big5test.4gl")
        self.assertEqual(r["encoding"], "cp950")
        self.assertIn("測試註解", r["content"])
        pl = self.tt.pull("cap/4gl/big5test.4gl")
        self.assertIn("cp950", pl["encoding"])
        d = self.tt.diff("cap/4gl/big5test.4gl")
        self.assertEqual(d["encoding"], "cp950")
        ln = self.tt.lint("cap/4gl/big5test.4gl")
        self.assertEqual(ln["encoding"], "cp950")
        with self.assertRaisesRegex(TiptopError, "not UTF-8"):
            self.tt.patch("cap/4gl/big5test.4gl", "OK", "NO")

    def test_remote_yymmdd_backup(self):
        import datetime as dt
        p = self.cust / "cap/4gl/rbak.4gl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"MAIN\nEND MAIN\n")
        self.tt.pull("cap/4gl/rbak.4gl")
        res = self.tt.patch("cap/4gl/rbak.4gl", "END MAIN", "#x\nEND MAIN", remote_backup=True)
        expected = f"rbak_{dt.datetime.now():%y%m%d}"
        self.assertTrue((p.parent / expected).is_file())
        self.assertEqual((p.parent / expected).read_bytes(), b"MAIN\nEND MAIN\n")
        self.assertTrue(res["remote_backup"].endswith(expected))

    def test_topprod_read_protection(self):
        for fn in (
            lambda: self.tt.sql("select 1 from dual", "topprod"),
            lambda: self.tt.table("apa_file", "topprod"),
            lambda: self.tt.program("aapt110", "topprod"),
            lambda: self.tt.dictionary("module", "AAP", "topprod"),
            lambda: self.tt.shell("ls", "topprod"),
            lambda: self.tt.shell(f"ls {self.base}/topprod", "toptest"),
        ):
            with self.assertRaisesRegex(TiptopError, "allow_prod"):
                fn()

    def test_sql_validation_and_wide_fallback(self):
        for bad in ("DELETE FROM x", "SELECT 1; SELECT 2", "SELECT * FROM x FOR UPDATE", "SELECT dbms_lock.sleep(1) FROM dual"):
            with self.assertRaises(TiptopError, msg=bad):
                ops._validate_readonly_sql(bad)
        self.assertEqual(ops._validate_readonly_sql("SELECT 'DELETE; -- ' AS s FROM dual;"), "SELECT 'DELETE; -- ' AS s FROM dual")
        # Simulate wide row XML overflow -> auto fallback to sqlplus
        self.tt._sql_xml = lambda env, w, lim: (_ for _ in ()).throw(TiptopError("XML_ROW_OVERFLOW: truncated"))
        self.tt._run_sqlplus = lambda env, w, prefer_ro=True: "COL1 | COL2\n1 | 2"
        res = self.tt.sql("select 1 from dual", engine="auto")
        self.assertEqual(res["engine"], "sqlplus")
        self.assertIn("fallback_reason", res)
        self.assertIn("COL1", res["result"])

    def test_rebuild_guards_and_list_modules(self):
        (self.cust / "cap/4gl").mkdir(parents=True, exist_ok=True)
        mods = self.tt.list_modules()
        self.assertIn("cap", mods["topcust"])
        self.assertIn("aap", mods["tiptop"])
        with self.assertRaisesRegex(TiptopError, "confirm_destructive"):
            self.tt.rebuild(mode="full_rebuild", modules=["cap"])
        with self.assertRaisesRegex(TiptopError, "standard"):
            self.tt.rebuild(mode="compile_modules", modules=["aap"])
        with self.assertRaisesRegex(TiptopError, "read-only"):
            self.tt.rebuild(mode="compile_modules", modules=["cap"], env_name="topprod")


if __name__ == "__main__":
    unittest.main()
