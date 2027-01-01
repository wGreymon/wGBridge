from copy import deepcopy
from itertools import count
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from wgbridge import BridgeError
from wgbridge.adapters import Reply
from wgbridge.config import Config
from wgbridge.lark import Event, notify
from wgbridge.router import Router
from wgbridge.store import Store

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/pilot.example.json"


class FixedTopicTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "pilot.json"
        self.data = json.loads(EXAMPLE.read_text())
        self.cfg = Config(self.path, self.data)
        self.db = Store(self.cfg.db)
        self.addCleanup(self.db.close)
        self.ids = count()

    def send(self, thread, text, *, natural=False, mid=None):
        profile = "second" if thread == "qa" else "first"
        event = Event("oc_" + profile, "omt_" + thread, mid or f"om_{next(self.ids)}",
                      "ou_" + profile, text, natural)
        return Router(self.db, self.cfg.profile(profile)).handle(event)

    def test_config_rejects_ambiguous_or_incomplete_bindings(self):
        for update in ({"name": "manager"}, {"name": "Manager"}, {"profile": "unknown"},
                       {"thread": "omt_lead"}, {"chat": "oc_other"}, {"title": "a\nb"},
                       {"anchor": "om_lead"}, {"anchor": "invalid"}, {"session": "id"},
                       {"anchor": "om_"}, {"thread": "omt_"}):
            data = deepcopy(self.data)
            data["topics"][1].update(update)
            with self.subTest(update=update):
                self.assertRaises(BridgeError, Config, self.path, data)
        for value in (None, [], {}, "oops"):
            self.assertRaises(BridgeError, Config, self.path, dict(self.data, topics=value))

    def test_registration_rolls_back_all_roles_on_error(self):
        self.db.query("""CREATE TRIGGER stop BEFORE INSERT ON topics WHEN new.name='qa'
                         BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.configure_topics(self.cfg, register=True)
        self.assertIsNone(self.db.one("SELECT * FROM topics"))
        self.assertFalse(self.db.directory)

    def test_register_without_messages_and_preserve_live_state(self):
        self.db.configure_topics(self.cfg, register=True)
        for table in ("receipts", "tasks", "drafts", "attempts"):
            self.assertIsNone(self.db.one("SELECT * FROM " + table))
        self.assertIsNone(self.db.one("SELECT * FROM topics WHERE session IS NOT NULL"))
        self.assertIsNone(self.send("other", "worker extra"))
        self.assertRaises(BridgeError, self.send, "docs", "worker extra")
        self.send("docs", "worker docs", mid="om_refreshed")
        self.send("docs", "ask 复核")
        self.send("lead", "assign docs 核对文档")
        self.db.configure_topics(self.cfg, register=True)
        topic = self.db.topic("first", "oc_first", "omt_docs")
        self.assertEqual(topic["anchor"], "om_refreshed")
        self.assertIsNotNone(topic["session"])
        self.assertEqual(len(self.db.jobs("pilot")), 1)
        self.data["agents"]["sim"]["cwd"] = "new-workspace"
        changed = Config(self.path, self.data)
        with self.assertRaisesRegex(BridgeError, "Agent 配置不符"):
            self.db.configure_topics(changed, register=True)

    def test_manager_discovers_roles_without_receiving_identifiers(self):
        self.db.configure_topics(self.cfg, register=True)
        with patch("wgbridge.router.invoke", return_value=Reply("session", "ok")) as adapter:
            self.send("lead", "有哪些话题", natural=True)
            payload = adapter.call_args.args[1]
            self.assertEqual(payload["workers"], ["docs", "qa"])
            self.assertEqual(payload["worker_topics"]["qa"], {"profile": "second", "title": "安装测试"})
            self.assertIn("workers", payload["tools"])
            self.assertNotIn("omt_", str(payload))
            self.assertNotIn("om_qa", str(payload))
            self.send("qa", "有哪些话题", natural=True)
            worker = adapter.call_args.args[1]
            self.assertNotIn("worker_topics", worker)
            self.assertNotIn("workers", worker["tools"])

    def test_two_profiles_three_sessions_and_one_remote_dispatch(self):
        self.db.configure_topics(self.cfg, register=True)
        listing = self.send("lead", "你可以看到其他的话题吧", natural=True)
        self.assertIn("qa（second） · 安装测试", listing)
        self.send("lead", "assign docs 校验文档")
        self.assertIn("确认派单 1", self.send("lead", "请让 qa 测试安装", natural=True))
        self.assertEqual(len(self.db.jobs("pilot")), 1)
        for _ in range(2):
            self.assertIn("在「安装测试」话题提及机器人（second）并发送 !wg run",
                          self.send("lead", "确认派单 1", natural=True, mid="om_yes"))
        self.assertIn("校验文档", self.send("lead", "run"))
        self.assertIn("qa（second） · 安装测试 · 排队 1", self.send("lead", "workers"))
        self.assertIn("测试安装", self.send("qa", "run"))
        session = self.db.topic("second", "oc_second", "omt_qa")["session"]
        self.send("qa", "刚刚测试了什么", natural=True)
        self.assertEqual(session, self.db.topic("second", "oc_second", "omt_qa")["session"])
        self.assertEqual(self.db.one("SELECT COUNT(DISTINCT session) FROM topics")[0], 3)
        self.assertIn("测试安装", notify(self.db, self.cfg.profile("first"), 2, "manager", False)["preview"])
        self.assertIn("#2 qa [review]", self.send("lead", "任务进度怎么样？", natural=True))
        self.send("lead", "accept 2")
        self.assertEqual([job["state"] for job in self.db.jobs("pilot")], ["done", "review"])
