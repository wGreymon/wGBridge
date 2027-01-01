import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import sys
import time

from . import BridgeError, __version__
from .config import Config, config_path
from .demo import demo
from .lark import current_profile, notify, parse_prompt
from .proxy import interrupt
from .router import Router
from .store import Store


def parser():
    cli = argparse.ArgumentParser(prog="wgbridge", description="飞书话题协作调度器")
    cli.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    cli.add_argument("--config", type=Path, default=config_path())
    sub = cli.add_subparsers(required=True, dest="cmd")
    sub.add_parser("demo", help="运行隔离的双 profile 模拟项目")
    start = sub.add_parser("start", help="直接连接飞书，首次扫码创建独立机器人")
    start.add_argument("--home", type=Path, default=Path("~/.config/wgbridge/native"),
                       help="此机器人的独立数据目录")
    start.add_argument("--cwd", type=Path, help="首次启动默认关联当前工作目录")
    start.add_argument("--workspace-write", action="store_true", help="允许 Codex 写工作目录，默认只读")
    start.add_argument("--check", action="store_true", help="准备并检查 SDK 和本地命令，不连接飞书")
    init = sub.add_parser("init", help="创建初始配置，默认 mock，已有文件不覆盖")
    init.add_argument("--profile", required=True)
    init.add_argument("--chat", required=True)
    init.add_argument("--operator", required=True)
    init.add_argument("--project", default="default")
    init.add_argument("--adapter", choices=("mock", "codex", "json"), default="mock")
    init.add_argument("--cwd", type=Path, default=Path.cwd(), help="Agent 工作目录")
    init.add_argument("--fallback", default="codex", help="普通聊天使用的 Codex 兼容可执行文件")
    init.add_argument("--command", nargs=argparse.REMAINDER, help="适配器启动命令及参数，放在最后")
    sub.add_parser("doctor", help="本地检查配置、命令和目录")
    register = sub.add_parser("register", help="预览固定话题登记，不访问飞书")
    register.add_argument("--apply", action="store_true", help="将所有固定话题一起登记到本地数据库")
    sub.add_parser("ingest", help="从标准输入处理当前 profile 的一条指令或已绑定话题消息")
    work = sub.add_parser("work", help="在已绑定的当前 profile 内消费任务")
    work.add_argument("project")
    work.add_argument("--watch", action="store_true", help="前台持续轮询")
    note = sub.add_parser("notify", help="预览或发送一条任务结果")
    note.add_argument("id", type=int)
    note.add_argument("--to", choices=("manager", "worker"), required=True)
    note.add_argument("--send", action="store_true")
    return cli


def initialize(args, path):
    adapter = {"type": args.adapter, "cwd": str(args.cwd.expanduser().resolve())}
    if args.adapter == "mock" and args.command is not None:
        raise BridgeError("mock 不使用外部命令")
    if args.adapter == "codex":
        adapter["command"] = args.command if args.command is not None else ["codex"]
    if args.adapter == "json":
        if not args.command:
            raise BridgeError("json 适配器需要 --command 和启动参数")
        adapter["command"] = args.command
    data = {
        "auto_run": False, "agents": {"default": adapter},
        "profiles": {args.profile: {"operators": [args.operator],
                                   "chats": {args.chat: args.project},
                                   "agent": "default", "fallback": [args.fallback]}},
    }
    Config(path, data)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except FileExistsError as exc:
        raise BridgeError("配置文件已存在，未覆盖") from exc
    print(f"已创建 {path}，当前为 {args.adapter} 模式")


def doctor(cfg):
    ok = True
    for p in cfg.profiles.values():
        agent = p.agent
        ready = agent.cwd.is_dir() and (not agent.command or bool(shutil.which(agent.command[0])))
        fallback = bool(shutil.which(p.fallback[0]))
        print(f"{p.name} · {agent.kind} · Agent {'OK' if ready else '待检查'}"
              f" · 普通聊天 {'OK' if fallback else '待检查'} · {len(p.chats)} 个项目")
        ok = ok and ready and fallback
    for name in ("lark-channel-bridge", "lark-cli"):
        print(name, "已发现" if shutil.which(name) else "未发现")
    print("仅检查本地依赖，未连接飞书或调用模型")
    return 0 if ok else 1


def register_topics(cfg, apply):
    if not cfg.fixed_topics:
        raise BridgeError("请先在配置的 topics 中列出需要登记的话题")
    # Exercise the same constraints on a private copy for previews, without
    # creating or migrating the live database.
    with closing(Store(cfg.db if apply else ":memory:")) as store:
        if not apply and cfg.db.exists():
            with closing(sqlite3.connect(cfg.db.as_uri() + "?mode=ro", uri=True)) as source:
                source.backup(store.db)
        store.configure_topics(cfg, register=True)
        print("已登记固定话题" if apply else "仅预览，未写入数据库")
        for (project, name), item in sorted(store.directory.items()):
            title = item["title"]
            print(f'{project} / {name} · {item["profile"]}' + (f" · {title}" if title else ""))


def main():
    args = parser().parse_args()
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupt)
    try:
        path = args.config.expanduser().resolve()
        if args.cmd == "start":
            from .native import start
            return start(args)
        if args.cmd == "demo":
            demo()
            return 0
        if args.cmd == "init":
            initialize(args, path)
            return 0
        cfg = Config.load(path)
        if args.cmd == "doctor":
            return doctor(cfg)
        if args.cmd == "register":
            register_topics(cfg, args.apply)
            return 0
        profile = current_profile(cfg)
        with closing(Store(cfg.db)) as store:
            store.configure_topics(cfg)
            router = Router(store, profile, cfg.auto_run)
            if args.cmd == "ingest":
                event = parse_prompt(sys.stdin.read(), include_chat=True, profile=profile)
                reply = router.handle(event) if event else None
                if reply is None:
                    raise BridgeError("消息未匹配协作指令或已绑定话题")
                print(reply)
            elif args.cmd == "work":
                while True:
                    result = router.work(args.project)
                    if result:
                        print(result, flush=True)
                    if not args.watch:
                        break
                    time.sleep(2)
            elif args.cmd == "notify":
                print(json.dumps(notify(store, profile, args.id, args.to, args.send), ensure_ascii=False))
        return 0
    except KeyboardInterrupt:
        return 130
    except (BridgeError, OSError, sqlite3.Error) as exc:
        print(f"wGBridge · {exc}", file=sys.stderr)
        return 1
