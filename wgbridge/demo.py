"""Offline demonstration using the same parser, database, router and adapters."""
from contextlib import closing
from pathlib import Path
import tempfile

from .adapters import encode
from .config import Config
from .lark import parse_prompt
from .router import Router
from .store import Store


def demo():
    with tempfile.TemporaryDirectory(prefix="wgbridge-demo-") as directory:
        cfg = Config(Path(directory) / "demo.json", {
            "agents": {"sim": {"type": "mock"}},
            "profiles": {p: {"agent": "sim", "operators": ["ou_demo"],
                             "chats": {"oc_demo": "demo"}} for p in ("A", "B")},
        })
        steps = [
            ("A", "lead", "manager"),
            ("A", "docs", "worker docs"),
            ("B", "qa", "worker qa"),
            ("A", "lead", "plan 检查发布说明"),
            ("A", "lead", "run"),
            ("B", "qa", "run"),
            ("A", "lead", "accept 1"),
            ("A", "lead", "accept 2"),
            ("A", "lead", "summary"),
        ]
        for i, (profile, thread, cmd) in enumerate(steps):
            ctx = {"chatId": "oc_demo", "chatType": "group", "senderId": "ou_demo",
                   "senderType": "user", "source": "im", "threadId": thread,
                   "messageIds": [f"om_demo_{i}"]}
            user = {"text": "!wg " + cmd}
            raw = (f"<bridge_context>\n{encode(ctx)}\n</bridge_context>\n\n"
                   f"<user_input>\n{encode(user)}\n</user_input>")
            with closing(Store(cfg.db)) as db:
                reply = Router(db, cfg.profile(profile)).handle(parse_prompt(raw))
            print(f"[{profile}/{thread}] !wg {cmd}\n{reply}\n")
