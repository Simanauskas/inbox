import { test } from 'node:test'
import assert from 'node:assert/strict'
import { markdownToHtml, mentionQuery, wordFixes } from './format.js'
import { reactionsFor, allowedReaction } from './emoji.js'
import { pollOf, tallyPoll, mergedTimeline, previewText, canDelete, isDisplayable } from './people.js'

test('formatting like WhatsApp: *bold* _italic_ ~strike~ `code` and quotes', () => {
  assert.equal(markdownToHtml('just text'), null)
  assert.equal(markdownToHtml('a *big* deal'), 'a <b>big</b> deal')
  assert.equal(markdownToHtml('_labai_ ~ne~'), '<i>labai</i> <s>ne</s>')
  assert.equal(markdownToHtml('2*3*4'), null) // not formatting inside words
  assert.equal(markdownToHtml('use `npm i` now'), 'use <code>npm i</code> now')
  assert.equal(markdownToHtml('> quoted\nreply'), '<blockquote>quoted</blockquote>reply')
  assert.equal(markdownToHtml('x <b>y</b> *z*'), 'x &lt;b&gt;y&lt;/b&gt; <b>z</b>')
  assert.equal(markdownToHtml('hi @Jonas K!', [{ name: 'Jonas K', userId: '@whatsapp_1:x' }]), 'hi <a href="https://matrix.to/#/%40whatsapp_1%3Ax">Jonas K</a>!')
  assert.equal(mentionQuery('labas @Jo'), 'Jo')
  assert.equal(mentionQuery('mail a@b'), null)
})

test('Telegram reactions: your bar mapped onto its allowed set', () => {
  const tg = { allowed_reactions: ['❤️', '👍️', '🔥', '🙏', '😢'] }
  assert.deepEqual(reactionsFor(tg, ['👍', '❤️', '😂', '😮', '😢', '🙏']), ['👍️', '❤️', '😢', '🙏', '🔥'])
  assert.equal(allowedReaction(tg, '😂'), null)
  assert.equal(allowedReaction({}, '😂'), '😂')
})

test('polls: question, answers, latest vote per person', () => {
  const start = { event_id: '$p', type: 'org.matrix.msc3381.poll.start', sender: '@whatsapp_1:x', origin_server_ts: 1, content: {
    body: 'Kada?', 'org.matrix.msc3381.poll.start': { max_selections: 1, question: { 'org.matrix.msc1767.text': 'Kada žaidžiam?' },
      answers: [{ id: 'a', 'org.matrix.msc1767.text': 'Šeštadienį' }, { id: 'b', 'org.matrix.msc1767.text': 'Sekmadienį' }] } } }
  const vote = (s, ids, ts) => ({ event_id: `$v${ts}`, type: 'org.matrix.msc3381.poll.response', sender: s, origin_server_ts: ts,
    content: { 'm.relates_to': { rel_type: 'm.reference', event_id: '$p' }, 'org.matrix.msc3381.poll.response': { answers: ids } } })
  const room = { id: 'r', timeline: [start, vote('@me:x', ['a'], 2), vote('@w:x', ['b'], 3), vote('@me:x', ['b'], 4)], reachedStart: true }
  const { entries } = mergedTimeline({ rooms: ['r'] }, { r: room })
  assert.equal(entries.length, 1)
  const poll = pollOf(entries[0].ev)
  assert.equal(poll.question, 'Kada žaidžiam?')
  assert.deepEqual(tallyPoll(poll, entries[0].votes), { a: [], b: ['@me:x', '@w:x'] })
  assert.equal(previewText(start, '@me:x'), '📊 Kada žaidžiam?')
  assert.equal(isDisplayable({ type: 'org.matrix.msc3381.poll.response', content: {} }), false)
})

test('delete for everyone: own messages, within the app limit', () => {
  const t = Date.now()
  const ev = { event_id: '$1', type: 'm.room.message', sender: '@me:x', origin_server_ts: t - 3600_000, content: { msgtype: 'm.text', body: 'x' } }
  assert.equal(canDelete({ features: { delete: 2, delete_max_age: 172800 } }, ev, '@me:x', t), true)
  assert.equal(canDelete({ features: { delete: 2, delete_max_age: 172800 } }, { ...ev, origin_server_ts: t - 3 * 86400_000 }, '@me:x', t), false)
  assert.equal(canDelete({ features: { delete: 2 } }, { ...ev, sender: '@x:x' }, '@me:x', t), false)
  assert.equal(canDelete({ features: null }, ev, '@me:x', t), false)
})

