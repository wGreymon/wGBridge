from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from scripts.build_skill import ROOT, build


class SkillTests(unittest.TestCase):
    def test_portable_skill(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            bundle = build(path / "skill.zip")
            with ZipFile(bundle) as archive:
                self.assertIsNone(archive.testzip())
                self.assertIn("wgbridge/SKILL.md", archive.namelist())
                self.assertIn("wgbridge/references/ROADMAP.md", archive.namelist())
                for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
                    self.assertEqual(archive.read("wgbridge/references/" + name), (ROOT / name).read_bytes())
                self.assertIn("wgbridge/scripts/wgbridge/channel/host.cjs", archive.namelist())
                self.assertIn("wgbridge/scripts/wgbridge/channel/package-lock.json", archive.namelist())
                self.assertIn("wgbridge/references/examples/pilot.example.json", archive.namelist())
                self.assertFalse(any(n.endswith(("/config.json", ".sqlite3", ".pyc"))
                                     for n in archive.namelist()))
                archive.extractall(path)
                for binary in ("wgbridge", "wgbridge-proxy"):
                    name = "wgbridge/scripts/bin/" + binary
                    mode = archive.getinfo(name).external_attr >> 16
                    self.assertTrue(mode & 0o100)
                    (path / name).chmod(mode & 0o777)

            def run(command, arg):
                # Isolated interpreter: no checkout on sys.path and no installed package.
                return subprocess.run([sys.executable, "-IS", path / "wgbridge/scripts/bin" / command,
                                       arg], cwd=path, text=True, capture_output=True,
                                      timeout=10, check=True).stdout

            self.assertIn("wgbridge-proxy", run("wgbridge-proxy", "--version"))
            demo = run("wgbridge", "demo")
            self.assertIn("确认派单 1", demo)
            self.assertIn("模拟对话 · qa", demo)
            self.assertEqual(demo.count("[done]"), 2)
