"""Optional Codex-protocol shim for lark-channel-bridge."""
from contextlib import closing
import os
import shutil
import signal
import sqlite3
import sys
import tempfile

from . import BridgeError, __version__
from .adapters import encode
from .config import Config, config_path
from .lark import current_profile, parse_prompt
from .router import Router
from .store import Store


def emit(text):
    # No thread.started event: never replace the upstream ordinary chat session.
    print(encode({"type": "turn.started"}))
    print(encode({"type": "item.completed", "item": {"type": "agent_message", "text": text}}))
    print(encode({"type": "turn.completed"}))


def interrupt(signum, frame):
    raise SystemExit(128 + signum)


def native(profile, argv):
    command = profile.fallback
    binary = shutil.which(command[0])
    if binary and os.path.samefile(binary, sys.argv[0]):
        raise BridgeError("普通聊天命令不能再次调用代理")
    os.execvp(command[0], [*command, *argv])


def main():
    argv = sys.argv[1:]
    if argv in (["--version"], ["-V"]):
        print(f"wgbridge-proxy {__version__}")
        return 0
    if argv == ["app-server", "--listen", "stdio://"]:
        # The native history protocol is bidirectional. Never buffer its stdin.
        try:
            native(current_profile(Config.load(config_path())), argv)
        except (BridgeError, OSError) as exc:
            print(f"wGBridge · {exc}", file=sys.stderr)
            return 1
    if not (argv and argv[0] == "exec" and "--json" in argv and argv[-1] == "-"):
        print("Expected exec ... --json ... -", file=sys.stderr)
        return 2
    previous_umask = os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupt)
    try:
        cfg = Config.load(config_path())
        profile = current_profile(cfg)
        data = sys.stdin.buffer.read()
        try:
            raw = data.decode("utf-8")
        except UnicodeDecodeError:
            raw = ""  # An opaque native input is never an authorized bridge event.
        event = parse_prompt(raw, include_chat=True, profile=profile)
        if event and (cfg.fixed_topics or not event.natural or cfg.db.exists()):
            with closing(Store(cfg.db)) as store:
                store.configure_topics(cfg)
                reply = Router(store, profile, cfg.auto_run).handle(event)
            if reply is not None:
                emit(reply)
                return 0
        # On exec the real CLI gets original argv, stdin bytes, cwd and profile.
        with tempfile.TemporaryFile() as stream:
            stream.write(data)
            stream.seek(0)
            os.dup2(stream.fileno(), 0)
            os.umask(previous_umask)
            native(profile, argv)
    except BridgeError as exc:
        emit(f"wGBridge · {exc}")
    except (sqlite3.Error, OSError, UnicodeError):
        emit("wGBridge · 本地读写或启动失败，请检查权限、配置和数据库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
