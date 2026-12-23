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

    def test_header_comment_before_database_after_line_60(self):
        pad = b"# old header\n" * 65
        ok_src = pad + b"# Modify.........: No.FUN-2612001 261223 by AI\nDATABASE ds\nGLOBALS \"../../../tiptop/config/top.global\"\n"
        rules_ok = {i["rule"] for i in lint.lint(ok_src, "/u1/toptest/topcust/cap/4gl/x.4gl")["issues"]}
        self.assertNotIn("header_comment", rules_ok)
        bad_src = pad + b"DATABASE ds\n# Modify.........: No.FUN-2612001 261223 by AI\n"
        rules_bad = {i["rule"] for i in lint.lint(bad_src, "/u1/toptest/topcust/cap/4gl/x.4gl")["issues"]}
        self.assertIn("header_comment", rules_bad)

    def test_uses_mirror_copy_first(self):
        self.assertEqual(self.tt.lint("aap/4gl/saapt110.4gl")["checked"], "server")
        self.tt.pull("aap/4gl/saapt110.4gl")
        self.assertNotEqual(self.tt.lint("aap/4gl/saapt110.4gl")["checked"], "server")

    def test_rebuild_status(self):
        (self.top / "tmp/rebuild.01010101.out").write_text("done\n", newline="\n")
        self.assertEqual(self.tt.rebuild_status()["latest"], "done")


class ProdReads(Base):
    def test_every_read_needs_allow_prod(self):
        (self.tmp / "topprod/tiptop/aap/4gl/x.4gl").write_bytes(b"MAIN\nEND MAIN\n")
        (self.tmp / "topprod/tiptop/tmp/rebuild.01010101.out").write_text("done\n", newline="\n")
        f = "aap/4gl/x.4gl"
        calls = {"list_modules": (), "find": ("x",), "grep": ("MAIN", ), "read": (f,), "pull": (f,), "diff": (f,), "lint": (f,),
                 "shell": ("ls",), "rebuild_status": (), "rebuild": (), "sql": ("select 1 from dual",), "table": ("apa_file",),
                 "program": ("aapt110",), "dictionary": ("module",)}
        for fn, args in calls.items():
            with self.assertRaisesRegex(TiptopError, "allow_prod", msg=fn):
                getattr(self.tt, fn)(*args, env_name="topprod")
        with self.assertRaisesRegex(TiptopError, "allow_prod"):
            self.tt.read(f"{self.base}/topprod/tiptop/{f}")  # env taken from the path
        self.assertEqual(self.conn.scripts, [])
        db = ("sql", "table", "program", "dictionary")
        for fn, args in calls.items():
            if fn not in db:
                getattr(self.tt, fn)(*args, env_name="topprod", allow_prod=True)
        self.tt._sh = lambda env, body, timeout=None: (0, "__TQ_ROW__<ROW><COL>a</COL><M>aap</M><O>x</O><GAZ03>n</GAZ03><DATA_TYPE>C</DATA_TYPE></ROW>\n__TQ_END__", "")
        for fn in db:
            getattr(self.tt, fn)(*calls[fn], env_name="topprod", allow_prod=True)

    def test_every_env_read_tool_has_the_parameter(self):
        exempt = {"info", "status", "backups", "push", "patch", "build", "compile", "link", "compile_form", "copy_to_cust", "compile_schema"}
        for t in TOOLS:
            if "env" in t["args"] and t["name"] not in exempt:
                self.assertIn("allow_prod", t["args"], t["name"])

    def test_shell_references(self):
        prod = EnvCfg("topprod", "/u1/usr/profile/profile.topprod", "/u1/topprod", False, True)
        for c in ("ls /u1/topprod/x", "P=topprod; ls /u1/$P", "ls /u1/top*/tiptop", "ls /u1/*/topcust", "cat /u1/top{std,prod}/x",
                  "ls /*/topp???", ". /u1/usr/profile/profile.topprod"):
            self.assertTrue(ops._mentions_env(c, prod), c)
        for c in ("ls /u1/toptest/*", "ls /u1/toptest/topcust/c*/4gl", "ls /u1/tops*/x", "ls /tmp/*", "grep -n a $CUST/cap/4gl/*.4gl"):
            self.assertFalse(ops._mentions_env(c, prod), c)
        with self.assertRaisesRegex(TiptopError, "allow_prod"):
            self.tt.shell(f"P=topprod; ls {self.base}/$P")

    def test_writes_still_work_when_user_enables_prod(self):
        self.tt.cfg.envs["topprod"].writable = True
        (self.tmp / "topprod/topcust/cap/4gl").mkdir()
        (self.tmp / "topprod/topcust/cap/4gl/x.4gl").write_bytes(b"MAIN\nEND MAIN\n")
        self.assertTrue(self.tt.patch("cap/4gl/x.4gl", "END MAIN", "#x\nEND MAIN", "topprod")["changed"])


