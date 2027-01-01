// The SDK owns the WebSocket. Only normalized text events cross the local socket.
'use strict'
const fs = require('node:fs')
const { createRequire } = require('node:module')
const { createHash } = require('node:crypto')
const net = require('node:net')
const path = require('node:path')
const readline = require('node:readline')

function sdkAt(directory) {
  const load = createRequire(path.join(directory, 'package.json'))
  const { createLarkChannel, registerApp } = load('@larksuite/channel')
  const { Domain } = load('@larksuiteoapi/node-sdk')
  return { createLarkChannel, registerApp, Domain, qr: load('qrcode-terminal') }
}

async function credentials(file, sdk) {
  if (fs.existsSync(file)) {
    const stat = fs.lstatSync(file)
    if (!stat.isFile() || (stat.mode & 0o077)) throw Error('private file required')
    return JSON.parse(fs.readFileSync(file, 'utf8'))
  }
  const registered = await sdk.registerApp({
    createOnly: true,
    source: 'wgbridge',
    appPreset: { name: 'wGBridge', desc: '飞书话题协作与本地任务调度' },
    onQRCodeReady({ url }) {
      console.error('请在本人终端扫码创建独立的 wGBridge 机器人，或打开下方链接。请勿转发。')
      sdk.qr.generate(url, { small: true }, code => console.error(code))
      console.error(url)
    }
  })
  if (!registered.client_id || !registered.client_secret) throw Error('registration incomplete')
  const app = {
    appId: registered.client_id, appSecret: registered.client_secret,
    creator: registered.user_info?.open_id, brand: registered.user_info?.tenant_brand
  }
  fs.writeFileSync(file, JSON.stringify(app), { mode: 0o600, flag: 'wx' })
  return app
}

async function threadOf(channel, messageId, chatId) {
  const [item] = await channel.fetchRawMessage(messageId)
  if (item?.message_id === messageId && item.chat_id === chatId) return item.thread_id
}

async function createTopic(channel, msg, name) {
  // Only a root message in a topic group creates a new topic.
  if (await channel.getChatMode(msg.chatId) !== 'topic') return {}
  const uuid = createHash('sha256').update(msg.messageId + '/' + name).digest('hex').slice(0, 40)
  const { data } = await channel.rawClient.im.v1.message.create({
    params: { receive_id_type: 'chat_id' },
    data: { receive_id: msg.chatId, msg_type: 'text', content: JSON.stringify({ text: name }), uuid }
  })
  if (!data?.message_id || (data.chat_id && data.chat_id !== msg.chatId)) return {}
  const thread = data.thread_id || await threadOf(channel, data.message_id, msg.chatId)
  return { thread, anchor: data.message_id }
}

async function reply(channel, anchor, text, inThread = true) {
  // The SDK's high-level sender can fall back to a new root if an anchor is deleted.
  // Use the scoped reply API so the result can only go to its original conversation.
  // A model or task can quote markup. Do not turn that into real mentions.
  const content = JSON.stringify({ text: text.replace(/<(?=\/?at\b)/gi, '＜') })
  const { data } = await channel.rawClient.im.v1.message.reply({
    path: { message_id: anchor },
    data: { msg_type: 'text', content, reply_in_thread: inThread }
  })
  if (!data?.message_id) throw Error('missing reply id')
}

async function handle(channel, owner, msg, exchange) {
  if (msg.chatType !== 'group' || msg.senderType !== 'user' || msg.senderId !== owner ||
      !msg.mentionedBot || msg.mentionAll || msg.rawContentType !== 'text' ||
      msg.resources?.length || typeof msg.content !== 'string' || msg.content.length > 8000) return
  if ((await channel.getAppInfo()).ownerId !== owner) {
    console.error('应用所有者已变更，已拒绝调度。请停止服务并重新核对应用。')
    return
  }
  let threadId = msg.threadId
  if (!threadId) {
    try { threadId = await threadOf(channel, msg.messageId, msg.chatId) } catch { /* ask for an in-thread reply */ }
  }
  const { chatType, chatId, messageId, senderType, senderId, mentionedBot, rawContentType, content } = msg
  let response = await exchange({ chatType, chatId, messageId, threadId, senderType, senderId,
                                  mentionedBot, rawContentType, content })
  if (response.create) {
    let topic = {}
    try {
      topic = await createTopic(channel, msg, response.create)
    } catch {
      console.error('创建话题失败，请核对话题群类型、群信息和发消息权限。')
    }
    response = await exchange(topic)
  }
  let failed = false
  for (const update of response.updates || []) {
    try {
      await reply(channel, update.anchor, update.text)
    } catch {
      failed = true
    }
  }
  if (response.reply) {
    const text = response.reply + (failed ? '\n部分执行话题回传失败，可在管理话题查看任务进度。' : '')
    await reply(channel, messageId, text, Boolean(threadId))
  }
}

async function run(sdk, home, socket) {
  const app = await credentials(path.join(home, 'app.json'), sdk)
  if (!app.appId || !app.appSecret) throw Error('invalid app')
  const channel = sdk.createLarkChannel({
    appId: app.appId, appSecret: app.appSecret,
    domain: app.brand === 'lark' ? sdk.Domain.Lark : sdk.Domain.Feishu,
    source: 'wgbridge',
    // Some SDK exceptions include request headers. Keep only our own diagnostics.
    logger: { error() {}, warn() {}, info() {}, debug() {}, trace() {} },
    policy: { requireMention: true, respondToMentionAll: false, dmMode: 'disabled' },
    safety: { batch: { text: { maxMessages: 1, delayMs: 0 } } },
    httpTimeoutMs: 15000
  })
  const { ownerId } = await channel.getAppInfo()
  if (!ownerId || (app.creator && app.creator !== ownerId)) throw Error('owner mismatch')
  if (!app.creator) {
    // Older registrations can omit user_info. Pin the first verified API owner.
    const file = path.join(home, 'owner')
    if (!fs.existsSync(file)) fs.writeFileSync(file, ownerId, { mode: 0o600, flag: 'wx' })
    if (fs.readFileSync(file, 'utf8') !== ownerId) throw Error('owner changed')
  }
  const lines = readline.createInterface({ input: socket })[Symbol.asyncIterator]()
  const send = value => socket.write(JSON.stringify(value) + '\n')
  async function exchange(value) {
    send(value)
    const { value: line, done } = await lines.next()
    if (done) throw Error('closed')
    return JSON.parse(line)
  }
  // A create request and its response must never interleave with another chat.
  let connected
  let tail = new Promise(resolve => { connected = resolve })
  channel.on('message', msg => {
    tail = tail.then(() => handle(channel, ownerId, msg, exchange))
      .catch(() => console.error('处理消息失败，请检查应用权限、连接和原话题。'))
    return tail
  })
  channel.on('error', () => console.error('飞书连接或消息处理异常，请检查应用事件订阅和网络。'))
  await channel.connect()
  send({ app: app.appId, owner: ownerId })
  connected()
}

module.exports = { credentials, createTopic, handle, run, sdkAt }
if (require.main === module) {
  const [directory, home, fd] = process.argv.slice(2)
  const sdk = sdkAt(directory)
  if (home !== '--check') {
    const socket = new net.Socket({ fd: Number(fd), readable: true, writable: true })
    socket.on('close', () => process.exit(0))
    socket.on('error', () => process.exit(1))
    run(sdk, home, socket).catch(() => {
      console.error('启动失败，请检查网络、扫码结果、应用所有者及获取应用信息的权限。')
      process.exit(1)
    })
  }
}
