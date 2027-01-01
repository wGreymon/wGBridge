#!/bin/sh
# Keep the whole command inside a block so a truncated curl pipe cannot run it.
{
    command -v python3 >/dev/null || { echo "需要 Python 3.10+" >&2; exit 1; }
    exec python3 -I - "$0" "$@" <<'PY'
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile


if sys.version_info < (3, 10):
    sys.exit("需要 Python 3.10+")

marker = ".wgbridge-install"
installer = Path(sys.argv.pop(1)).resolve()
default_prefix = Path.home() / ".local"
if installer.parts[-3:] == ("lib", "wgbridge", "install.sh") and (installer.parent / marker).is_file():
    default_prefix = installer.parents[2]

parser = argparse.ArgumentParser(prog="install.sh")
parser.add_argument("--prefix", type=Path, default=default_prefix)
source = parser.add_mutually_exclusive_group()
source.add_argument("--ref", default="main", help="GitHub 分支、标签或提交")
source.add_argument("--archive", type=Path, help="本地源码 tar.gz")
source.add_argument("--uninstall", action="store_true")
args = parser.parse_args()
prefix = args.prefix.expanduser().resolve()
target = prefix / "lib/wgbridge"
commands = ("wgbridge", "wgbridge-proxy")
links = {prefix / "bin" / name: target / "bin" / name for name in commands}
modules = ("__init__", "__main__", "adapters", "cli", "config", "demo",
           "lark", "native", "proxy", "router", "store", "team")
files = [
    "install.sh",
    *(f"bin/{name}" for name in commands),
    *(f"wgbridge/{name}.py" for name in modules),
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "wgbridge/channel/host.cjs",
    "wgbridge/channel/package.json",
    "wgbridge/channel/package-lock.json",
    "examples/agent.py",
    "examples/config.example.json",
    "examples/pilot.example.json",
]


def prepare(stage):
    try:
        import sqlite3
    except ImportError:
        sys.exit("需要带 sqlite3 的 Python 3.10+")
    archive = args.archive
    if archive is None:
        if not re.fullmatch(r"[\w.-]+", args.ref):
            sys.exit("无效的 GitHub ref")
        archive = stage / "source.tar.gz"
        url = "https://codeload.github.com/wGreymon/wGBridge/tar.gz/" + args.ref
        subprocess.run(["curl", "-qfsSL", "--proto", "=https", "--max-time", "120",
                        "-o", archive, url], check=True)

    # Read regular files by exact name. Never extract paths or links from the tar.
    new = stage / "new"
    with tarfile.open(archive, "r:gz") as tar:
        first = tar.next()
        if not first:
            sys.exit("源码包为空")
        root = first.name.split("/")[0]

        for name in files:
            member = tar.getmember(root + "/" + name)
            if not member.isfile():
                sys.exit(f"源码包文件类型错误，{name}")
            path = new / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as stream:
                path.write_bytes(stream.read())
    for name in commands:
        program = new / "bin" / name
        program.chmod(0o755)
        subprocess.run([program, "--version"], cwd=new, check=True)
    (new / marker).write_text(json.dumps(files))
    return new


def check_destination():
    record = target / marker
    if target.is_symlink() or (target.exists() and (record.is_symlink() or not record.is_file())):
        sys.exit(f"保留已有目录，无法操作 {target}")
    if target.exists():
        # A user may have saved a config alongside the program. Never discard it.
        owned = set(json.loads(record.read_text())) | {marker}
        for path in target.rglob("*"):
            name = str(path.relative_to(target))
            if path.is_dir() or name in owned or re.fullmatch(r"wgbridge/__pycache__/[^/]+\.pyc", name):
                continue
            sys.exit(f"安装目录中有额外文件，保留 {path}")
    for link, program in links.items():
        if os.path.lexists(link) and (not link.is_symlink() or link.readlink() != program):
            sys.exit(f"保留已有命令，无法操作 {link}")


def main():
    if args.uninstall:
        check_destination()
        for link in links:
            link.unlink(missing_ok=True)
        if target.exists():
            shutil.rmtree(target)
        print("已卸载 wGBridge，保留配置和数据库")
        return

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)
        new = prepare(stage)
        check_destination()
        (prefix / "bin").mkdir(exist_ok=True)
        # Create missing links before swapping the validated runtime.
        created = []
        backup = stage / "old"
        try:
            for link, program in links.items():
                if not link.is_symlink():
                    link.symlink_to(program)
                    created.append(link)
            if target.exists():
                target.rename(backup)
            new.rename(target)
        except BaseException:
            if backup.exists():
                backup.rename(target)
            for link in created:
                link.unlink()
            raise

    print(f"安装完成。在项目目录运行 {prefix / 'bin/wgbridge'} start 扫码接入，或用 demo 离线验证")
    if str(prefix / "bin") not in os.get_exec_path():
        print(f"请将 {prefix / 'bin'} 加入 PATH")


try:
    main()
except (OSError, KeyError, ValueError, tarfile.TarError, subprocess.CalledProcessError) as exc:
    sys.exit(f"wGBridge 安装操作失败，{exc}")
PY
}