test('unnamed groups are titled with their members', async () => {
  const { groupTitle } = await import('./people.js')
  const room = { members: { '@me:x': { displayname: 'Me', membership: 'join' }, '@whatsapp_1:x': { displayname: 'Jonas Kazlauskas', membership: 'join' }, '@whatsapp_37061234567:x': { displayname: '', membership: 'join' }, '@whatsappbot:x': { displayname: 'bot', membership: 'join' } }, heroes: [], bridge: { bridgebot: '@whatsappbot:x' } }
  assert.equal(groupTitle(room, '@me:x'), 'Jonas, +37061234567')
})

test('contacts: the same full name saved twice still matches (the fuller card)', async () => {
  const { indexContacts, contactMatch } = await import('./contacts.js')
  const idx = indexContacts({ contacts: [{ id: 'a', n: 'Jonas Jonaitis' }, { id: 'b', n: 'Jonaitis Jonas', p: ['+37061234567'] }, { id: 'c', n: 'Ona' }] })
  assert.equal(contactMatch(idx, { names: ['Jonas Jonaitis'] })?.contact.id, 'b')
  assert.equal(contactMatch(idx, { names: ['Ona'] }), null)
})

test('WhatsApp hidden IDs get their number from the published map', async () => {
  const { phoneFromUser, setLidPhones } = await import('./networks.js')
  setLidPhones({ '12345678901234': '37061234567' })
  assert.equal(phoneFromUser('@whatsapp_lid-12345678901234:x'), '37061234567')
  assert.equal(phoneFromUser('@whatsapp_lid-999:x'), null)
  setLidPhones({})
})

test('the Mac-free iMessage bridge counts as iMessage, with the number from its accounts', async () => {
  const { guessFromUser, phoneFromUser } = await import('./networks.js')
  assert.equal(guessFromUser('@imessage2_tel=2b37061234567:x'), 'imessage')
  assert.equal(phoneFromUser('@imessage2_tel=2b37061234567:x'), '37061234567')
})

test('dictation: learns the words he corrected, not rewording', () => {
  assert.deepEqual(wordFixes('Einu pasivaikščioti su krauliu.', 'Einu pasivaikščioti su Krauliu.'), [{ from: 'krauliu', to: 'Krauliu' }])
  assert.deepEqual(wordFixes('Einu su krolio dubeniu', 'Einu su Kraulio dubeniu'), [{ from: 'krolio', to: 'Kraulio' }])
  assert.deepEqual(wordFixes('Popkis parašys rytoj', 'Popkis parašys poryt'), []) // a different word, not a mishearing
  assert.deepEqual(wordFixes('labas kaip sekasi', 'labas, kaip tau sekasi?'), []) // added word
  assert.deepEqual(wordFixes('Gerai. (tekstas padiktuotas)', 'Gerai! (tekstas padiktuotas)'), []) // punctuation only
})

test('Facebook history rooms: shown with their live chat, never sent to, others under History', async () => {
  const { buildModel, chooseChannel } = await import('./people.js')
  const ME = '@me:x', now = Date.now()
  const msg = (id, s, t) => ({ event_id: id, type: 'm.room.message', sender: s, origin_server_ts: t, content: { msgtype: 'm.text', body: 'x' } })
  const room = (id, extra = {}) => ({ id, membership: 'join', name: null, members: { [ME]: { membership: 'join' }, ['@facebook_1:x']: { displayname: 'Jonas', membership: 'join' } }, heroes: [], joinedCount: 2, bridge: { protocol: { id: 'facebookgo' }, 'com.beeper.room_type': 'dm' }, timeline: [msg('$' + id, '@facebook_1:x', now)], byId: {}, receipts: {}, typing: [], ...extra })
  const hist = (id, forRooms, who) => ({ ...room(id), members: { [ME]: { membership: 'join' }, [who]: { displayname: 'Old Friend', membership: 'join' } }, bridge: { protocol: { id: 'facebook' }, 'com.beeper.room_type': 'dm' }, archive: { source: 'facebook', for_rooms: forRooms }, timeline: [msg('$h' + id, who, now - 1e10)] })
  const rooms = { live: room('live'), h1: hist('h1', ['live'], '@fbh_a:x'), h2: hist('h2', [], '@fbh_b:x') }
  const m = buildModel(rooms, {}, ME, {})
  const jonas = m.items.find((i) => i.rooms.includes('live'))
  assert.deepEqual(jonas.rooms.sort(), ['h1', 'live'])
  assert.equal(chooseChannel(jonas, rooms, ME).roomId, 'live')
  const old = m.items.find((i) => i.rooms.includes('h2'))
  assert.equal(old.history, true)
  assert.equal(chooseChannel(old, rooms, ME).roomId, null)
})
