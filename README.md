# wGBridge

在飞书群内用管理话题分配任务，每个执行话题保留独立的 Agent 会话。v0.3 开发版可直接连接飞书，首次启动扫码创建一个专用机器人。已通过离线测试，真实飞书联调待验证。见[路线图](ROADMAP.md)。

## 快速开始

Linux / WSL 需要 curl、带 SQLite 的 Python 3.10+、Node.js 22.12+（含 npm）和已登录的 Codex CLI。在希望机器人工作的项目目录运行以下命令。

~~~bash
curl -fsSL https://raw.githubusercontent.com/wGreymon/wGBridge/main/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
wgbridge start
~~~

首次启动会用 npm 在私有目录准备锁定版本的飞书 SDK，然后显示二维码。扫码完成应用创建，保持终端运行，把新机器人拉入**话题群**。每次发消息都用飞书的 @ 功能选中它。

1. 在管理话题说「创建测试话题，检查安装步骤」。机器人登记当前管理话题，创建或复用已登记的「测试」话题，返回派单草案。
2. 核对内容，在原话题说「确认派单 1」，编号以实际草案为准。执行完成后，管理话题收到摘要，测试话题收到结果。可在管理话题说「任务进度」或「验收 1」，验收使用任务号。
3. 已有执行话题时，在该话题说「你负责测试」，然后在管理话题说「让 测试 检查安装步骤」。也可以先用「这里是管理话题」登记管理角色。查询「有哪些话题」只返回本项目登记的分工。

一体模式只接受应用所有者直接 @ 机器人的群话题纯文字。群内结果对群成员可见。每群一个项目，同一机器人下的项目共用本地工作目录，任务串行执行。创建话题需要能查询群类型并发消息，无法取得话题 ID 时可在对应话题内回复并手动指定角色。程序不会扫描群历史。仅在可信群和工作目录使用。

- 默认只读。需要改项目文件时，从首次启动起使用 `wgbridge start --workspace-write`。按 Ctrl+C 停止，使用相同参数重启，首次工作目录会保留。用 `--home` 可为另一个独立机器人指定新的私有目录。
- `wgbridge start --check` 会准备 SDK 并检查本地依赖，不扫码、不连接飞书、不验证模型登录。纯离线演示用 `wgbridge demo`，只需 Python 标准库。
- 应用凭据、工作目录记录、SQLite 数据和 SDK 默认保存在 `~/.config/wgbridge/native/`。凭据文件为本地明文，权限 600。不要分享该目录或提交到 Git。更新时重跑 curl 命令。卸载用 `sh ~/.local/lib/wgbridge/install.sh --uninstall`，保留数据目录。
- 首次启动即可新建应用。一体模式不读取已有 Bridge 的私有配置。需要沿用旧机器人、固定话题或多个 profile 时可使用下方兼容模式。两种模式使用独立数据库。

## 上游与许可

wGBridge 采用 [MIT 许可证](LICENSE)。第三方组件沿用各自的许可证，详见[第三方许可说明](THIRD_PARTY_NOTICES.md)。

