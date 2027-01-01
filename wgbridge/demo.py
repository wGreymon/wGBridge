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
            ("A", "lead", "!wg manager"),
            ("A", "docs", "!wg worker docs"),
            ("B", "qa", "!wg worker qa"),
            ("A", "lead", "你可以看到其他的话题吧"),
            ("A", "lead", "请让 docs 检查发布说明"),
            ("A", "lead", "确认派单 1"),
            ("A", "lead", "!wg assign qa 验证安装步骤"),
            ("A", "lead", "!wg run"),
            ("B", "qa", "!wg run"),
            ("B", "qa", "你刚才检查了哪些步骤？"),
            ("A", "lead", "任务进度怎么样？"),
            ("A", "lead", "!wg accept 1"),
            ("A", "lead", "!wg accept 2"),
            ("A", "lead", "!wg summary"),
        ]
        for i, (profile, thread, cmd) in enumerate(steps):
            ctx = {"chatId": "oc_demo", "chatType": "group", "senderId": "ou_demo",
                   "senderType": "user", "source": "im", "threadId": thread,
                   "messageIds": [f"om_demo_{i}"], "botOpenId": "ou_" + profile,
                   "mentions": [{"openId": "ou_" + profile, "isBot": True}]}
            user = {"text": cmd}
            raw = (f"<bridge_context>\n{encode(ctx)}\n</bridge_context>\n\n"
                   f"<user_input>\n{encode(user)}\n</user_input>")
            with closing(Store(cfg.db)) as db:
                reply = Router(db, cfg.profile(profile)).handle(parse_prompt(raw, include_chat=True))
            print(f"[{profile}/{thread}] {cmd}\n{reply}\n")
