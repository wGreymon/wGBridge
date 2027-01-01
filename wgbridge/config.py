"""Only local configuration chooses executables, projects and operator access."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re

from . import BridgeError


def config_path():
    return Path(os.getenv("WGBRIDGE_CONFIG", "~/.config/wgbridge/config.json")).expanduser().resolve()


def valid_name(value):
    return isinstance(value, str) and re.fullmatch(r"[\w.-]{1,48}", value) is not None


def is_id(value):
    return isinstance(value, str) and re.fullmatch(r"[\w.-]{1,160}", value) is not None


def check_command(command):
    if not (isinstance(command, list) and command and
            all(isinstance(x, str) and x and "\0" not in x for x in command)):
        raise BridgeError("command 和 fallback 必须是非空参数数组")
    if Path(command[0]).name == "wgbridge-proxy":
        raise BridgeError("请使用真实 Agent 的可执行文件，避免递归调用代理")
    return (os.path.expanduser(command[0]), *command[1:])


@dataclass(frozen=True)
class Agent:
    name: str
    kind: str
    command: tuple
    cwd: Path
    timeout: int
    sandbox: str

    @property
    def fingerprint(self):
        data = [self.name, self.kind, self.command, str(self.cwd), self.sandbox]
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()


@dataclass(frozen=True)
class Binding:
    name: str
    anchor: str
    title: str


@dataclass(frozen=True)
class Profile:
    name: str
    operators: tuple
    chats: dict
    agent: Agent
    fallback: tuple
    topics: dict | None = None

    def accepts(self, chat, thread):
        return (is_id(chat) and chat in self.chats and
                (self.topics is None or (is_id(thread) and (chat, thread) in self.topics)))


class Config:
    def __init__(self, path, data):
        if not isinstance(data, dict) or not all(isinstance(data.get(k), dict) and data[k]
                                                  for k in ("agents", "profiles")):
            raise BridgeError("配置需要 agents 和 profiles")
        self.db = path.with_suffix(".sqlite3")
        self.auto_run = data.get("auto_run", False)
        if type(self.auto_run) is not bool:
            raise BridgeError("auto_run 必须是布尔值")
        agents = {}
        for name, item in data["agents"].items():
            if not valid_name(name) or not isinstance(item, dict):
                raise BridgeError("Agent 配置无效")
            kind = item.get("type")
            if kind not in ("mock", "codex", "json"):
                raise BridgeError("适配器类型应为 mock、codex 或 json")
            command = () if kind == "mock" else check_command(item.get("command"))
            cwd, timeout = item.get("cwd", "."), item.get("timeout", 300)
            sandbox = item.get("sandbox", "read-only")
            if not isinstance(cwd, str) or type(timeout) is not int or not 1 <= timeout <= 7200:
                raise BridgeError("请检查 Agent 工作目录和超时秒数（1–7200）")
            if sandbox not in ("read-only", "workspace-write"):
                raise BridgeError("仅支持 read-only 和 workspace-write")
            base = (path.parent / Path(cwd).expanduser()).resolve()
            agents[name] = Agent(name, kind, command, base, timeout, sandbox)
        self.profiles = {}
        self.fixed_topics = "topics" in data
        for name, item in data["profiles"].items():
            if not valid_name(name) or not isinstance(item, dict):
                raise BridgeError("profile 配置无效")
            ops, chats, key = item.get("operators"), item.get("chats"), item.get("agent")
            if not (isinstance(ops, list) and ops and all(map(is_id, ops))):
                raise BridgeError("每个 profile 需要至少一个授权操作者")
            if not (isinstance(chats, dict) and chats and all(map(is_id, chats))
                    and all(map(valid_name, chats.values())) and len(set(chats.values())) == len(chats)):
                raise BridgeError("每个 profile 的 chats 需要一一对应的群 ID 和项目名")
            if not valid_name(key) or key not in agents:
                raise BridgeError("profile 引用了未知 Agent")
            fallback = check_command(item.get("fallback", ["codex"]))
            self.profiles[name] = Profile(name, tuple(ops), chats, agents[key], fallback,
                                          {} if self.fixed_topics else None)
        if self.fixed_topics:
            self.load_topics(data["topics"])

    def load_topics(self, topics):
        if not isinstance(topics, list) or not topics:
            raise BridgeError("topics 需要非空的话题列表")
        roles, anchors = set(), set()
        for item in topics:
            if not isinstance(item, dict) or set(item) - {"profile", "chat", "thread", "name", "anchor", "title"}:
                raise BridgeError("话题配置字段无效")
            profile, chat, thread = item.get("profile"), item.get("chat"), item.get("thread")
            name, anchor, title = item.get("name"), item.get("anchor"), item.get("title", "")
            if not (valid_name(profile) and is_id(chat)
                    and is_id(thread) and thread.startswith("omt_") and len(thread) > 4
                    and is_id(anchor) and anchor.startswith("om_") and len(anchor) > 3 and valid_name(name)
                    and (name == "manager" or name.lower() != "manager")
                    and isinstance(title, str) and len(title) <= 80 and title.isprintable()):
                raise BridgeError("请检查话题的 profile、群、话题 ID、角色名、锚点和标题")
            p = self.profile(profile)
            if chat not in p.chats:
                raise BridgeError("话题所属群未在该 profile 注册")
            role = (p.chats[chat], name)
            if (chat, thread) in p.topics or role in roles or (profile, anchor) in anchors:
                raise BridgeError("话题路由、项目角色或锚点重复")
            roles.add(role)
            anchors.add((profile, anchor))
            p.topics[chat, thread] = Binding(name, anchor, title.strip())

    def profile(self, name):
        if name not in self.profiles:
            raise BridgeError("当前 profile 未在 wGBridge 注册")
        return self.profiles[name]

    @classmethod
    def load(cls, path):
        try:
            return cls(path, json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise BridgeError("无法读取 wGBridge 配置，请运行 wgbridge init 或检查 JSON") from exc
