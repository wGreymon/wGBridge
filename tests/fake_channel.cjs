'use strict'
const assert = require('node:assert/strict')
const net = require('node:net')
const [file, home, fd] = process.argv.slice(2)
const { run, credentials } = require(file)
const socket = new net.Socket({ fd: Number(fd), readable: true, writable: true })
const calls = []
const events = {}
let ownerId = 'ou_creator'
const messages = {
  async create({ params, data }) {
    assert.equal(params.receive_id_type, 'chat_id')
    assert.equal(data.receive_id, 'oc_group')
    assert.equal(JSON.parse(data.content).text, '测试')
    assert.equal(data.uuid.length, 40)
    calls.push('new')
    return { data: { message_id: 'om_created' } }
  },
  async reply({ path, data }) {
    assert.equal(data.reply_in_thread, true)
    calls.push([path.message_id, JSON.parse(data.content).text])
    return { data: { message_id: 'om_reply' } }
  }
}
const channel = {
  rawClient: { im: { v1: { message: messages } } },
  async getAppInfo() { return { ownerId } },
  async getChatMode() { return 'topic' },
  async fetchRawMessage(id) {
    return [{ message_id: id, chat_id: 'oc_group', thread_id: id === 'om_created' ? 'omt_qa' : 'omt_lead' }]
  },
  on(event, handler) { events[event] = handler },
  async connect() {}
}
const sdk = {
  Domain: { Feishu: 0, Lark: 1 },
  async registerApp(opts) {
    assert.equal(opts.createOnly, true)
    return { client_id: 'cli_demo', client_secret: 'fixture-secret', user_info: { open_id: ownerId } }
  },
  createLarkChannel(opts) {
    assert.equal(opts.policy.requireMention, true)
    assert.equal(opts.safety.batch.text.maxMessages, 1)
    return channel
  }
}

async function test() {
  await run(sdk, home, socket)
  assert.equal((await credentials(home + '/app.json', {})).appId, 'cli_demo')
  const msg = {
    chatType: 'group', chatId: 'oc_group', senderType: 'user', senderId: ownerId,
    messageId: 'om_1', content: '创建测试话题，检查安装步骤', mentionedBot: true, rawContentType: 'text'
  }
  await events.message({ ...msg, senderId: 'ou_stranger' })
  await events.message({ ...msg, mentionedBot: false })
  await events.message({ ...msg, senderType: 'bot' })
  assert.equal(calls.length, 0)
  await events.message(msg)
  assert.equal(calls[0], 'new')
  assert.match(calls[1][1], /确认派单 1/)
  const yes = { ...msg, messageId: 'om_2', content: '确认派单 1' }
  await events.message(yes)
  await events.message(yes)
  assert.equal(calls[2][0], 'om_created')
  assert.match(calls[2][1], /检查安装步骤/)
  assert.equal(calls[3][0], 'om_2')
  assert.match(calls[3][1], /review/)
  ownerId = 'ou_changed'
  await events.message({ ...msg, messageId: 'om_3' })
  assert.equal(calls.length, 4)
  console.log('test passed')
}
test().finally(() => socket.destroy())