一体模式直接使用飞书 Channel SDK，接入设计参考 [lark-channel-bridge 0.7.1](https://github.com/zarazhangrui/lark-coding-agent-bridge)。兼容模式由上游接收消息，可通过 [lark-cli](https://github.com/larksuite/cli) 回传结果。

## 兼容模式 · 飞书里的用法

接入代理后，每次在目标群话题内用飞书的提及功能选中机器人，再发送一条消息。可以在多个话题提及同一个机器人。注册时在话题内回复，确保 Bridge 收到了 threadId。

### 用自然语言协作

1. 在管理话题发送 `!wg manager`，在测试话题发送 `!wg worker qa`。每个话题只需绑定一次。
   在管理话题问「你可以看到其他的话题吧」或发送 `!wg workers`，可以核对已登记的 Worker、负责的机器人和任务统计。查询只使用本地登记和任务数据，无需读取飞书历史。
2. 在管理话题说「请让 qa 检查安装步骤」。支持工具的 Agent 可以提出派单草案。检查 Worker 和任务内容后，在同一话题回复「确认派单 1」，把 1 换成实际草案编号。
3. 按默认配置，在测试话题发送 `!wg run` 领取任务。执行后直接问「刚才检查了哪些步骤？」即可续接执行时的会话。
4. 在管理话题问「任务进度怎么样？」。Agent 调用 status 时，系统会返回数据库中的进度。也可用 `!wg status` 直接查询。

只有发起草案的操作者能在原 Manager 话题确认。草案 15 分钟内有效，每人每个管理话题只保留最新一份。确认后才创建任务。重复确认不会再创建一份。草案号与任务号分开编号。显式的 `!wg assign` 和 `!wg plan` 保持直接入队的行为。

### 话题和会话

已绑定话题内，直接 @ 当前机器人的单条纯文字消息、`!wg ask` 和角色任务复用同一协作会话。仅自然语言入口提供下文列出的工具。`!wg ask` 可用于只讨论、不创建草案。首次绑定不会导入绑定前的聊天历史。

私聊、未绑定话题、缺少目标提及的普通消息、附件、卡片、合并的普通消息以及其他斜杠命令仍由原聊天入口处理。代理只将当前正文交给协作 Agent，历史引用不会触发指令。协作指令要求单条纯文字消息。

代理在解析指令前先核对消息来源和群范围。私聊或未配置群中的 `!wg` 也会原样交给普通聊天程序。已配置群中的协作指令仍校验操作者。

### 指令速查

| 位置 | 指令 | 效果 |
| --- | --- | --- |
| 统筹话题 | !wg manager | 设为项目唯一 Manager |
| 文档话题 | !wg worker docs | 注册文档 Worker |
| 测试话题 | !wg worker qa | 注册测试 Worker |
| Manager | !wg workers | 按 Worker 列出机器人 profile 和所有任务的状态计数，包含暂无任务的 Worker |
| Manager | !wg assign qa 检查安装步骤 | 给指定 Worker 排队一个任务 |
| Manager | 确认派单 1 | 确认自己的第 1 号草案，也可用 !wg confirm 1 |
| Manager | !wg plan 校验发布材料 | 由 Manager 调用 Agent 拆分，校验通过后批量排队 |
| 任一角色 | !wg run | 领取可执行任务。Manager 领取本项目本 profile 的任务，Worker 只领取自己的任务 |
| 任一角色 | !wg ask 上次结论的依据是什么 | 在本角色的协作会话中追问 |
| 任一角色 | !wg status | 列出最近 15 项任务，Worker 仅看自己的任务 |
| 任一角色 | !wg status 1 | 查看任务详情与结果摘要 |
| Manager | !wg accept 1 | 验收待审结果 |
| Manager | !wg retry 1 | 让失败或待审任务重新排队，保留已完成的尝试记录 |
| Manager | !wg summary | 由 Manager 对最近 30 项任务的快照做汇总 |

任务编号取自实际回执。状态通常依次为 queued → running → review → done。失败会进入 failed。任务失败、超时或进程中断后，先检查已有产物，再显式 retry 和 run。

## 兼容模式 · 接入已有 Bridge

### 1. 创建配置

先选一个测试 profile 和测试群。下面的名字和 ID 都是占位符，需要换成相应应用下的实际值。这个示例使用内置模拟器，默认普通聊天交给 codex。

~~~bash
wgbridge init --profile first --chat oc_example --operator ou_example --project sample
wgbridge doctor
~~~

默认配置文件为 ~/.config/wgbridge/config.json，同目录下的 config.sqlite3 保存状态。可在启动宿主前用 WGBRIDGE_CONFIG 指定另一个绝对文件路径，或为单次 CLI 使用全局选项 --config。init 独占创建，不覆盖已有配置。真实部署和模拟演练使用独立配置文件与数据库。

要用自己的程序，可以直接初始化为 JSON 适配器。安装脚本将示例放在 `~/.local/lib/wgbridge/examples/`。下面是另一套独立的演示配置，命令必须放在最后。

~~~bash
wgbridge --config .wgbridge/custom.json init \
  --profile first --chat oc_example --operator ou_example --project sample \
  --adapter json --cwd "$PWD" --command python3 "$HOME/.local/lib/wgbridge/examples/agent.py"
wgbridge --config .wgbridge/custom.json doctor
~~~

接入 Codex 时使用 --adapter codex --cwd /absolute/path/to/workspace。默认只读。可通过 --command 指定真实 Codex 兼容程序的绝对路径，普通聊天对应的程序通过 --fallback 指定。两者均应指向实际 Agent，避免代理递归。自定义 JSON 程序的执行权限由宿主控制。

[双 profile 配置](examples/config.example.json) 展示了如何注册更多机器人。每个 profile 指定操作者 open_id 列表、群 ID 到项目名的映射、Agent 名和普通聊天命令。同一项目的多个 profile 需要共享同一个配置文件和本地 SQLite 数据库，各自使用自己视角下的群 ID 与操作者 ID。只有确实需要共享任务的群才能映射到同一项目名。不同项目请使用不同名字。

#### 可选 · 只启用指定话题

已有测试群可以用[固定话题示例](examples/pilot.example.json)提前登记角色。示例由 first 负责 Manager 和 docs，second 负责 qa。复制到独立文件后，替换示例 ID、Agent 和普通聊天命令。每个话题填写所属 profile、群 chat、话题 thread、角色注册名 name 和回传锚点 anchor。锚点用该话题内的消息 ID，建议选根消息。可选的 title 用于显示话题标题，最长 80 个字符，飞书改名后需要同步更新配置。

~~~bash
mkdir -p .wgbridge
cp -n ~/.local/lib/wgbridge/examples/pilot.example.json .wgbridge/pilot.json
# 编辑本地副本，核对各应用视角下的 ID 和实际程序路径
wgbridge --config .wgbridge/pilot.json doctor
wgbridge --config .wgbridge/pilot.json register
wgbridge --config .wgbridge/pilot.json register --apply
~~~

- `register` 在内存中预演，无需连接飞书。加 `--apply` 后才在本地一次性登记整批话题。重复运行保留会话、任务和已刷新的锚点。不会生成聊天消息或启动服务。
- 配置含顶层 `topics` 时，所有 profile 只在列出的话题接收协作消息，其他话题连同 `!wg` 指令一起透传。登记后可直接在 Manager 话题查 `!wg workers`。缺少登记或已有角色与配置冲突时，系统拒绝处理协作任务。新增话题后重新登记，移除或改绑话题请使用独立配置和状态库。
- 省略顶层 `topics` 时保留原来的群内动态绑定方式。切勿将模拟数据库接到真实群。预演只能校验本地配置和登记冲突，仍需在实际群中验证机器人身份、话题和权限。

### 2. 指定入口

本机验证使用 lark-channel-bridge 0.7.1 的 Codex 调用协议。新建测试 profile 时，可以让上游在初始化时记录代理路径。下面的示例会进入上游 profile 创建流程，按实际部署需要执行。

~~~bash
proxy="$(command -v wgbridge-proxy)" &&
  LARK_CHANNEL_CODEX_BIN="$proxy" lark-channel-bridge profile create first --agent codex
~~~

已有 profile 可能保存了可执行文件路径。先记录原路径作为 fallback，通过上游支持的配置方式将测试 profile 的 Codex 可执行文件指向 wgbridge-proxy。保持原有工作目录、登录方式、访问控制和 Bridge 注入的环境变量。切回原路径即可退出代理。不要让两份服务同时消费同一应用的消息。

有些宿主查询历史时运行 `app-server --listen stdio://`，不注入 profile 环境。此时为每个 profile 使用独立入口脚本，将非 exec 调用直接交给该 profile 原来的程序。下面的绝对路径需要替换，脚本不改变 Bridge 身份。若宿主为历史查询也提供了绑定环境，代理可直接将该请求透传给 fallback。

~~~sh
#!/bin/sh
if [ "$1" != exec ]; then
    exec /absolute/path/to/original-cli "$@"
fi
export WGBRIDGE_CONFIG=/absolute/path/to/pilot.json
exec /absolute/path/to/bin/wgbridge-proxy "$@"
~~~

如果宿主已能提供 Bridge 结构化提示词，也可以在受信任的已绑定进程里将单条原始提示词送入 wgbridge ingest 的标准输入，读取标准输出作为回复。不要从用户粘贴的文本、截图、引用或模型生成内容构造授权事件。所有飞书侧命令都依赖当前 profile，禁止手动伪造其他机器人的环境。

### 3. 调度和回传

- 默认 auto_run 为 false。派单只入队，显式 !wg run 后执行。设为 true 后，assign、plan 和确认草案都会尝试同步执行本 profile 刚创建的任务。跨 profile 任务仍由目标 profile 领取。
- 想持续领取任务时，在目标 profile 的受信任宿主环境中运行 wgbridge work sample --watch，也可去掉 --watch 单次执行。需要由宿主维持进程生命周期。不要从一次性 Agent 对话启动后台进程。单次最多取 16 项，顺序执行，不同进程可并行处理不同话题。
- 结果写入共享数据库，Manager 通过 status 和 summary 查询。额外跨话题通知默认关闭。在目标话题所属的已绑定环境执行 wgbridge notify 1 --to manager 或 --to worker 仅生成本地预览。核实内容、目标和发送授权后加 --send，才调用 lark-cli 以机器人身份回复注册时的消息。通知最多包含结果前 2500 字符，不会唤醒其他机器人。若锚点消息被删除，在原话题重复绑定相同角色可刷新它。

## Agent 适配器协议 v1

[示例程序](examples/agent.py) 可直接运行。JSON 适配器由本地配置的参数数组启动，每轮从标准输入读取一个 UTF-8 JSON 对象，向标准输出写一个 JSON 对象后退出。日志走标准错误。每次请求包含 version、project、action、session。首次 session 为 null，以后传回上一次成功结果中的 ID。

| action | 附加输入 | 返回 text |
| --- | --- | --- |
| plan | goal、workers | 字符串形式的 JSON 数组，每项只有 worker、task 两个字段，1 到 16 项 |
| work | worker、id、attempt、task | 实际结果、验证记录、遗留问题 |
| ask | name、message，自然语言轮次还含 tools，Manager 另含 workers | 当前话题的回答或一次工具请求 |
| summary | tasks | 进展、风险和待验收项 |

~~~json
{"version":1,"project":"sample","action":"work","session":null,"worker":"qa","id":1,"attempt":1,"task":"检查安装步骤"}
~~~

~~~json
{"session":"qa-session-1","text":"已核对安装步骤，缺少 Python 版本要求。"}
~~~

真实适配器负责存储和恢复对话内容。会话 ID 需稳定，在同一 profile 下各话题之间不能复用。每个话题一次只能有一个在执行的协作会话。JSON 程序退出非零、超时、响应无效或会话 ID 变化均按失败处理。Codex 适配器使用 exec / resume 和 JSONL 终止事件。

### 可选的工具调用

只有请求中含有 tools 时，Agent 才能选择其中一个工具。JSON 适配器可继续返回 session 和 text，也可按下面任一示例返回 session 和 tool_call。Codex 协议适配器从最终回复读取仅含 tool_call 的完整 JSON 对象，会话 ID 取自线程事件。没有额外的 MCP 服务。

~~~json
{"session":"qa-session-1","tool_call":{"name":"status","arguments":{"id":1}}}
~~~

~~~json
{"session":"manager-session-1","tool_call":{"name":"propose","arguments":{"assignments":[{"worker":"qa","task":"检查安装步骤"}]}}}
~~~

- status 使用空参数对象查询最近任务，或用正整数 id 查询单项。Worker 仅可见自己的任务。工具结果直接回给用户。
- workers 限 Manager 使用，参数为空对象。返回本项目已绑定的 Worker 及任务统计，范围与 `!wg workers` 相同。请求中的 workers 字段仍是可派单的名称列表。固定话题模式还会给 Manager 的自然语言和 plan 请求附加 worker_topics，按注册名提供 profile 和 title，方便根据话题标题派单。
- propose 限 Manager 使用，接收 1 到 16 项任务。系统校验所有 Worker，草案正文超过 3000 字符时整批拒绝。Agent 无法通过工具确认草案、执行任务、验收或向群内发送通知。
- 原有 JSON 适配器可以忽略可选的 tools 和 workers，继续返回纯文字。要支持自然语言查进度和提议分工，需要实现相应工具请求。

## 数据与运行边界

- 已绑定话题中的协作对话和指令只接受已配置群和操作者的人类消息。不要将 ingest 暴露为公共网络入口。透传给原聊天入口的消息仍使用上游授权规则。
- 路由由 profile、群 ID、话题 ID 确定。绑定会校验项目、Agent 命令、工作目录和沙箱设置。更换适配器、命令或工作目录时为新环境使用独立配置和状态库，避免串用旧会话。会话隔离不等于文件隔离，多个 Worker 可以操作相同工作区。
- 同一 profile 同一群的相同消息 ID 命中持久化回执。进程异常退出后，超过 Agent 超时加 30 秒的运行锁会在下一条指令或领取时清理。中断的 Worker 任务标记失败，不自动重放。Agent 对外部系统已经产生的副作用无法由 SQLite 撤销。
- 数据库以明文保存角色、任务、结果、回执和会话 ID。只放在可信本地目录中，不提交到 Git。配置中不放飞书密钥。应只运行可信 Agent，外部程序会继承宿主环境。
- 当前支持同机调度。尚未提供分布式队列、MCP 服务或原生 Claude / Gemini 适配器。可以通过 JSON 包装程序或兼容 Codex 协议的 CLI 扩展。

## 开发与测试

在仓库根目录运行 `python3 -m unittest -v` 执行测试，或运行 `python3 -m wgbridge demo` 验证源码。开发 [Skill](skills/wgbridge/SKILL.md) 时，用 `python3 scripts/build_skill.py` 生成 `dist/wgbridge-skill.zip`。
