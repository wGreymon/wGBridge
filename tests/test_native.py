"""Standalone transport, topic provisioning and scheduling without a live bot."""
from contextlib import closing, redirect_stdout
from io import StringIO
from itertools import count
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wgbridge import BridgeError
from wgbridge.config import Agent
from wgbridge.native import CHANNEL, remember_workspace, serve, start, workspace
from wgbridge.store import Store
from wgbridge.team import dispatch

OWNER = "ou_owner"
AGENT = Agent("test", "mock", (), Path("/tmp"), 30, "read-only")


class TeamTests(unittest.TestCase):
    def setUp(self):
        self.db = Store(":memory:")
        self.addCleanup(self.db.close)
        self.ids = count()
        self.create = Mock(return_value={"thread": "omt_qa", "anchor": "om_anchor"})

    def send(self, text, **updates):
        msg = dict(chatId="oc_one", threadId="omt_lead", messageId=f"om_{next(self.ids)}",
                   chatType="group", senderId=OWNER, senderType="user", mentionedBot=True,
                   rawContentType="text", content=text)
        msg.update(updates)
        return dispatch(self.db, AGENT, OWNER, msg, self.create)

    def test_first_task_confirmation_delivery_and_replay(self):
        req = "创建测试话题，检查安装步骤"
        draft = self.send(req, messageId="om_first")
        self.assertIn("确认派单 1", draft["reply"])
        self.assertFalse(draft["updates"])
        self.assertEqual(self.send(req, messageId="om_first"), {})
        self.create.assert_called_once_with("测试")
        self.assertIsNone(self.db.one("SELECT * FROM tasks"))
        self.assertIn("测试（codex）", self.send("你能看到其他话题吗？")["reply"])
        self.assertIn("测试（codex）", self.send("你好，现在你能看到其他的话题了吗？")["reply"])
        self.assertRaises(BridgeError, self.send, "确认派单 1", threadId="omt_qa")
        result = self.send("确认派单 1", messageId="om_yes")
        self.assertEqual(result["updates"][0]["anchor"], "om_anchor")
        self.assertIn("[review]", result["reply"])
        self.assertIn("检查安装步骤", result["updates"][0]["text"])
        self.assertEqual(self.send("确认派单 1", messageId="om_yes"), {})
        self.assertRaises(BridgeError, self.send, "确认派单 1")
        self.assertIn("已验收", self.send("验收 1")["reply"])
        self.assertIn("[done]", self.send("任务进度怎么样？")["reply"])
        self.assertEqual(self.db.one("SELECT count(*) FROM attempts")[0], 1)
        self.send("创建测试话题，第二次检查")
        self.create.assert_called_once()

    def test_existing_topics_and_isolation(self):
        self.send("你负责测试", threadId="omt_qa")
        self.assertIn("确认派单 1", self.send("让 测试 检查说明")["reply"])
        self.assertIn("已设为管理", self.send("这里是管理话题", chatId="oc_two")["reply"])
        self.assertIn("0 个", self.send("有哪些话题", chatId="oc_two")["reply"])
        self.assertRaises(BridgeError, self.send, "确认派单 1", chatId="oc_two")
        self.assertRaises(BridgeError, self.send, "创建开发话题", threadId="omt_qa")
        self.assertRaises(BridgeError, self.send, "创建开发话题", threadId="omt_third")
        self.create.assert_not_called()

    def test_untrusted_events_are_inert(self):
        for change in ({"senderId": "ou_other"}, {"senderType": "bot"}, {"senderType": None},
                       {"chatType": "p2p"}, {"mentionedBot": False}, {"rawContentType": "post"},
                       {"resources": [{}]}, {"mentionAll": True}, {"messageId": "../invalid"}):
            with self.subTest(change=change):
                self.assertEqual(self.send("创建测试话题，检查安装步骤", **change), {})
        self.assertIn("话题内", self.send("创建测试话题", threadId=None)["reply"])
        self.assertIn("话题内", self.send("你好")["reply"])
        self.create.assert_not_called()
        self.assertIsNone(self.db.one("SELECT * FROM topics"))

    def test_creation_failure_does_not_schedule(self):
        for response in ({}, {"anchor": "om_missing"}, {"thread": "omt_lead", "anchor": "om_a"}):
            self.create.return_value = response
            self.assertRaisesRegex(BridgeError, "未能登记", self.send, "创建开发话题，检查代码")
        self.assertIsNone(self.db.one("SELECT * FROM topics"))
        self.assertIsNone(self.db.one("SELECT * FROM drafts"))
        self.assertIsNone(self.db.one("SELECT * FROM tasks"))


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    @patch("wgbridge.native.shutil.which", return_value="/bin/codex")
    def test_workspace_is_stable_and_access_cannot_change_silently(self, _):
        agent = workspace(self.home, self.home, False)
        self.assertFalse((self.home / "workspace.json").exists())
        remember_workspace(self.home, agent)
        self.assertEqual(agent, workspace(self.home, None, False))
        self.assertRaises(BridgeError, workspace, self.home, None, True)
        self.assertRaises(BridgeError, workspace, self.home, self.home.parent, False)

    def test_invalid_record_fails_closed(self):
        (self.home / "workspace.json").write_text('{"cwd": "relative"}')
        self.assertRaisesRegex(BridgeError, "工作目录记录", workspace, self.home, None, False)

    def test_exclusive_lock(self):
        import fcntl
        with (self.home / "runtime.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertRaisesRegex(BridgeError, "实例", start, SimpleNamespace(home=self.home))

    @unittest.skipUnless(shutil.which("node"), "requires Node.js")
    def test_node_host_to_python_and_back(self):
        # Use the production request / response loop over a real inherited socket.
        harness = Path(__file__).with_name("fake_channel.cjs")
        parent, child = socket.socketpair()
        with parent, child:
            parent.settimeout(10)
            with subprocess.Popen(["node", harness, CHANNEL / "host.cjs", self.home, str(child.fileno())],
                                  pass_fds=(child.fileno(),), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) as proc:
                child.close()
                try:
                    with parent.makefile("rwb") as stream, redirect_stdout(StringIO()):
                        with self.assertRaisesRegex(BridgeError, "已退出"):
                            serve(stream, self.home, AGENT)
                    out, err = proc.communicate(timeout=5)
                    self.assertEqual(proc.returncode, 0, err)
                    self.assertNotIn("fixture-secret", out + err)
                    self.assertIn("test passed", out)
                finally:
                    if proc.poll() is None:
                        proc.kill()
        self.assertEqual((self.home / "app.json").stat().st_mode & 0o777, 0o600)
        with closing(Store(next(self.home.glob("team-*.sqlite3")))) as db:
            self.assertEqual(db.one("SELECT count(*) FROM tasks")[0], 1)
            self.assertEqual(db.one("SELECT state FROM tasks")[0], "review")
