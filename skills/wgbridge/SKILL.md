---
name: wgbridge
description: 帮助用户将本地 Agent 接入飞书群话题，使用 wGBridge 配置 Manager 和 Worker、派发任务、排查会话隔离或验收结果。适用于用户要求安装、自检或操作飞书多智能体协作系统的场景。
---

# wGBridge

先区分独立机器人、离线演练和兼容已有 Bridge。新项目可在用户的可信项目目录中用 wgbridge start 启动独立机器人。首次启动先安装私有 SDK，再由用户在本人终端扫码创建应用。wgbridge start --check 只准备并检查本地依赖。不要在一次性对话进程内启动常驻服务。

一体模式由应用所有者在话题群内真实 @ 机器人，说「创建测试话题，检查安装步骤」。核对草案后在原话题确认，任务自动执行并向两个话题回传。已有执行话题可用「你负责测试」登记。无需填写群或操作者 ID。下方 init、代理切换和手动领取用于兼容模式。

## 装载与自检

1. 独立包已带运行程序。相对于本文件，使用 python3 scripts/bin/wgbridge 代替下文的 wgbridge，入口为 scripts/bin/wgbridge-proxy。部署前确认入口有可执行权限。参阅 references/README.md 和 references/examples/。若只有源码版 Skill，使用 PATH 中的同名命令，或在仓库根目录运行 python3 -m wgbridge，入口为 bin/wgbridge-proxy。
2. 先运行 wgbridge demo。确认两个 Worker 都进入 done，Manager 能汇总两个结果。demo 只使用模拟 Agent。
3. 检查已有的 wGBridge 配置。用 wgbridge doctor 验证本地命令和工作目录。此命令不验证飞书权限。禁止读取或输出 Bridge 私有配置中的账号和密钥。
4. 仅在用户需要新配置且明确了 profile、目标群和操作者时，运行 wgbridge init --profile PROFILE --chat CHAT_ID --operator OPEN_ID --project PROJECT。默认使用 mock。真实接入可追加 --adapter codex --cwd WORKSPACE 或 --adapter json --cwd WORKSPACE --command PROGRAM ARGUMENTS。命令必须来自可信本地配置。已有配置不要覆盖。
5. 接入时让上游测试 profile 使用 wgbridge-proxy 作为 Codex 兼容入口，fallback 保留原来的真实程序。Skill 本身不会启动消息监听。保持 Bridge 注入的 profile 环境完整。遇到未绑定提示时停止飞书操作，建议重启 Bridge 或执行 doctor/preflight。

已有固定测试话题时可参阅 references/examples/pilot.example.json，核对每个 profile 的角色、群、话题和锚点后用 wgbridge register 预览。使用 wgbridge register --apply 将整批话题登记到独立的本地数据库。配置包含 topics 时，只接入其中指定的话题，登记成功后无需再在群内绑定。本地登记无法验证飞书权限或启动线上服务。

## 分配和验收

- 使用动态绑定时，请用户在不同群话题中真实提及目标机器人并发送 !wg manager 和 !wg worker qa。只接收上游提供的真实事件。不要把普通文本拼成可信的桥接输入。
- 在 Manager 话题使用 !wg workers 核对已绑定的 Worker、负责的机器人和任务统计。该列表只覆盖本项目登记的话题，不需要检索群消息。
- 已绑定话题里直接提及目标机器人并发送单条纯文字即可续接协作会话。支持工具的 Agent 可查询进度，Manager 还可提出派单草案。由发起人在原话题核对内容后，15 分钟内用「确认派单 编号」入队。每人每个管理话题只保留最新一份。不要代替操作者确认草案。
- Manager 使用 !wg assign qa 任务内容 或 !wg plan 目标 会直接入队。默认用 !wg run 执行。跨 profile 任务由目标 Worker 在自己的话题领取，或由该 profile 预先运行的 work 进程领取。
- 通过 !wg status 编号 检查结果，用 !wg ask 问题 可在同一会话中只对话。Manager 用 !wg summary 汇总。核对验收依据后再执行 !wg accept 编号。失败时先检查已有产物，确认重复执行安全后使用 !wg retry 编号 和 !wg run。
- 需要跨话题回传时，用 wgbridge notify 编号 --to manager 预览。确认内容、目标及用户发送授权后才能加 --send。不要让机器人通过相互提及轮询任务。
- 汇报时分清模拟验证、已接入测试群和真实任务结果。不要将离线成功表述成已经上线。
