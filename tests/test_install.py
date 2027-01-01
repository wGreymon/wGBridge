import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from wgbridge import __version__


ROOT = Path(__file__).resolve().parents[1]
COMMANDS = ("wgbridge", "wgbridge-proxy")


class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "test home"
        self.home.mkdir()
        self.prefix = self.home / ".local"
        self.bin = self.prefix / "bin"
        self.env = dict(os.environ, HOME=str(self.home), PYTHONPATH="",
                        WGBRIDGE_CONFIG=str(self.home / ".config/wgbridge/config.json"))

    def invoke(self, *args, stdin=None, success=True):
        result = subprocess.run(args, cwd=self.home, env=self.env, text=True,
                                input=stdin, capture_output=True, timeout=30)
        self.assertEqual(result.returncode == 0, success, result.stderr or result.stdout)
        return result.stdout if success else result.stderr

    def verify_install(self):
        for name in COMMANDS:
            self.assertEqual(self.invoke(self.bin / name, "--version").strip(),
                             f"{name} {__version__}")
        self.assertEqual(self.invoke(self.bin / "wgbridge", "demo").count("[done]"), 2)

    def source(self):
        archive = self.home / "source.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for pattern in ("install.sh", "bin/wgbridge", "bin/wgbridge-proxy", "wgbridge/*.py",
                            "LICENSE", "THIRD_PARTY_NOTICES.md", "wgbridge/channel/*.json",
                            "wgbridge/channel/host.cjs", "examples/agent.py", "examples/*.example.json"):
                for path in ROOT.glob(pattern):
                    tar.add(path, "wGBridge-main/" + path.relative_to(ROOT).as_posix())
            for extra in (".wgbridge/config.json", "examples/config.json", "wgbridge/local.py",
                          "wgbridge/config.sqlite3"):
                tar.add(ROOT / "README.md", "wGBridge-main/" + extra)
        return archive

    def install(self, *args, **kwargs):
        return self.invoke("sh", "-s", "--", *args, stdin=(ROOT / "install.sh").read_text(), **kwargs)

    def test_install_upgrade_uninstall(self):
        archive = self.source()
        self.install("--archive", archive)
        self.verify_install()
        target = self.prefix / "lib/wgbridge"
        config = Path(self.env["WGBRIDGE_CONFIG"])
        self.invoke(self.bin / "wgbridge", "init", "--profile", "demo", "--chat", "oc_demo",
                    "--operator", "ou_demo")
        original = config.read_bytes()
        db = config.with_suffix(".sqlite3")
        db.write_bytes(b"local state")
        self.install("--archive", archive)
        self.verify_install()
        self.invoke("sh", target / "install.sh", "--uninstall")
        self.assertFalse(target.exists())
        self.assertFalse(any(self.bin.iterdir()))
        self.assertEqual(config.read_bytes(), original)
        self.assertEqual(db.read_bytes(), b"local state")

    def test_failed_upgrade_leaves_existing_commands_and_data(self):
        archive = self.source()
        self.install("--archive", archive)
        extra = self.prefix / "lib/wgbridge/config.json"
        extra.write_text("local")
        for args in (("--archive", archive), ("--uninstall",)):
            self.assertIn(str(extra), self.install(*args, success=False))
            self.assertEqual(extra.read_text(), "local")
        extra.unlink()
        archive.write_bytes(b"broken download")
        self.install("--archive", archive, success=False)
        self.verify_install()

    def test_download_and_uninstall_at_custom_prefix(self):
        # Exercise the piped installer without contacting GitHub.
        self.source()
        curl = self.home / "curl"
        curl.write_text("""#!/bin/sh
set -eu
while [ "$1" != -o ]; do shift; done
test "$3" = https://codeload.github.com/wGreymon/wGBridge/tar.gz/main
cp source.tar.gz "$2"
""")
        curl.chmod(0o755)
        self.env["PATH"] = str(self.home) + os.pathsep + self.env["PATH"]
        custom = self.home / "custom prefix"
        self.install("--prefix", custom)
        self.assertIn(__version__, self.invoke(custom / "bin/wgbridge", "-V"))
        self.invoke("sh", custom / "lib/wgbridge/install.sh", "--uninstall")
        self.assertFalse((custom / "lib/wgbridge").exists())
        self.assertFalse(any((custom / "bin").iterdir()))
        self.assertFalse(self.prefix.exists())

    def test_foreign_command_blocks_install(self):
        prefix = self.home / "other prefix"
        scripts = prefix / "bin"
        scripts.mkdir(parents=True)
        other = scripts / "wgbridge-proxy"
        other.write_text("unrelated")
        error = self.install("--prefix", prefix, "--archive", self.source(), success=False)
        self.assertIn(str(other), error)
        self.assertEqual(other.read_text(), "unrelated")
        self.assertFalse(os.path.lexists(scripts / "wgbridge"))

    def test_installs_examples_and_ignores_unlisted_files(self):
        self.install("--archive", self.source())
        target = self.prefix / "lib/wgbridge"
        self.assertEqual({p.name for p in (target / "examples").iterdir()},
                         {"agent.py", "config.example.json", "pilot.example.json"})
        self.assertIn("start", self.invoke(self.bin / "wgbridge", "start", "--help"))
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            self.assertEqual((target / name).read_bytes(), (ROOT / name).read_bytes())
        self.assertEqual({p.name for p in (target / "wgbridge/channel").iterdir()},
                         {"host.cjs", "package.json", "package-lock.json"})
        self.assertFalse((target / ".wgbridge").exists())
        self.assertFalse((target / "wgbridge/local.py").exists())
        self.assertFalse((target / "wgbridge/config.sqlite3").exists())