class Merged(Base):
    def put(self, name, data):
        p = self.cust / "cap/4gl" / name
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(data)
        return p

    def test_big5(self):
        data = "# 測試註解\nMAIN\nEND MAIN\n".encode("cp950")
        p, f = self.put("b.4gl", data), "cap/4gl/b.4gl"
        r = self.tt.read(f)
        self.assertEqual(r["encoding"], "cp950")
        self.assertIn("測試註解", r["content"])
        self.assertIn("cp950", self.tt.pull(f)["encoding"])
        local = self.tt.local_path(*self.tt.resolve(f))
        self.assertEqual(local.read_bytes(), data)
        issue = next(i for i in self.tt.lint(f)["issues"] if i["rule"] == "encoding")
        self.assertEqual((issue["severity"], issue["lines"]), ("error", [1]))
        with self.assertRaisesRegex(TiptopError, "not UTF-8"):
            self.tt.patch(f, "END MAIN", "X")
        self.assertNotIn("warning", self.tt.diff(f))
        local.write_bytes(data.decode("cp950").encode("utf-8"))
        self.assertIn("Encoding differs", self.tt.diff(f)["warning"])
        self.assertEqual(p.read_bytes(), data)

    def test_remote_backup_keeps_first_version_of_the_day(self):
        import datetime as dt
        p, f = self.put("r.4gl", b"MAIN\nEND MAIN\n"), "cap/4gl/r.4gl"
        bak = p.with_name(f"r_{dt.datetime.now():%y%m%d}")
        self.tt.cfg.remote_backup_default = False
        self.assertNotIn("remote_backup", self.tt.patch(f, "END MAIN", "#1\nEND MAIN"))
        self.assertFalse(bak.exists())
        self.tt.cfg.remote_backup_default = True
        self.assertTrue(self.tt.patch(f, "#1", "#2")["remote_backup"].endswith(bak.name))
        self.assertIn("already existed", self.tt.patch(f, "#2", "#3")["remote_backup_note"])
        self.assertIn(b"#1", bak.read_bytes())
        self.assertIn(b"#3", p.read_bytes())
        self.assertNotIn("remote_backup", self.tt.patch(f, "#3", "#4", remote_backup=False))

    def test_list_modules(self):
        res = self.tt.list_modules()
        self.assertEqual(res["topcust"], ["cap"])
        self.assertIn("aap", res["tiptop"])
        self.assertNotIn("tiptop", self.tt.list_modules(scope="cust"))

    def test_lib_link_checks_42x(self):
        x = self.top / "lib/42m/lib.42x"
        x.parent.mkdir(parents=True)
        rl2 = self.tmp / "toptest/bin/r.l2"

        def run(script):
            rl2.write_text("#!/bin/sh\n" + script + "\n", newline="\n")
            return self.tt.link(["lib"])["results"][0]
        r = run("echo done")
        self.assertFalse(r["success"])
        self.assertIn("missing", r["error"])
        r = run("echo x > $TOP/lib/42m/lib.42x")
        self.assertTrue(r["success"])
        self.assertNotIn("warning", r)
        import os
        os.utime(x, (1, 1))
        r = run("echo done")
        self.assertTrue(r["success"])
        self.assertIn("not rewritten", r["warning"])
        self.assertEqual(r["output"], "done")


