"""Owner-only topic onboarding and scheduling for the standalone channel."""
from dataclasses import replace
import hashlib
import re

from . import BridgeError
from .config import Profile, is_id, valid_name
from .lark import Event
from .router import Router, display


GUIDE = ("请在话题内 @ 我。用「创建测试话题，检查安装步骤」发起协作，"
         "或在已有话题说「这里是管理话题」「你负责测试」。")


ASSIGN = re.compile(r"(?:请)?让\s*([\w.-]+)\s+(.+)", re.S)


def identifier(value, prefix):
    return is_id(value) and value.startswith(prefix) and len(value) > len(prefix)


def worker_name(name):
    if not valid_name(name) or name.lower() == "manager":
        raise BridgeError("请使用 1–48 位的角色名，manager 为保留名")
    return name


class TeamRouter(Router):
    def __init__(self, store, profile):
        super().__init__(store, profile, auto_run=True)
        self.updates = []

    def run_one(self, key):
        job = super().run_one(key)
        if job:
            topic = self.store.one("SELECT anchor FROM topics WHERE id=?", job["topic"])
            self.updates.append({"anchor": topic["anchor"], "text": display(job, detail=True)})
        return job

    def prepare(self, project, event):
        if event.natural:
            match = ASSIGN.fullmatch(event.command)
            if match:
                topic = self.store.topic(self.profile.name, event.chat, event.thread)
                if not topic or topic["name"] != "manager":
                    raise BridgeError("请在管理话题派单")
                self.store.check(topic, self.profile)
                return self.store.draft(topic, event.sender, [{"worker": match[1], "task": match[2]}])
        return super().prepare(project, event)


def provision(db, profile, event, name, create):
    """Create only on an explicit request. Never hold a DB transaction across a network call."""
    project = profile.chats[event.chat]
    current = db.topic(profile.name, event.chat, event.thread)
    manager = db.one("SELECT * FROM topics WHERE project=? AND name='manager'", project)
    if (current and current["name"] != "manager") or (manager and not current):
        raise BridgeError("请在本群的管理话题创建分工")
    if current:
        db.check(current, profile)
    if name in db.workers(project):
        return None
    result = create(name)
    thread, anchor = result.get("thread"), result.get("anchor")
    if not identifier(thread, "omt_") or not identifier(anchor, "om_") or thread == event.thread:
        raise BridgeError(f"未能登记新话题。请检查群内是否已有该话题，在其中 @ 我说「你负责{name}」")
    return thread, anchor


def dispatch(db, agent, owner, msg, create):
    """Accept only a single SDK-normalized, directly mentioned and authorized text event."""
    if (msg.get("chatType") != "group" or msg.get("senderType") != "user"
            or msg.get("senderId") != owner or not identifier(owner, "ou_")
            or msg.get("mentionedBot") is not True or msg.get("mentionAll")
            or msg.get("rawContentType") != "text" or msg.get("resources")
            or not isinstance(msg.get("content"), str)):
        return {}
    chat, thread, mid = (msg.get(k) for k in ("chatId", "threadId", "messageId"))
    if not identifier(chat, "oc_") or not identifier(mid, "om_"):
        return {}
    if not identifier(thread, "omt_"):
        return {"reply": GUIDE}
    text = msg["content"].strip()
    if not text or len(text) > 8000:
        return {"reply": GUIDE}
    project = "group-" + hashlib.sha256(chat.encode()).hexdigest()[:24]
    profile = Profile("codex", (owner,), {chat: project}, agent, agent.command)
    event = Event(chat, thread, mid, owner, text, natural=True)
    old = db.one("SELECT 1 FROM receipts WHERE profile=? AND chat=? AND message=?", profile.name, chat, mid)
    if old:
        return {}  # Do not repeat a reply, create a topic or start another job on redelivery.

    cmd = text.rstrip("。！？!?")
    role = re.fullmatch(r"(?:请)?你负责\s*([\w.-]+)", cmd)
    new = re.fullmatch(r"(?:请)?创建\s*([\w.-]+?)\s*话题(?:[，,]\s*(.+))?", text, re.S)
    assign = ASSIGN.fullmatch(text)
    topic = db.topic(profile.name, chat, thread)
    if new or (assign and not topic):
        name, task = (new or assign).groups()
        worker_name(name)
        created = provision(db, profile, event, name, create) if new else None
        if not new and name not in db.workers(project):
            return {"reply": f"还没有「{name}」。请在对应话题 @ 我说「你负责{name}」，或说「创建{name}话题，任务内容」。"}
        with db.write():
            if created:
                db.bind(profile, chat, *created, name)
            if not topic:
                db.bind(profile, chat, thread, mid, "manager")
        if task:
            event = replace(event, command=f"请让 {name} {task}")
        else:
            event = replace(event, command="workers", natural=False)
    elif cmd in ("这里是管理话题", "你负责管理", "你负责项目管理"):
        event = replace(event, command="manager", natural=False)
    elif role:
        event = replace(event, command="worker " + worker_name(role[1]), natural=False)
    elif text == "!wg" or text.startswith("!wg "):
        event = replace(event, command=text[3:].strip() or "help", natural=False)
    elif not topic:
        return {"reply": GUIDE}
    elif (cmd in ("有哪些话题", "有哪些分工", "有哪些成员")
          or re.fullmatch(r"(?:你好[，,]?)?(?:现在)?你(?:能|可以)看到其他的?话题了?[吗吧]", cmd)):
        event = replace(event, command="workers", natural=False)
    elif cmd in ("任务进度", "任务进度怎么样", "进度怎么样"):
        event = replace(event, command="status", natural=False)
    elif accepted := re.fullmatch(r"验收\s*#?(\d+)", cmd):
        event = replace(event, command="accept " + accepted[1], natural=False)

    router = TeamRouter(db, profile)
    reply = router.handle(event)
    if not event.natural and reply and reply.startswith("已绑定 "):
        reply = "已设为管理话题。请说「让 测试 检查安装步骤」。" if event.command == "manager" else (
            f"已登记「{event.command[7:]}」。请在管理话题 @ 我分配任务。")
    return {"reply": reply or GUIDE, "updates": router.updates}
