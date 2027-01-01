"""Optional Codex-protocol shim for lark-channel-bridge."""
from contextlib import closing
import os
import signal
import sqlite3
import sys
import tempfile

from . import BridgeError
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


def main():
    argv = sys.argv[1:]
    if argv in (["--version"], ["-V"]):
        print("wgbridge-proxy 0.2.0.dev0")
        return 0
    if not (argv and argv[0] == "exec" and "--json" in argv and argv[-1] == "-"):
        print("Expected exec ... --json ... -", file=sys.stderr)
        return 2
    previous_umask = os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupt)
    try:
        cfg = Config.load(config_path())
        profile = current_profile(cfg)
        data = sys.stdin.buffer.read()
        event = parse_prompt(data.decode("utf-8"), include_chat=True)
        if event and (not event.natural or (event.chat in profile.chats and cfg.db.exists())):
            with closing(Store(cfg.db)) as store:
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
            os.execvp(profile.fallback[0], [*profile.fallback, *argv])
    except BridgeError as exc:
        emit(f"wGBridge · {exc}")
    except (sqlite3.Error, OSError, UnicodeError):
        emit("wGBridge · 本地读写或启动失败，请检查权限、配置和数据库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
