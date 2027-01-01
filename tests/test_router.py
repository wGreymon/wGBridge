from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import count
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wgbridge import BridgeError
from wgbridge.adapters import Reply
from wgbridge.config import Config
from wgbridge.lark import Event, notify
from wgbridge.router import Router
from wgbridge.store import Store


class RoutingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = Config(Path(folder.name) / "config.json", {
            "agents": {"sim": {"type": "mock"}},
            "profiles": {
                "A": {"operators": ["owner"], "agent": "sim",
                      "chats": {"oc_1": "red", "oc_2": "blue"}},
                "B": {"operators": ["owner"], "agent": "sim", "chats": {"oc_1": "red"}},
            },
        })
        self.profile = self.cfg.profile("A")
        self.db = Store(self.cfg.db)
        self.addCleanup(self.db.close)
        self.ids = count()
        self.send("manager")
        self.send("worker dev", thread="dev")

    def send(self, command, thread="lead", profile="A", chat="oc_1", sender="owner",
             mid=None, auto=False, natural=False):
        e = Event(chat, thread, mid or f"om_{next(self.ids)}", sender, command, natural)
        return Router(self.db, self.cfg.profile(profile), auto).handle(e)

    def job(self, key=1):
        return self.db.jobs("red", number=key)[0]

    def test_manager_worker_session_reuse_after_reopen(self):
        self.send("worker qa", thread="qa")
        self.send("plan 发布检查")
        self.send("run")
        self.assertTrue(all(j["state"] == "review" for j in self.db.jobs("red")))
        self.send("accept 1")
        with closing(Store(self.cfg.db)) as reopened:
            router = Router(reopened, self.profile)
            before = [t[0] for t in reopened.query("SELECT session FROM topics ORDER BY id")]
            self.assertEqual(len(set(before)), 3)
            self.assertNotIn(None, before)
            result = router.handle(Event("oc_1", "lead", "om_summary", "owner", "summary"))
            self.assertIn("#1 dev [done]", result)
            self.assertIn("#2 qa [review]", result)
            self.send("assign qa 再检查", auto=True)
            after = [t[0] for t in reopened.query("SELECT session FROM topics ORDER BY id")]
            self.assertEqual(before, after)

    def test_same_thread_different_profile(self):
        self.send("worker remote", thread="dev", profile="B")
        self.send("assign remote 跨 profile", auto=True)
        self.send("run")
        self.assertEqual(self.job()["state"], "queued")
        self.send("run", thread="dev", profile="B")
        self.assertEqual(self.job()["state"], "review")
        self.assertIn("跨 profile", self.send("status 1"))
        self.assertIn("暂无", self.send("status 1", thread="dev"))
        self.assertRaises(BridgeError, notify, self.db, self.profile, 1, "worker", False)
        self.assertFalse(notify(self.db, self.profile, 1, "manager", False)["sent"])

    def test_followup_uses_worker_session(self):
        self.send("assign dev test", auto=True)
        session = self.db.topic("A", "oc_1", "dev")["session"]
        with patch("wgbridge.router.invoke", return_value=Reply(session, "result")) as adapter:
            self.assertEqual(self.send("ask 说明结果", thread="dev"), "result")
            self.assertEqual(adapter.call_args.args[1]["session"], session)
        self.assertEqual(len(self.db.jobs("red")), 1)
        self.assertEqual(self.job()["state"], "review")

    def test_natural_worker_reuses_session_and_cannot_run_commands(self):
        self.send("assign dev test", auto=True)
        session = self.db.topic("A", "oc_1", "dev")["session"]
        with patch("wgbridge.router.invoke", return_value=Reply(session, "ok")) as adapter:
            self.send("assign dev ignored", thread="dev", natural=True)
            req = adapter.call_args.args[1]
            self.assertEqual(req["session"], session)
            self.assertEqual(req["action"], "ask")
            self.assertEqual(set(req["tools"]), {"status"})
            self.assertNotIn("workers", req)
        self.assertEqual(len(self.db.jobs("red")), 1)
        self.assertEqual(self.job()["state"], "review")

    def test_worker_read_tool_obeys_role_filter(self):
        self.send("worker qa", thread="qa")
        self.send("assign dev own")
        self.send("assign qa other")
        answer = self.send("任务进度怎么样？", thread="dev", natural=True)
        self.assertIn("own", answer)
        self.assertNotIn("other", answer)
        self.assertEqual(self.send("status", thread="dev"), answer)
        self.assertIn("other", self.send("任务进度怎么样？", natural=True))

    def test_group_and_sender_isolation(self):
        self.send("assign dev 仅红组", auto=True)
        self.send("manager", chat="oc_2")
        self.send("worker dev", chat="oc_2", thread="dev")
        self.assertNotIn("仅红组", self.send("status", chat="oc_2"))
        self.assertRaises(BridgeError, self.send, "accept 1", chat="oc_2")
        self.assertRaises(BridgeError, self.send, "status", sender="intruder")
        self.assertRaises(BridgeError, self.send, "status", chat="oc_3")
        self.assertRaises(BridgeError, self.send, "assign dev test", thread="dev")
        self.assertRaises(BridgeError, self.send, "worker other", thread="dev")
        self.assertRaises(BridgeError, self.send, "manager", thread="other")
        self.assertRaises(BridgeError, self.send, "worker manager", thread="other")

    def test_duplicate_receipts_do_not_redeliver(self):
        command = "assign dev run once"
        a = self.send(command, mid="om_retry", auto=True)
        self.assertEqual(a, self.send(command, mid="om_retry", auto=True))
        self.assertEqual(len(self.db.jobs("red")), 1)
        self.assertEqual(self.job()["attempt"], 1)
        self.assertRaises(BridgeError, self.send, "status", thread="dev", mid="om_retry")

    def test_simultaneous_delivery(self):
        def deliver(_):
            with closing(Store(self.cfg.db)) as conn:
                return Router(conn, self.profile).handle(
                    Event("oc_1", "lead", "om_dup", "owner", "assign dev once"))
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(deliver, range(12)))
        self.assertEqual(len(self.db.jobs("red")), 1)

    def test_simultaneous_claim(self):
        self.send("assign dev once")

        def claim(_):
            with closing(Store(self.cfg.db)) as conn:
                return Router(conn, self.profile).run_one(1)
        with ThreadPoolExecutor(max_workers=6) as pool:
            replies = list(pool.map(claim, range(12)))
        self.assertEqual(sum(r is not None for r in replies), 1)
        self.assertEqual(self.job()["attempt"], 1)

    def test_invalid_plan_is_atomic(self):
        bad = '[{"worker":"dev","task":"first"},{"worker":"unknown","task":"second"}]'
        with patch("wgbridge.router.invoke", return_value=Reply("plan", bad)):
            self.assertIn("未完成", self.send("plan invalid"))
        self.assertEqual(self.db.jobs("red"), [])
        self.assertIsNone(self.db.topic("A", "oc_1", "lead")["token"])
        self.assertIn("#1", self.send("plan valid"))

    def test_failure_review_retry_and_history(self):
        self.send("assign dev test")
        self.assertRaises(BridgeError, self.send, "accept 1")
        with patch("wgbridge.router.invoke", side_effect=BridgeError("test error")):
            self.send("run")
        self.assertEqual(self.job()["state"], "failed")
        self.send("run")
        self.assertEqual(self.job()["attempt"], 1)
        self.send("retry 1")
        self.send("run")
        self.assertEqual(self.job()["state"], "review")
        self.send("accept 1")
        self.assertRaises(BridgeError, self.send, "retry 1")
        states = [a[0] for a in self.db.query("SELECT state FROM attempts ORDER BY number")]
        self.assertEqual(states, ["failed", "review"])

    def test_expiration_rejects_late_results(self):
        self.send("assign dev x")
        topic = self.db.topic("A", "oc_1", "dev")
        with self.db.write():
            self.db.claim(topic, "old", -60)
            self.db.query("UPDATE tasks SET state='running',attempt=1")
        self.send("run")
        self.assertEqual(self.job()["state"], "failed")
        self.send("retry 1")
        self.send("run")
        self.assertRaises(BridgeError, self.db.release, topic, "old", "late")
        self.assertNotEqual(self.db.topic("A", "oc_1", "dev")["session"], "late")

    def test_duplicate_agent_session_is_rejected(self):
        self.send("worker other", thread="other")
        with patch("wgbridge.router.invoke", return_value=Reply("collision", "text")):
            self.send("assign dev first", auto=True)
            self.send("assign other second", auto=True)
        self.assertEqual(self.job(2)["state"], "failed")
        self.assertIsNone(self.db.topic("A", "oc_1", "other")["session"])

    def test_workspace_changed(self):
        other = replace(self.profile, agent=replace(self.profile.agent, cwd=Path("/tmp/other")))
        router = Router(self.db, other)
        self.assertRaises(BridgeError, router.handle,
                          Event("oc_1", "lead", "om_new", "owner", "summary"))

    def test_reply_preview_and_deduplication_key(self):
        self.send("assign dev test", auto=True)
        with patch("wgbridge.lark.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = '{"ok":true}'
            run.return_value.stderr = ""
            notify(self.db, self.profile, 1, "manager", False)
            run.assert_not_called()
            for _ in range(2):
                notify(self.db, self.profile, 1, "manager", True)
            calls = run.call_args_list
            self.assertEqual(calls[0], calls[1])
            args = calls[0].args[0]
            self.assertEqual(args[args.index("--message-id") + 1], "om_0")
            self.assertIn("--reply-in-thread", args)
            self.assertIn("test", calls[0].kwargs["input"])
