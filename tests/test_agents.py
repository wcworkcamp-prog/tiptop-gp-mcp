"""Offline tests for install/export; everything is written to a temporary home folder."""

import json
import shutil
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiptop_dev import agents  # noqa: E402
from tiptop_dev.config import TiptopError  # noqa: E402


class Agents(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)

    def put(self, rel, data):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def test_codex_keeps_other_settings(self):
        src = ('# 註解\r\nmodel = "x"\r\n[mcp_servers]\r\n[mcp_servers.tiptop]\r\ncommand = "old"\r\n[mcp_servers.tiptop.env]\r\nA = "1"\r\n'
               '[mcp_servers.tiptop-ap]\r\ncommand = "keep"\r\n[projects.\'d:\\a\']\r\ntrust_level = "trusted"\r\n').encode()
        p = self.put(".codex/config.toml", src)
        out = "\n".join(agents.install(["codex"], home=self.home))
        raw = p.read_bytes()
        got = tomllib.loads(raw.decode())
        self.assertEqual(got["mcp_servers"]["tiptop"]["args"], [str(agents.ROOT / "tiptop.py"), "mcp"])
        self.assertNotIn("A", got["mcp_servers"]["tiptop"].get("env", {}))
        self.assertEqual(got["mcp_servers"]["tiptop-ap"], {"command": "keep"})
        self.assertEqual(got["projects"]["d:\\a"], {"trust_level": "trusted"})
        self.assertIn("# 註解", raw.decode())
        self.assertEqual(raw.count(b"\r\n"), raw.count(b"\n"))
        self.assertIn("WARNING", out)
        self.assertEqual(next(p.parent.glob("*.bak.*")).read_bytes(), src)
        self.assertIn("unchanged", agents.install(["codex"], home=self.home)[1])

    def test_json_agents(self):
        self.put(".claude/x", b"")
        p = self.put(".claude.json", '{"a": "中", "mcpServers": {"o": {"command": "c"}}}'.encode())
        g = self.put(".gemini/config/mcp_config.json", b"")
        agents.install(["all"], home=self.home)
        got = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual((got["a"], got["mcpServers"]["o"], got["mcpServers"]["tiptop"]["type"]), ("中", {"command": "c"}, "stdio"))
        self.assertIn("tiptop", json.loads(g.read_text(encoding="utf-8"))["mcpServers"])
        self.assertFalse((self.home / ".codex").exists())
        skill = (self.home / ".gemini/config/skills/tiptop-4gl/SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill.startswith("---\nname: tiptop-4gl\n"))
        self.assertIn(str(agents.ROOT), skill)

    def test_broken_or_dry_run_changes_nothing(self):
        p = self.put(".claude.json", b"{broken")
        with self.assertRaises(TiptopError):
            agents.install(["claude-code"], home=self.home)
        self.assertEqual(p.read_bytes(), b"{broken")
        agents.install(["codex"], dry=True, home=self.home)
        self.assertFalse((self.home / ".codex").exists())

    def test_export_contents(self):
        z = agents.export(str(self.home / "p.zip"))
        names = zipfile.ZipFile(z).namelist()
        for need in ("tiptop.py", "INSTALL.md", "AGENTS.md", ".claude/skills/tiptop-4gl/SKILL.md", "tiptop_dev/remote/tq.4gl"):
            self.assertIn("tiptop-mcp/" + need, names)
        self.assertFalse([n for n in names if any(x in n for x in ("work/", "backups/", "logs/", "settings.local", "credential", "__pycache__"))])

    def test_export_for_other_host(self):
        z = zipfile.ZipFile(agents.export(str(self.home / "p.zip"), "192.0.2.7", "other-ap"))
        old = json.loads((agents.ROOT / "tiptop.config.json").read_text(encoding="utf-8"))
        cfg = json.loads(z.read("tiptop-mcp/tiptop.config.json"))
        self.assertEqual(cfg, old | {"host": "192.0.2.7", "hostkey": ""})
        skill = z.read("tiptop-mcp/.claude/skills/tiptop-4gl/SKILL.md")
        self.assertIn(b"192.0.2.7 (other-ap)", skill)
        self.assertNotIn(b"(tiptop-ap)", skill)
        for n in z.namelist():
            self.assertNotIn(old["host"].encode(), z.read(n), n)


if __name__ == "__main__":
    unittest.main()
