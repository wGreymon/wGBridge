"""Manager commands and worker turns share the same queue and topic locks."""
import json
import re
import uuid

from . import BridgeError
from .adapters import chat_tools, invoke
from .config import valid_name

HELP = """每个话题先选一个角色
!wg manager
!wg worker 名字
Manager 可用
!wg workers
!wg assign 名字 任务
确认派单 草案编号
!wg plan 目标
!wg summary
!wg accept 编号
!wg retry 编号
两种角色均可用
在已绑定话题中 @ 机器人后直接提问
!wg ask 问题
!wg run
!wg status [编号]"""


def number(value):
    if not value.isascii() or not value.isdecimal() or not 1 <= len(value) <= 15:
        raise BridgeError("请输入数字任务编号")
    return int(value)


def display(job, detail=False):
    text = (job["result"] or job["task"])[:3000 if detail else 140]
    title = f'#{job["id"]} {job["worker"]} [{job["state"]}]'
    if detail and job["result"]:
        title += "\n" + job["task"][:1000]
    return f"{title} {text}"


def plan_items(text):
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise BridgeError("Manager 返回的计划不是合法 JSON，未派单") from exc


class Router:
    def __init__(self, store, profile, auto_run=False):
        self.store = store
        self.profile = profile
        self.auto_run = auto_run

    def handle(self, event):
        p, db = self.profile, self.store
        project = p.chats.get(event.chat)
        if p.topics is not None and not p.accepts(event.chat, event.thread):
            return None
        if event.natural and (not project or not db.topic(p.name, event.chat, event.thread)):
            return None  # No collaboration session here. The host owns ordinary chat.
        if not project or event.sender not in p.operators:
            raise BridgeError("当前群或操作者未获授权")
        db.expire()
        key = (p.name, event.chat, event.message)
        with db.write():
            old = db.one("SELECT * FROM receipts WHERE profile=? AND chat=? AND message=?", *key)
            if old:
                if old["thread"] != event.thread:
                    raise BridgeError("重复消息的话题不一致")
                return old["reply"] or "此请求已登记，请用 !wg status 核对进度"
            db.query("INSERT INTO receipts(profile,chat,message,thread) VALUES(?,?,?,?)",
                     *key, event.thread)
            result = self.prepare(project, event)
            if isinstance(result, str):
                self.save(key, result)
                return result

        # All slow operations run after the receipt is durable.
        try:
            reply = result()
        except BridgeError as exc:
            reply = f"操作未完成 · {exc}"
        with db.write():
            self.save(key, reply)
        return reply

    def save(self, key, reply):
        self.store.query("UPDATE receipts SET reply=? WHERE profile=? AND chat=? AND message=?",
                         reply, *key)

    def status(self, topic, key=None):
        project, name = topic["project"], topic["name"]
        rows = self.store.jobs(project, name, key, limit=15)
        listing = "\n".join(display(r, key is not None) for r in rows) or "暂无匹配任务"
        if name == "manager" and key is None:
            roster = ", ".join(self.store.workers(project)) or "尚未注册"
            return f"Worker · {roster}\n{listing}"
        return listing

    def workers(self, topic):
        if topic["name"] != "manager":
            raise BridgeError("请在 Manager 话题查询 Worker")
        rows = self.store.worker_counts(topic["project"])
        lines = [f"本项目已绑定 {len(rows)} 个 Worker 话题，仅显示登记信息和任务统计。"]
        for r in rows:
            title = self.store.directory.get((topic["project"], r["name"]), {}).get("title")
            label = f' · {title}' if title else ""
            lines.append(f'{r["name"]}（{r["profile"]}）{label} · 排队 {r["queued"]} · 执行中 {r["running"]}'
                         f' · 待验收 {r["review"]} · 已完成 {r["done"]} · 失败 {r["failed"]}')
        return "\n".join(lines)

    def apply_tool(self, topic, sender, call):
        # Project, role, actor and destination always come from the authenticated turn.
        name, args = call.get("name"), call.get("arguments")
        if set(call) != {"name", "arguments"} or not isinstance(args, dict):
            raise BridgeError("工具请求格式无效")
        if name == "status":
            if not args:
                return self.status(topic)
            if set(args) == {"id"} and type(args["id"]) is int and 0 < args["id"] < 10**15:
                return self.status(topic, args["id"])
        if name == "workers" and not args:
            return self.workers(topic)
        if name == "propose" and topic["name"] == "manager" and set(args) == {"assignments"}:
            return self.store.draft(topic, sender, args["assignments"])
        raise BridgeError("当前话题不允许该工具或参数无效")

    def prepare(self, project, event):
        db, p = self.store, self.profile
        if event.natural:
            confirm = re.fullmatch(r"确认派单\s*#?([0-9]+)", event.command)
            action, arg = ("confirm", confirm[1]) if confirm else ("ask", event.command)
        else:
            parts = event.command.split(maxsplit=1)
            action, arg = parts[0], parts[1] if len(parts) > 1 else ""
        if action == "help":
            return HELP
        if action in ("manager", "worker"):
            if action == "manager" and arg:
                raise BridgeError("请使用 !wg manager")
            if action == "worker" and (not valid_name(arg) or arg.lower() == "manager"):
                raise BridgeError("请指定 1–48 位的 Worker 名字，manager 为保留名")
            name = arg or "manager"
            db.bind(p, event.chat, event.thread, event.message, name)
            return f"已绑定 {project} / {name}"

        topic = db.topic(p.name, event.chat, event.thread)
        if not topic:
            raise BridgeError("请先用 !wg manager 或 !wg worker 名字 绑定话题")
        db.check(topic, p)
        name = topic["name"]
        if action == "status":
            return self.status(topic, number(arg) if arg else None)
        if action == "workers" and not arg:
            return self.workers(topic)
        if action == "run" and not arg:
            queued = db.jobs(project, name, queued_for=p.name, limit=16)
            ids = [j["id"] for j in queued]
            return lambda: self.run_list(ids)
        if action == "ask" and arg:
            payload = {"name": name, "message": arg}
            if event.natural:
                payload["tools"] = chat_tools(name == "manager")
                if name == "manager":
                    payload["workers"] = list(db.workers(project))
        elif name != "manager":
            raise BridgeError("请在 Manager 话题派单、汇总或验收")
        elif action == "confirm":
            ids = db.confirm(topic, event.sender, number(arg))
            return lambda: self.assigned(ids)
        elif action in ("accept", "retry"):
            key = number(arg)
            db.review(project, key, action)
            return f"#{key} 已验收" if action == "accept" else f"#{key} 已重新排队，请运行 !wg run"
        elif action == "assign":
            fields = arg.split(maxsplit=1)
            if len(fields) != 2:
                raise BridgeError("用法为 !wg assign 名字 任务")
            ids = db.enqueue(project, [{"worker": fields[0], "task": fields[1]}])
            return lambda: self.assigned(ids)
        elif action == "plan" and arg:
            workers = list(db.workers(project))
            if not workers:
                raise BridgeError("请先注册 Worker")
            payload = {"workers": workers, "goal": arg}
        elif action == "summary" and not arg:
            tasks = [{k: j[k] for k in ("id", "worker", "state", "task", "result")}
                     for j in db.jobs(project)]
            for item in tasks:
                item["task"], item["result"] = item["task"][:500], item["result"][:1000]
            payload = {"tasks": tasks}
        else:
            raise BridgeError(HELP)
        if "workers" in payload and db.directory:
            payload["worker_topics"] = {w: db.directory[project, w] for w in payload["workers"]}
        token = str(uuid.uuid4())
        db.claim(topic, token, p.agent.timeout)
        return lambda: self.topic_turn(topic, token, action, payload, event.sender)

    def topic_turn(self, topic, token, action, payload, sender):
        db = self.store
        try:
            answer = invoke(self.profile.agent, {
                "action": action, "project": topic["project"], "session": topic["session"], **payload,
            })
            with db.write():
                db.release(topic, token, answer.session)
                if answer.tool_call is not None:
                    if "tools" not in payload:
                        raise BridgeError("本轮未开放工具")
                    return self.apply_tool(topic, sender, answer.tool_call)
                if action == "plan":
                    ids = db.enqueue(topic["project"], plan_items(answer.text))
        except BridgeError:
            with db.write():
                db.release(topic, token)
            raise
        if action == "plan":
            return self.assigned(ids)
        if action == "ask":
            return answer.text[:4000]
        return "最近 30 个任务的汇总\n" + answer.text[:4000]

    def assigned(self, ids):
        if self.auto_run:
            self.run_list(ids)
        lines = []
        for key in ids:
            job = self.store.one("""SELECT t.*,p.name AS worker,p.profile,p.project FROM tasks t
                                    JOIN topics p ON p.id=t.topic WHERE t.id=?""", key)
            line = display(job)
            if job["state"] == "queued":
                where = "本话题"
                if job["profile"] != self.profile.name:
                    title = self.store.directory.get((job["project"], job["worker"]), {}).get("title")
                    where = f'「{title}」话题' if title else "对应 Worker 话题"
                    where += f'提及机器人（{job["profile"]}）并'
                line += f"（在{where}发送 !wg run）"
            lines.append(line)
        return "\n".join(lines)

    def run_list(self, ids):
        results = []
        for key in ids:
            row = self.run_one(key)
            if row:
                results.append(display(row))
        return "\n".join(results) or "当前 profile 暂无可执行任务，忙碌话题的任务仍在队列中"

    def run_one(self, key):
        db, p = self.store, self.profile
        token = str(uuid.uuid4())
        with db.write():
            job = db.one("SELECT * FROM tasks WHERE id=? AND state='queued'", key)
            if not job:
                return None
            topic = db.one("SELECT * FROM topics WHERE id=?", job["topic"])
            if topic["profile"] != p.name or topic["token"]:
                return None
            db.check(topic, p)
            db.claim(topic, token, p.agent.timeout)
            db.query("UPDATE tasks SET state='running',attempt=attempt+1 WHERE id=?", key)
            job = db.one("SELECT * FROM tasks WHERE id=?", key)
        try:
            response = invoke(p.agent, {
                "action": "work", "session": topic["session"], "project": topic["project"],
                "worker": topic["name"], "id": key, "attempt": job["attempt"], "task": job["task"],
            })
            with db.write():
                db.release(topic, token, response.session)
                db.finish(job, "review", response.text)
        except BridgeError as exc:
            with db.write():
                db.release(topic, token)
                db.finish(job, "failed", str(exc))
        return db.jobs(topic["project"], number=key)[0]

    def work(self, project):
        if project not in self.profile.chats.values():
            raise BridgeError("当前 profile 未注册此项目")
        self.store.expire()
        ids = [j["id"] for j in self.store.jobs(project, queued_for=self.profile.name, limit=16)]
        return self.run_list(ids) if ids else None
