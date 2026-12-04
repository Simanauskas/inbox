import { test } from 'node:test'
import assert from 'node:assert/strict'
import { normTarget, historyTarget, iMessageConnection, isIMessageChatWith, startIMessage } from './imessage.js'

const me = '@s:matrix.simas.fit'
const join = (...uids) => Object.fromEntries(uids.map((u) => [u, { membership: 'join' }]))
const ilonaGhost = '@imessage2_tel=3a+37064149556:matrix.simas.fit'
const rokasGhost = '@imessage2_mailto=3arokas=40gmail.com:matrix.simas.fit'

test('normTarget keeps numbers and emails, drops short codes', () => {
  assert.equal(normTarget('+370 641 49556'), '+37064149556')
  assert.equal(normTarget('37064149556'), '+37064149556')
  assert.equal(normTarget('Rokas@Gmail.com'), 'rokas@gmail.com')
  assert.equal(normTarget('SmartPosti'), null)
  assert.equal(normTarget('1234'), null)
  assert.equal(normTarget(''), null)
})

test('historyTarget reads the number from old iMessage history chats only', () => {
  const rooms = {
    a: { archive: { source: 'facebook', participants: ['Ilona'] } },
    b: { archive: { source: 'imessage-bluebubbles', participants: ['SmartPosti'] } },
    c: { archive: { source: 'imessage-bluebubbles', participants: ['+37064149556'] } },
  }
  assert.equal(historyTarget({ rooms: ['a', 'b', 'c'] }, rooms), '+37064149556')
  assert.equal(historyTarget({ rooms: ['a', 'b'] }, rooms), null)
})

test('iMessageConnection is the new bridge bot chat, not a portal or the old bridge', () => {
  const rooms = {
    old: { id: 'old', membership: 'join', members: join(me, '@imessagebot:matrix.simas.fit') },
    portal: { id: 'portal', membership: 'join', members: join(me, '@imessage2bot:matrix.simas.fit', ilonaGhost) },
    self: { id: 'self', membership: 'join', members: join(me, '@imessage2bot:matrix.simas.fit'), bridge: { bridgebot: '@imessage2bot:matrix.simas.fit', channel: { id: 'mailto:simas@simanauskas.fit' } } },
    mgmt: { id: 'mgmt', membership: 'join', members: join(me, '@imessage2bot:matrix.simas.fit') },
  }
  assert.equal(iMessageConnection(rooms).id, 'mgmt')
})

test('isIMessageChatWith matches the live 1:1 chat by number or email', () => {
  const dm = { membership: 'join', members: join(me, '@imessage2bot:matrix.simas.fit', ilonaGhost) }
  assert.equal(isIMessageChatWith(dm, '+37064149556'), true)
  assert.equal(isIMessageChatWith(dm, '+37060000000'), false)
  assert.equal(isIMessageChatWith({ ...dm, archive: { source: 'imessage-bluebubbles' } }, '+37064149556'), false)
  const mail = { membership: 'join', members: join(me, rokasGhost) }
  assert.equal(isIMessageChatWith(mail, 'rokas@gmail.com'), true)
  const group = { membership: 'join', members: join(me, ilonaGhost, rokasGhost) }
  assert.equal(isIMessageChatWith(group, '+37064149556'), false)
  // the old bridge's ghost is not a live chat
  assert.equal(isIMessageChatWith({ membership: 'join', members: join(me, '@imessage_37064149556:matrix.simas.fit') }, '+37064149556'), false)
})

test('isIMessageChatWith finds the chat with yourself by the bridge channel (no contact account in it)', () => {
  const self = {
    membership: 'join', members: join(me, '@imessage2bot:matrix.simas.fit'),
    bridge: { bridgebot: '@imessage2bot:matrix.simas.fit', 'com.beeper.room_type.v2': 'dm', channel: { id: 'mailto:simas@simanauskas.fit' } },
  }
  assert.equal(isIMessageChatWith(self, 'Simas@Simanauskas.fit'), true)
  assert.equal(isIMessageChatWith(self, 'rokas@gmail.com'), false)
  const tel = { ...self, bridge: { ...self.bridge, channel: { id: 'tel:+37064149556' } } }
  assert.equal(isIMessageChatWith(tel, '+370 641 49556'), true)
  // the old bridge's rooms never count
  const old = { ...self, bridge: { bridgebot: '@imessagebot:matrix.simas.fit', 'com.beeper.room_type': 'dm', channel: { id: 'mailto:simas@simanauskas.fit' } } }
  assert.equal(isIMessageChatWith(old, 'simas@simanauskas.fit'), false)
})

test('startIMessage sends start-chat to the bridge and waits for the chat', async () => {
  const sent = []
  const rooms = { mgmt: { id: 'mgmt', membership: 'join', members: join(me, '@imessage2bot:matrix.simas.fit') } }
  const newRoom = { id: 'new', membership: 'join', members: join(me, ilonaGhost) }
  const client = {
    rooms,
    send: async (roomId, content) => { sent.push([roomId, content.body]) },
    waitFor: async (test) => (test(newRoom) ? newRoom : null),
  }
  assert.equal((await startIMessage(client, '+370 641 49556')).id, 'new')
  assert.deepEqual(sent, [['mgmt', 'start-chat +37064149556']])
})

test('startIMessage reuses an existing live chat without sending anything', async () => {
  const existing = { id: 'dm', membership: 'join', members: join(me, ilonaGhost) }
  const client = { rooms: { dm: existing }, send: async () => assert.fail('should not send'), waitFor: async () => null }
  assert.equal((await startIMessage(client, '+37064149556')).id, 'dm')
})

test('startIMessage refuses targets it cannot start', async () => {
  await assert.rejects(startIMessage({ rooms: {} }, 'SmartPosti'), /No phone number or email/)
})
