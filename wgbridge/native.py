"""Foreground Feishu runtime. The SDK and all app credentials stay in the Node process."""
from contextlib import closing
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile

from . import BridgeError
from .adapters import encode
from .config import Agent
from .store import Store
from .team import dispatch, identifier

CHANNEL = Path(__file__).resolve().parent / "channel"


def prepare_sdk(home):
    """Keep the locked dependency tree out of both the checkout and the agent workspace."""
    node = shutil.which("node")
    version_check = ("const [major,minor] = process.versions.node.split('.').map(Number); "
                     "process.exit(major>22 || major==22 && minor>=12 ? 0 : 1)")
    if not node or subprocess.run([node, "-e", version_check]).returncode:
        raise BridgeError("一体模式需要 Node.js 22.12 或更高版本")
    files = [CHANNEL / f for f in ("package.json", "package-lock.json")]
    digest = hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()[:16]
    target = home / ("sdk-" + digest)
    if not target.is_dir():
        if not shutil.which("npm"):
            raise BridgeError("首次启动需要随 Node.js 提供的 npm 下载运行库")
        print("正在准备飞书 SDK，仅安装到 wGBridge 专用目录", flush=True)
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            stage = Path(tmp) / "sdk"
            stage.mkdir()
            for f in files:
                shutil.copyfile(f, stage / f.name)
            try:
                result = subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund",
                                         "--omit=dev", "--no-progress"], cwd=stage, timeout=180,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except subprocess.TimeoutExpired as exc:
                raise BridgeError("下载飞书 SDK 超时，请检查网络后重试") from exc
            if result.returncode:
                raise BridgeError("未能安装飞书 SDK，请检查 npm 和网络后重试")
            stage.rename(target)
    command = [node, str(CHANNEL / "host.cjs"), str(target)]
    if subprocess.run([*command, "--check"]).returncode:
        raise BridgeError(f"无法加载飞书 SDK，请检查 {target}")
    return command


def receive(stream):
    line = stream.readline(128 * 1024)
    if not line:
        raise BridgeError("飞书连接进程已退出")
    try:
        obj = json.loads(line)
        if isinstance(obj, dict):
            return obj
    except (ValueError, RecursionError):
        pass
    raise BridgeError("飞书连接进程返回了无效数据")


def serve(stream, home, agent):
    """One request at a time on a private socket; no public ingest endpoint."""
    ready = receive(stream)
    app, owner = ready.get("app"), ready.get("owner")
    if not identifier(app, "cli_") or not identifier(owner, "ou_"):
        raise BridgeError("无法核实飞书应用或所有者")
    remember_workspace(home, agent)
    scope = hashlib.sha256(f"{app}/{owner}".encode()).hexdigest()[:24]

    def send(data):
        stream.write((encode(data) + "\n").encode())
        stream.flush()

    def create(name):
        send({"create": name})
        return receive(stream)

    with closing(Store(home / f"team-{scope}.sqlite3")) as store:
        print(f"wGBridge 已连接 · {agent.cwd} · {agent.sandbox}\n"
              "请在话题群中 @ 机器人并说「创建测试话题，检查安装步骤」。按 Ctrl+C 停止。", flush=True)
        while True:
            msg = receive(stream)
            try:
                result = dispatch(store, agent, owner, msg, create)
            except BridgeError as exc:
                result = {"reply": f"wGBridge · {exc}"}
            send(result)


def remember_workspace(home, agent):
    # A cancelled registration should not pin the directory or access level.
    record = home / "workspace.json"
    if not record.exists():
        with record.open("x") as fp:
            json.dump({"cwd": str(agent.cwd), "sandbox": agent.sandbox}, fp)


def workspace(home, cwd, writable):
    record = home / "workspace.json"
    previous = None
    if record.exists():
        try:
            previous = json.loads(record.read_text())
            if (not isinstance(previous, dict) or not isinstance(previous.get("cwd"), str)
                    or not Path(previous["cwd"]).is_absolute()
                    or previous.get("sandbox") not in ("read-only", "workspace-write")):
                raise ValueError
        except ValueError as exc:
            raise BridgeError("无法解析一体模式的工作目录记录") from exc
    path = (cwd or Path.cwd()).expanduser().resolve()
    sandbox = "workspace-write" if writable else "read-only"
    if previous:
        if cwd is None:
            path = Path(previous["cwd"])
        if previous != {"cwd": str(path), "sandbox": sandbox}:
            raise BridgeError("此机器人已关联其他目录或权限，请使用原启动参数，或用 --home 隔离另一机器人")
    binary = shutil.which("codex")
    if not binary or not path.is_dir():
        raise BridgeError("请检查 Codex 命令和工作目录")
    return Agent("codex", "codex", (binary,), path, 300, sandbox)


def start(args):
    home = args.home.expanduser().resolve()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if home.stat().st_mode & 0o077:
        raise BridgeError("请将 --home 指向仅本人可访问的目录（权限 700）")
    with (home / "runtime.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BridgeError("此机器人已有 wGBridge 实例在运行") from exc
        agent = workspace(home, args.cwd, args.workspace_write)
        command = prepare_sdk(home)
        if args.check:
            print(f"飞书 SDK 和 Codex 命令可用 · {agent.cwd} · {agent.sandbox} · 未连接飞书或调用模型")
            return 0

        # SDK diagnostics cannot be interpreted as authorized events.
        parent, child = socket.socketpair()
        with parent, child:
            process = subprocess.Popen([*command, str(home), str(child.fileno())],
                                       pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL)
            child.close()
            try:
                with parent.makefile("rwb") as stream:
                    serve(stream, home, agent)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
