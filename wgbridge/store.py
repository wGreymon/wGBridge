"""Local SQLite state. No transaction stays open while an agent runs."""
from contextlib import contextmanager
import json
import sqlite3
import time

from . import BridgeError

SCHEMA = """
CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY, project TEXT NOT NULL, name TEXT NOT NULL,
    profile TEXT NOT NULL, chat TEXT NOT NULL, thread TEXT NOT NULL,
    anchor TEXT NOT NULL, fingerprint TEXT NOT NULL, session TEXT,
    token TEXT, expires REAL,
    UNIQUE(project,name), UNIQUE(profile,chat,thread), UNIQUE(profile,session)
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, topic INTEGER NOT NULL REFERENCES topics(id),
    task TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued'
        CHECK(state IN ('queued','running','review','done','failed')),
    result TEXT NOT NULL DEFAULT '', attempt INTEGER NOT NULL DEFAULT 0,
    created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS task_queue ON tasks(topic,state);
CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic INTEGER NOT NULL REFERENCES topics(id), sender TEXT NOT NULL,
    assignments TEXT NOT NULL, expires REAL NOT NULL, UNIQUE(topic,sender)
);
CREATE TABLE IF NOT EXISTS receipts (
    profile TEXT NOT NULL, chat TEXT NOT NULL, message TEXT NOT NULL, thread TEXT NOT NULL,
    reply TEXT, PRIMARY KEY(profile,chat,message)
);
CREATE TABLE IF NOT EXISTS attempts (
    task INTEGER NOT NULL REFERENCES tasks(id), number INTEGER NOT NULL,
    state TEXT NOT NULL, result TEXT NOT NULL, finished TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(task,number)
);
"""


