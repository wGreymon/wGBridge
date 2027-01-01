"""Read structured bridge prompts. Quoted content never becomes a command."""
from dataclasses import dataclass
import hashlib
import json
import os
import re
import subprocess

from . import BridgeError
from .config import is_id


@dataclass(frozen=True)
class Event:
    chat: str
    thread: str
    message: str
    sender: str
    command: str
    natural: bool = False


def parse_prompt(raw, *, include_chat=False, profile=None):
    # Upstream encodes each section on one JSON line and escapes angle brackets.
    body = raw.strip()
    if not body.startswith("<bridge_context>\n"):
        body = raw.partition("\n## user_message\n")[2].strip()
    if not body.startswith("<bridge_context>\n"):
        return None
    lines = body.split("\n\n")
    tags = ("bridge_context", "bridge_instructions", "topic_context", "quoted_messages",
            "interactive_cards", "comment_context", "user_input")
    sections = {}
    last = -1
    for block in lines:
        match = re.fullmatch(r"<([a-z_]+)>\n([^\n]+)\n</\1>", block)
        if not match or match[1] not in tags or tags.index(match[1]) <= last:
            return None
        last = tags.index(match[1])
        try:
            sections[match[1]] = json.loads(match[2])
        except (ValueError, RecursionError):
            return None
    ctx, user = sections.get("bridge_context"), sections.get("user_input")
    if not isinstance(ctx, dict) or not isinstance(user, dict):
        return None
    # Route before interpreting even malformed or batched !wg messages. The proxy
    # must leave private chats and other projects to the original host.
    if profile is not None and (
            ctx.get("chatType") != "group" or ctx.get("source") != "im"
            or not is_id(ctx.get("chatId")) or ctx["chatId"] not in profile.chats):
        return None
    text = user.get("text")
    ids = ctx.get("messageIds")
    if (isinstance(ids, list) and len(ids) > 1 and isinstance(text, str)
            and re.search(r"(?m)^\[.+?\]:\s*!wg(?:\s|$)", text)):
        raise BridgeError("请单独发送一条纯文字协作指令")
    if not isinstance(text, str) or not text.strip():
        return None
    text = text.strip()
    explicit = bool(re.match(r"^!wg(?:\s|$)", text))
    if not explicit:
        if not include_chat or text.startswith(("/", "!")) or sections.get("interactive_cards"):
            return None
        # The upstream normalizer strips the bot name from text, but keeps the mention.
        mentions = ctx.get("mentions")
        bot = ctx.get("botOpenId")
        if not (is_id(bot) and isinstance(mentions, list) and any(
                isinstance(m, dict) and m.get("openId") == bot for m in mentions)):
            return None
    if (ctx.get("source") != "im" or ctx.get("chatType") != "group"
            or ctx.get("senderType") != "user"):
        if not explicit:
            return None
        raise BridgeError("仅接受群话题中由用户发起的协作指令")
    if not isinstance(ids, list) or len(ids) != 1 or user.get("attachments"):
        if not explicit:
            return None
        raise BridgeError("请单独发送一条纯文字协作指令")
    route = (ctx.get("chatId"), ctx.get("threadId"), ids[0], ctx.get("senderId"))
    if not all(map(is_id, route)):
        if not explicit:
            return None
        raise BridgeError("缺少群、话题、消息或操作者 ID，请在话题内操作")
    if explicit:
        return Event(*route, text[3:].strip() or "help")
    return Event(*route, text, natural=True)


def current_profile(cfg):
    if os.getenv("LARK_CHANNEL") != "1":
        raise BridgeError("需要在已绑定的 lark-channel-bridge 环境中运行")
    return cfg.profile(os.getenv("LARK_CHANNEL_PROFILE"))


def notify(store, profile, number, target, send):
    """Build a preview by default. Never change the calling process's profile."""
    row = store.one("""SELECT t.*,p.project,p.name FROM tasks t
                       JOIN topics p ON p.id=t.topic WHERE t.id=?""", number)
    if not row or row["state"] not in ("review", "failed", "done"):
        raise BridgeError("找不到可回传的任务结果")
    name = "manager" if target == "manager" else row["name"]
    topic = store.one("SELECT * FROM topics WHERE project=? AND name=?", row["project"], name)
    if not topic:
        raise BridgeError("目标话题未注册")
    store.check(topic, profile)
    text = f'任务 #{number} · {row["name"]} · {row["state"]}\n{row["result"][:2500]}'
    if not send:
        return {"preview": text, "target": name, "sent": False}
    if not topic["anchor"].startswith("om_"):
        raise BridgeError("目标话题缺少有效的飞书消息 ID")
    key = hashlib.sha256(f'{topic["anchor"]}:{number}:{row["attempt"]}:{row["state"]}'.encode()).hexdigest()[:40]
    args = ["lark-cli", "im", "+messages-reply", "--as", "bot", "--message-id", topic["anchor"],
            "--reply-in-thread", "--idempotency-key", key, "--text", "-"]
    try:
        proc = subprocess.run(args, input=text, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BridgeError("无法确认发送结果，请先检查目标话题") from exc
    if "lark-channel context detected but lark-cli is not bound to it" in proc.stderr + proc.stdout:
        raise BridgeError("请重启 bridge 或运行 bridge doctor/preflight")
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        result = {}
    if proc.returncode or not isinstance(result, dict) or result.get("ok") is not True:
        raise BridgeError("飞书回传失败，请检查当前 profile 权限与话题锚点")
    return {"target": name, "sent": True}