class GitHubFeatures(Base):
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

    def test_sql_functions_and_hints_are_allowed(self):
        v = ops._validate_readonly_sql
        self.assertEqual(v("select replace(a,'x','y') from t"), "select replace(a,'x','y') from t")
        self.assertIn("/*+ index(t i) */", v("select /*+ index(t i) */ 1 from t /* note */"))
        for bad in ("select 1 from t replace view", "with a as (select 1 from dual) delete from t"):
            with self.assertRaises(TiptopError, msg=bad):
                v(bad)

    def test_sqlplus_script(self):
        f = ops._sqlplus_text
        self.assertEqual(f("select a\n\n/\nb -\n1,\n#c from t"), "select a /\nb - 1, #c from t")
        for bad in ("select '\n__SQL_EOF__\ntouch x\n' from t", "select " + "a," * 1300 + "b from t"):
            with self.assertRaises(TiptopError):
                f(bad)
        (self.tmp / "fgl").write_text('dbi.database.ds.username = "u1"\ndbi.database.ds.password="s3cret"\ndbi.database.ds.source="db"\n', newline="\n")
        with (self.tmp / "profile.toptest").open("a", newline="\n") as fh:
            fh.write(f"FGLPROFILE={self.base}/fgl; export FGLPROFILE\n")
        sp = self.tmp / "toptest/bin/sqlplus"

        def run(script):
            sp.write_text(f'#!/bin/sh\necho "$@" > {self.base}/args; cat > {self.base}/stdin\n{script}\n', newline="\n")
            sp.chmod(0o755)
            return self.tt.sql("select 'x&y' a from dual", engine="sqlplus")
        self.assertEqual(run("echo A; echo x")["result"], "A\nx")
        self.assertNotIn("s3cret", (self.tmp / "args").read_text())
        stdin = (self.tmp / "stdin").read_text()
        self.assertIn("CONNECT u1/s3cret@db", stdin)
        self.assertIn("SET DEFINE OFF", stdin)
        self.assertIn("select 'x&y' a from dual", stdin)
        for script in ("echo ORA-00942: no table; exit 1", "echo 'SP2-0640: Not connected'"):
            with self.assertRaisesRegex(TiptopError, "SQL error"):
                run(script)

    def test_link_modules_links_programs_only(self):
        d = self.cust / "cap/4gl"
        d.mkdir()
        for n in ("capt110", "scapt110"):
            (d / f"{n}.4gl").write_bytes(b"\n")
        (self.tmp / "toptest/bin/r.l2").write_text("#!/bin/sh\necho Link successfully\n", newline="\n")
        self.tt._sql_xml = lambda env, w, lim: {"rows": [{"gal01": "capt110"}]}
        r = self.tt.rebuild(mode="link_modules", modules=["cap"])
        self.assertTrue(r["success"], r)
        self.assertEqual([x["name"] for x in r["results"]], ["capt110"])
        self.assertEqual(r["skipped_not_programs"], {"cap": ["scapt110"]})

    def test_compile_modules(self):
        for sub, n in (("4gl", "a.4gl"), ("4fd", "f.4fd"), ("per", "f.per"), ("per", "p.per")):
            (self.cust / "cap" / sub).mkdir(exist_ok=True)
            (self.cust / "cap" / sub / n).write_bytes(b"x\n")
        (self.cust / "cap/42m").mkdir()
        b = self.tmp / "toptest/bin"
        (b / "r.c2").write_text("#!/bin/sh\necho x > ../42m/cap_$1.42m\n", newline="\n")
        for n in ("r.f2.4fd", "r.f2.per"):
            (b / n).write_text("#!/bin/sh\necho x > ../42f/$1.42f\n", newline="\n")
        r = self.tt.rebuild(mode="compile_modules", modules=["cap"])
        self.assertTrue(r["success"], r)
        self.assertEqual([(x["type"], x["name"]) for x in r["results"]], [("4gl", "a"), ("4fd", "f"), ("per", "p")])

    def test_find_and_global_copy(self):
        (self.top / "aap/4gl/x.global").write_bytes(b"GLOBALS\n")
        self.assertEqual(len(self.tt.find("x")["files"]), 1)
        self.tt.copy_to_cust("aap/4gl/x.global")
        self.assertEqual((self.cust / "cap/4gl/x.global").read_bytes(), b"GLOBALS\n")


if __name__ == "__main__":
    unittest.main()