class Store:
    def __init__(self, path):
        self.directory = {}
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def query(self, sql, *args):
        return self.db.execute(sql, args)

    def one(self, sql, *args):
        return self.query(sql, *args).fetchone()

    @contextmanager
    def write(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def expire(self):
        # A crashed process may already have changed files. Never replay automatically.
        with self.write():
            now = time.time()
            self.query("DELETE FROM drafts WHERE expires<=?", now)
            for row in self.query("SELECT id FROM topics WHERE expires<=?", now).fetchall():
                for job in self.query("SELECT * FROM tasks WHERE topic=? AND state='running'",
                                      row["id"]).fetchall():
                    self.finish(job, "failed", "执行中断或超时，请核对产物后重试")
                self.query("UPDATE topics SET token=NULL,expires=NULL WHERE id=?", row["id"])

    def configure_topics(self, cfg, *, register=False):
        """Check the full roster before using a fixed project, including remote workers."""
        if not cfg.fixed_topics:
            return
        directory = {}
        with self.write():
            existing = set()
            for row in self.query("SELECT * FROM topics"):
                self.check(row, cfg.profile(row["profile"]))
                existing.add((row["profile"], row["chat"], row["thread"]))
            for p in cfg.profiles.values():
                for (chat, thread), binding in p.topics.items():
                    if (p.name, chat, thread) not in existing:
                        if not register:
                            raise BridgeError("固定话题尚未登记，请运行 wgbridge register --apply")
                        self.bind(p, chat, thread, binding.anchor, binding.name)
                    directory[p.chats[chat], binding.name] = {"profile": p.name, "title": binding.title}
        self.directory = directory

    def bind(self, profile, chat, thread, anchor, name):
        if not profile.accepts(chat, thread):
            raise BridgeError("当前话题未在配置中启用")
        if profile.topics is not None and profile.topics[chat, thread].name != name:
            raise BridgeError("当前话题的角色由配置指定")
        project = profile.chats[chat]
        route = (profile.name, chat, thread)
        current = self.topic(*route)
        if current:
            if current["project"] != project or current["name"] != name:
                raise BridgeError("此话题已绑定其他角色或项目")
            self.check(current, profile)
            self.query("UPDATE topics SET anchor=? WHERE id=?", anchor, current["id"])
            return
        if self.one("SELECT id FROM topics WHERE project=? AND name=?", project, name):
            raise BridgeError("该项目的角色名已被另一个话题使用")
        self.query("""INSERT INTO topics(project,name,profile,chat,thread,anchor,fingerprint)
                      VALUES(?,?,?,?,?,?,?)""",
                   project, name, *route, anchor, profile.agent.fingerprint)

    def topic(self, profile, chat, thread):
        return self.one("SELECT * FROM topics WHERE profile=? AND chat=? AND thread=?",
                        profile, chat, thread)

    @staticmethod
    def check(topic, profile):
        route = (topic["chat"], topic["thread"])
        if profile.topics is not None and (
                route not in profile.topics or profile.topics[route].name != topic["name"]):
            raise BridgeError("已有话题与固定列表不符，请核对配置或使用独立数据库")
        if (topic["profile"] != profile.name or profile.chats.get(topic["chat"]) != topic["project"]
                or topic["fingerprint"] != profile.agent.fingerprint):
            raise BridgeError("话题绑定与当前 profile、项目或 Agent 配置不符")

    def workers(self, project):
        return {r["name"]: r["id"] for r in self.query(
            "SELECT * FROM topics WHERE project=? AND name<>'manager' ORDER BY name", project)}

    def worker_counts(self, project):
        # Count the entire queue, including idle workers, independently of the status page.
        return self.query("""
            SELECT p.name, p.profile,
                   COUNT(CASE WHEN t.state='queued' THEN 1 END) AS queued,
                   COUNT(CASE WHEN t.state='running' THEN 1 END) AS running,
                   COUNT(CASE WHEN t.state='review' THEN 1 END) AS review,
                   COUNT(CASE WHEN t.state='done' THEN 1 END) AS done,
                   COUNT(CASE WHEN t.state='failed' THEN 1 END) AS failed
            FROM topics p LEFT JOIN tasks t ON t.topic=p.id
            WHERE p.project=? AND p.name<>'manager'
            GROUP BY p.id ORDER BY p.name""", project).fetchall()

    def validated(self, project, assignments):
        if not isinstance(assignments, list) or not 1 <= len(assignments) <= 16:
            raise BridgeError("每次需要分配 1–16 个任务")
        workers = self.workers(project)
        items = []
        for item in assignments:
            if not isinstance(item, dict) or set(item) != {"worker", "task"}:
                raise BridgeError("计划必须由 worker 和 task 组成")
            name, task = item["worker"], item["task"]
            if not isinstance(name, str) or name not in workers:
                raise BridgeError("目标 Worker 尚未在该项目注册")
            if not isinstance(task, str) or not task.strip() or len(task) > 8000:
                raise BridgeError("任务需包含 1–8000 个字符")
            try:
                task.encode("utf-8")
            except UnicodeError as exc:
                raise BridgeError("任务必须是有效的 UTF-8 文本") from exc
            items.append((workers[name], task.strip()))
        return items

    def enqueue(self, project, assignments):
        items = self.validated(project, assignments)
        return [self.query("INSERT INTO tasks(topic,task) VALUES(?,?)", *item).lastrowid
                for item in items]

    def draft(self, topic, sender, assignments):
        self.validated(topic["project"], assignments)
        # Never truncate the text that the operator is about to authorize.
        body = "\n".join(f'{a["worker"]} → {json.dumps(a["task"].strip(), ensure_ascii=False)}'
                         for a in assignments)
        if len(body) > 3000:
            raise BridgeError("草案过长，请缩短任务描述或分批派单")
        self.query("DELETE FROM drafts WHERE topic=? AND sender=?", topic["id"], sender)
        key = self.query("INSERT INTO drafts(topic,sender,assignments,expires) VALUES(?,?,?,?)",
                         topic["id"], sender, json.dumps(assignments), time.time() + 900).lastrowid
        return f"派单草案 #{key}（尚未入队）\n{body}\n请在 15 分钟内在本话题 @ 我并发送「确认派单 {key}」"

    def confirm(self, topic, sender, key):
        # The caller holds the same write transaction for consumption and enqueue.
        row = self.one("SELECT * FROM drafts WHERE id=? AND topic=? AND sender=? AND expires>?",
                       key, topic["id"], sender, time.time())
        if not row:
            raise BridgeError("没有可确认的草案，请核对操作者、话题、编号和有效期")
        ids = self.enqueue(topic["project"], json.loads(row["assignments"]))
        self.query("DELETE FROM drafts WHERE id=?", key)
        return ids

    def jobs(self, project, name="manager", number=None, *, queued_for=None, limit=30):
        sql = """SELECT t.*,p.name AS worker,p.profile,p.chat,p.project
                 FROM tasks t JOIN topics p ON t.topic=p.id WHERE p.project=?"""
        args = [project]
        if name != "manager":
            sql += " AND p.name=?"
            args.append(name)
        if number is not None:
            sql += " AND t.id=?"
            args.append(number)
        if queued_for:
            sql += " AND p.profile=? AND t.state='queued' ORDER BY t.id"
            args.append(queued_for)
        else:
            sql += " ORDER BY t.id DESC"
        return self.query(sql + " LIMIT ?", *args, limit).fetchall()

    def review(self, project, number, action):
        rows = self.jobs(project, number=number)
        if not rows:
            raise BridgeError("本项目找不到该任务")
        state = rows[0]["state"]
        if action == "accept" and state == "review":
            self.query("UPDATE tasks SET state='done' WHERE id=?", number)
        elif action == "retry" and state in ("failed", "review"):
            self.query("UPDATE tasks SET state='queued',result='' WHERE id=?", number)
        else:
            raise BridgeError("当前任务状态不允许该操作")

    def claim(self, topic, token, timeout):
        if topic["token"]:
            raise BridgeError("此话题已有运行中的任务")
        self.query("UPDATE topics SET token=?,expires=? WHERE id=?",
                   token, time.time() + timeout + 30, topic["id"])

    def release(self, topic, token, session=None):
        if session and self.one("SELECT id FROM topics WHERE profile=? AND session=? AND id<>?",
                                topic["profile"], session, topic["id"]):
            raise BridgeError("Agent 返回了其他话题正在使用的会话")
        updated = self.query("""UPDATE topics SET token=NULL,expires=NULL,session=COALESCE(?,session)
                                WHERE id=? AND token=?""", session, topic["id"], token)
        if not updated.rowcount:
            raise BridgeError("本次执行已过期，丢弃延迟返回的结果")

    def finish(self, job, state, result):
        self.query("UPDATE tasks SET state=?,result=? WHERE id=?", state, result, job["id"])
        self.query("INSERT INTO attempts(task,number,state,result) VALUES(?,?,?,?)",
                   job["id"], job["attempt"], state, result)
