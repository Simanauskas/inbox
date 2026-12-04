import { test } from 'node:test'
import assert from 'node:assert/strict'
import { indexContacts, contactMatch } from './contacts.js'

const ieva = { n: 'Ieva Želvytė', p: [], e: [], u: ['@facebook_100000655182154:matrix.simas.fit', '@instagram_114737003253990:matrix.simas.fit'] }
const ieva2 = { n: 'Ieva Gabrenaitė', p: ['+37060303419'], e: [] }
const mindaugas = { n: 'Mindaugas Rupsys', p: ['+37068236090'], e: [], u: ['@whatsapp_lid-231309825843447:matrix.simas.fit'] }
const idx = indexContacts({ contacts: [ieva, ieva2, mindaugas] })

test('a chat account written on the card (X-INBOX-ID) matches that card', () => {
  const m = contactMatch(idx, { user: '@facebook_100000655182154:matrix.simas.fit', names: ['Ieva'] })
  assert.equal(m.contact, ieva)
  assert.equal(m.by, 'link')
})

test('the link wins over a name, and finds hidden WhatsApp numbers', () => {
  assert.equal(contactMatch(idx, { user: '@whatsapp_lid-231309825843447:matrix.simas.fit', names: ['Ieva Gabrenaitė'] }).contact, mindaugas)
})

test('without a link, matching by phone and name still works', () => {
  assert.equal(contactMatch(idx, { user: '@whatsapp_37060303419:x', phone: '37060303419' }).by, 'phone')
  assert.equal(contactMatch(idx, { user: '@telegram_1:x', names: ['Želvytė Ieva'] }).contact, ieva)
  assert.equal(contactMatch(idx, { user: '@telegram_2:x', names: ['Ieva'] }), null)
})
