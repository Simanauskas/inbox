// Turns bridged rooms into people: one entry per person, however many apps
// they message you on. Pure functions so they can be unit tested.
import { networkOf, isBotUser, phoneFromUser, emailFromUser, setLidPhones } from './networks.js'
import { contactMatch } from './contacts.js'

export const DEFAULT_CONFIG = { version: 1, people: {}, dismissed: [], replyWindowHours: 12, archived: {} }

export function normConfig(c) {
  return { ...DEFAULT_CONFIG, ...(c || {}), pinned: { ...((c && c.pinned) || {}) }, people: { ...((c && c.people) || {}) }, dismissed: [...((c && c.dismissed) || [])], unlinked: [...((c && c.unlinked) || [])], archived: { ...((c && c.archived) || {}) } }
}

export const POLL_START = 'org.matrix.msc3381.poll.start'
export const POLL_RESPONSE = 'org.matrix.msc3381.poll.response'
const pollText = (m) => m?.['org.matrix.msc1767.text'] || (m?.['org.matrix.msc1767.message'] || []).find((x) => !x.mimetype || x.mimetype === 'text/plain')?.body || ''

// A poll (WhatsApp, Messenger groups): question, answers, how many you can pick.
export function pollOf(ev) {
  const p = ev?.content?.[POLL_START]
  if (!p) return null
  return {
    question: pollText(p.question),
    answers: (p.answers || []).map((a) => ({ id: a.id, text: pollText(a) })),
    max: p.max_selections || 1,
  }
}

// votes: { sender: [answer ids] } (each person's latest vote) → { answerId: [senders] }
export function tallyPoll(poll, votes = {}) {
  const t = Object.fromEntries(poll.answers.map((a) => [a.id, []]))
  for (const [who, ids] of Object.entries(votes)) for (const id of ids.slice(0, poll.max)) if (t[id]) t[id].push(who)
  return t
}

export function isDisplayable(ev) {
  if (ev.redacted || ev.unsigned?.redacted_because) return ev.type === 'm.room.message' || ev.type === 'm.sticker'
  if (ev.type === 'm.sticker') return true
  if (ev.type === POLL_START) return !!ev.content?.[POLL_START]
  if (ev.type !== 'm.room.message') return false
  if (isGroupCommand(ev)) return false
  // a tapped choice on Donna's message: the highlighted button already shows it, no bubble for it
  if (ev.content?.['fit.simas.donna.choice']) return false
  const rel = ev.content?.['m.relates_to']
  if (rel?.rel_type === 'm.replace') return false
  return !!ev.content?.msgtype
}

// The bridge answers "invite-link" with a notice in the group; neither should show as a message.
export function isGroupCommand(ev) {
  const c = ev.content || {}
  if (c.msgtype === 'm.text' && /^!wa invite-link\b/.test(c.body || '')) return true
  if (c.msgtype === 'm.notice' && isBotUser(ev.sender) && /^(https:\/\/chat\.whatsapp\.com\/\S+|Failed to get invite link.*)$/.test((c.body || '').trim())) return true
  return false
}

export function otherMembers(room, me) {
  const ids = new Set([...(room.heroes || [])])
  for (const [uid, m] of Object.entries(room.members || {})) if (m.membership === 'join' || m.membership === 'invite') ids.add(uid)
  ids.delete(me)
  return [...ids]
}

export function remoteUser(room, me) {
  const others = otherMembers(room, me).filter((u) => !isBotUser(u) && u !== room.bridge?.bridgebot)
  return others[0] || null
}

export function directRoomIds(accountData) {
  const set = new Set()
  for (const list of Object.values(accountData?.['m.direct'] || {})) for (const id of list) set.add(id)
  return set
}

// dm | group | connection | other
export function classifyRoom(room, me, direct) {
  const others = otherMembers(room, me)
  const humans = others.filter((u) => !isBotUser(u) && u !== room.bridge?.bridgebot)
  if (room.roomType === 'm.space') return 'space'
  // bridgev2 sets room_type.v2 to dm / group_dm / space (omitted for groups), and room_type "dm" for both kinds of DM
  const v2 = room.bridge?.['com.beeper.room_type.v2']
  const type = v2 === 'group_dm' ? 'group' : v2 || room.bridge?.['com.beeper.room_type']
  if (!room.bridge) {
    if (others.length && humans.length === 0) return 'connection'
    if (humans.length === 0 && room.joinedCount <= 1) return 'connection'
    return direct.has(room.id) && humans.length === 1 ? 'dm' : humans.length === 1 && room.joinedCount <= 2 ? 'dm' : 'other'
  }
  // the iMessage bridge says directly whether a chat is a group
  const imGroup = room.bridge?.channel?.['fi.mau.imessage.is_group']
  if (imGroup !== undefined && !type) return imGroup ? 'group' : 'dm'
  if (type === 'dm') return 'dm'
  if (type === 'group' || type === 'space') return type === 'space' ? 'space' : 'group'
  // bridgev2 (WhatsApp, Messenger, Instagram, Telegram) marks every DM. An unmarked room with a
  // name is a real group even with one other person left (a 2-person WhatsApp group "Revingis");
  // an unnamed one with one other person is how Messenger keeps some plain 1:1 chats, so it's a DM.
  if (!type && imGroup === undefined && (room.name || humans.length !== 1)) return 'group'
  if (direct.has(room.id) && humans.length <= 1) return 'dm'
  return humans.length === 1 && (room.joinedCount || 0) <= 3 ? 'dm' : 'group'
}

// Bridges like to tag names with their app, e.g. "Mel (WA)" (mautrix-whatsapp's
// default). The app already shows which app a chat is on, and the tag stops
// the same person from being recognised across apps, so drop it.
export function cleanName(s) {
  return (s || '').replace(/\s*\((?:WA|WhatsApp|TG|Telegram|FB|Facebook|Messenger|IG|Instagram|iMessage|SMS)\)\s*$/i, '').trim() || s
}

export function roomTitle(room, me) {
  if (room.name) return cleanName(room.name)
  const u = remoteUser(room, me) || otherMembers(room, me)[0]
  return cleanName((u && room.members[u]?.displayname) || u || 'Chat')
}

// A group without its own name: its members' first names, as in WhatsApp
// ("Jonas, Ugnė, Tomas +2"), from your contacts where they're saved.
export function groupTitle(room, me, contactIdx = null) {
  const humans = otherMembers(room, me).filter((u) => !isBotUser(u) && u !== room.bridge?.bridgebot)
  const names = humans.map((u) => {
    const dn = cleanName(room.members?.[u]?.displayname || '')
    const phone = phoneFromUser(u)
    const c = contactMatch(contactIdx, { user: u, phone, email: emailFromUser(u), names: [dn] })?.contact
    const full = c?.n || dn || (phone ? '+' + phone : null)
    if (!full) return null // not known yet: counted in "+N"
    return /^\+?\d[\d\s]+$/.test(full) ? full : full.split(' ')[0]
  })
  const known = names.filter(Boolean).sort((a, b) => /^\+/.test(a) - /^\+/.test(b)) // people you know first
  if (!known.length) return roomTitle(room, me)
  const shown = known.slice(0, known.length > 4 ? 3 : 4)
  const rest = humans.length - shown.length
  return rest > 0 ? `${shown.join(', ')} +${rest}` : shown.join(', ')
}

// A reaction someone added (not removed / redacted), for the chat list: WhatsApp-style
// "Reacted 👍 to "…"" previews, and the chat moves up when someone reacts.
export function isListReaction(ev) {
  return ev.type === 'm.reaction' && !ev.redacted && !ev.unsigned?.redacted_because && !!ev.content?.['m.relates_to']?.key
}

// the newest message or reaction in a room
export function lastActivityEvent(room) {
  for (let i = room.timeline.length - 1; i >= 0; i--) {
    const e = room.timeline[i]
    if (isDisplayable(e) || isListReaction(e)) return e
  }
  return null
}

export function lastMessage(room) {
  for (let i = room.timeline.length - 1; i >= 0; i--) if (isDisplayable(room.timeline[i])) return room.timeline[i]
  return null
}

export function lastActivity(room) {
  const m = lastMessage(room)
  return m ? m.origin_server_ts : room.createTs || 0
}

// The server's count: it knows your read receipts on every device and skips what the
// push rules mute, and it's the number notifications show. (Counting the loaded
// timeline ourselves over-counted, e.g. after bridges imported old history.)
export function unreadCount(room) {
  return room.notificationCount || 0
}

// Chats you muted (on WhatsApp etc., or here): a room push rule that doesn't notify,
// or an override rule for just that room.
export function mutedRoomIds(accountData) {
  const g = accountData?.['m.push_rules']?.global || {}
  const quiet = (r) => r.enabled !== false && !(r.actions || []).includes('notify')
  const ids = new Set((g.room || []).filter(quiet).map((r) => r.rule_id))
  for (const r of g.override || []) {
    const c = r.conditions || []
    // inbox-open-… / fit.simas.inbox.active.…: Inbox's own temporary "you're in this chat" rules, not a real mute
    if (quiet(r) && !r.rule_id?.startsWith('inbox-open-') && !r.rule_id?.startsWith('fit.simas.inbox.active.') && c.length === 1 && c[0].kind === 'event_match' && c[0].key === 'room_id') ids.add(c[0].pattern)
  }
  return ids
}

// Unread messages in a muted chat (they don't notify, so the server's notification count
// stays 0): the server's unread count, or the messages loaded since your read receipt.
export function mutedUnreadCount(room, me) {
  let local = 0
  const receipt = room.receipts?.[me]
  const idx = receipt ? room.timeline.findIndex((e) => e.event_id === receipt) : -1
  if (idx >= 0) for (let i = idx + 1; i < room.timeline.length; i++) {
    const e = room.timeline[i]
    if (e.sender !== me && isDisplayable(e)) local++
  }
  return Math.max(room.unreadCount || 0, local)
}

export function normName(s) {
  return cleanName(s || '')
    .normalize('NFD').replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim()
    .replace(/\s+/g, ' ')
}

// Everything the inbox list needs, built from the client's rooms + saved people.
// contactIdx: your phone book (indexContacts), used for names and matching.
// Name priority: a name you typed in Inbox > your phone book > what the app says.
export function buildModel(rooms, accountData, me, rawConfig, contactIdx = null) {
  const config = normConfig(rawConfig)
  setLidPhones(accountData?.['fit.simas.inbox.lidmap']?.map) // numbers behind WhatsApp's hidden IDs
  const direct = directRoomIds(accountData)
  const muted = mutedRoomIds(accountData)
  const info = {} // roomId -> { kind, network, title, remote, phone, lastTs }
  for (const room of Object.values(rooms)) {
    if (room.membership !== 'join') continue
    const kind = classifyRoom(room, me, direct)
    const remote = kind === 'dm' ? remoteUser(room, me) : null
    const title = kind === 'group' && !room.name ? groupTitle(room, me, contactIdx) : roomTitle(room, me)
    const phone = remote ? phoneFromUser(remote) : null
    const email = remote ? emailFromUser(remote) : null
    const cm = kind === 'dm' ? contactMatch(contactIdx, { user: remote, phone, email, names: [title, remote && cleanName(room.members[remote]?.displayname)] }) : null
    info[room.id] = {
      kind, network: networkOf(room), title, remote, phone, email, lastTs: lastActivity(room),
      contact: cm?.contact || null, contactBy: cm?.by || null,
      muted: muted.has(room.id),
      // old history imported from the Facebook download (read-only), and the live chats it belongs to
      archive: !!room.archive, forRooms: room.archive?.for_rooms || [],
    }
  }

  const owner = {} // roomId -> personId
  const people = []
  for (const [pid, p] of Object.entries(config.people)) {
    // group chats never belong to a person, even if an older app version saved one there
    const prs = (p.rooms || []).filter((id) => info[id] && !owner[id] && info[id].kind !== 'group' && info[id].kind !== 'space')
    for (const id of prs) owner[id] = pid
    if (prs.length) people.push({ pid, p, rooms: prs })
  }

  // history rooms go with the live chat they belong to (that person's thread)
  const attach = {} // live room -> [history rooms]
  const unlinked = new Set(config.unlinked)
  for (const [id, i] of Object.entries(info)) {
    // a history chat you unlinked stays on its own (otherwise Unlink did nothing for it)
    if (!i.archive || owner[id] || unlinked.has(id)) continue
    const live = i.forRooms.find((r) => info[r] && !info[r].archive)
    if (!live) continue
    ;(attach[live] ||= []).push(id)
  }
  for (const entry of people) {
    const extra = entry.rooms.flatMap((r) => attach[r] || []).filter((a) => !owner[a])
    for (const a of extra) owner[a] = entry.pid
    entry.rooms = [...entry.rooms, ...extra]
  }

  const items = []
  for (const { pid, p, rooms: prs } of people) {
    const contact = prs.map((id) => info[id].contact).find(Boolean) || null
    const [name, nameSource] = p.nameSource === 'user' && p.name ? [p.name, 'user']
      : contact ? [contact.n, 'contacts'] : [p.name || info[prs[0]].title, 'app']
    items.push(makeItem(`p:${pid}`, 'person', name, prs, rooms, info, me, { personId: pid, defaultRoom: prs.includes(p.defaultRoom) ? p.defaultRoom : null, contact, nameSource }))
  }
  const connections = []
  for (const [id, i] of Object.entries(info)) {
    if (owner[id]) continue
    if (i.kind === 'connection') { connections.push(makeItem(`r:${id}`, 'connection', i.title, [id], rooms, info, me)); continue }
    if (i.kind === 'space') continue
    if (i.archive && i.forRooms.some((r) => attach[r]?.includes(id))) continue // shown with its live chat
    const extra = (attach[id] || []).filter((a) => !owner[a])
    for (const a of extra) owner[a] = `r:${id}`
    items.push(makeItem(`r:${id}`, i.kind === 'dm' ? 'person' : 'group', i.contact?.n || i.title, [id, ...extra], rooms, info, me,
      { contact: i.contact, nameSource: i.contact ? 'contacts' : 'app', history: i.archive }))
  }
  items.sort((a, b) => b.lastTs - a.lastTs)
  // pinned chats stay on top, in the order you pinned them (like WhatsApp)
  const pinned = config.pinned || {}
  for (const i of items) i.pinned = !!pinned[i.key]
  items.sort((a, b) => (b.pinned - a.pinned) || (a.pinned ? pinned[a.key] - pinned[b.key] : 0))
  // archived until something new happens in the chat (then it's back in the inbox)
  for (const i of items) i.archived = !!config.archived[i.key] && config.archived[i.key] >= (i.lastTs || 0)
  // bots (Donna, Pirkiniai, tennis-court-watcher…) go in their own list; he can move any chat in or out
  const bots = config.bots || {}
  for (const i of items) i.bot = typeof bots[i.key] === 'boolean' ? bots[i.key] : i.rooms.some((id) => looksLikeBot(rooms[id], me, info[id].kind))
  return { items, connections, info, config, owner }
}

// Our own services on sky that write to him (accounts on his server, not people)
const SERVICE_BOTS = new Set(['donna', 'tony', 'asistentas', 'pirkiniai'])
// "tennis-court-watcher", "WeatherBot", "price_bot", "Bus alerts"
const BOT_NAME = /(?:^|[\s_.-])(?:bot|watcher|notifier|alerts?)$|[a-z]Bot$/i

export function looksLikeBot(room, me, kind) {
  if (!room) return false
  for (const uid of otherMembers(room, me)) {
    if (isBotUser(uid) || uid === room.bridge?.bridgebot) continue
    if (SERVICE_BOTS.has(uid.slice(1).split(':')[0].toLowerCase())) return true
    // by name only for one-to-one chats: a group with a bot in it is still a group of people
    if (kind === 'dm' && BOT_NAME.test(cleanName(room.members?.[uid]?.displayname || '').trim())) return true
  }
  return false
}

export function setBot(rawConfig, item, on) {
  const c = normConfig(rawConfig)
  c.bots = { ...(c.bots || {}), [item.key]: !!on }
  return c
}

export function setPinned(rawConfig, item, on) {
  const c = normConfig(rawConfig)
  c.pinned = { ...(c.pinned || {}) }
  if (on) c.pinned[item.key] = Date.now()
  else delete c.pinned[item.key]
  return c
}

export function setArchived(rawConfig, item, on) {
  const c = normConfig(rawConfig)
  if (on) c.archived[item.key] = Math.max(Date.now(), item.lastTs || 0)
  else delete c.archived[item.key]
  return c
}

function makeItem(key, kind, name, roomIds, rooms, info, me, extra = {}) {
  let last = null
  let lastRoom = null
  let unread = 0
  let avatarUrl = null
  let typing = false
  let markedUnread = false
  let mutedUnread = 0
  let allMuted = roomIds.length > 0
  for (const id of roomIds) {
    const r = rooms[id]
    if (r.markedUnread) markedUnread = true
    if (!info[id].muted) allMuted = false
    const m = lastActivityEvent(r)
    if (m && (!last || m.origin_server_ts > last.origin_server_ts)) { last = m; lastRoom = id }
    if (info[id].muted) mutedUnread += mutedUnreadCount(r, me)
    else unread += unreadCount(r, me)
    if (!avatarUrl && r.avatarUrl) avatarUrl = r.avatarUrl
    if ((r.typing || []).some((u) => u !== me)) typing = true
  }
  const sorted = [...roomIds].sort((a, b) => info[b].lastTs - info[a].lastTs)
  return {
    key, kind, name, rooms: sorted, lastEvent: last, lastRoom, unread, mutedUnread, muted: allMuted, markedUnread, avatarUrl, typing,
    lastTs: last ? last.origin_server_ts : Math.max(0, ...roomIds.map((id) => info[id].lastTs)),
    networks: [...new Set(sorted.map((id) => info[id].network))],
    personId: null, defaultRoom: null, ...extra,
  }
}

// People who look like the same person on different apps.
export function suggestions(model) {
  const { items, info, config } = model
  const people = items.filter((i) => i.kind === 'person' && !i.history)
  const parent = new Map(people.map((p) => [p.key, p.key]))
  const find = (k) => (parent.get(k) === k ? k : (parent.set(k, find(parent.get(k))), parent.get(k)))
  const union = (a, b) => parent.set(find(a), find(b))
  const byName = new Map()
  const byPhone = new Map()
  const byContact = new Map()
  for (const p of people) {
    // the same contact card (e.g. WhatsApp number + iMessage email) is the same person
    for (const id of p.rooms) {
      const c = info[id].contact
      if (!c) continue
      if (byContact.has(c)) union(p.key, byContact.get(c)); else byContact.set(c, p.key)
    }
    const keys = new Set([normName(p.name), ...p.rooms.map((id) => normName(info[id].title))].filter((k) => k.length >= 2))
    for (const k of keys) { if (byName.has(k)) union(p.key, byName.get(k)); else byName.set(k, p.key) }
    for (const id of p.rooms) {
      const ph = info[id].phone
      if (!ph) continue
      const tail = ph.slice(-9)
      if (byPhone.has(tail)) union(p.key, byPhone.get(tail)); else byPhone.set(tail, p.key)
    }
  }
  const groups = new Map()
  for (const p of people) {
    const root = find(p.key)
    if (!groups.has(root)) groups.set(root, [])
    groups.get(root).push(p)
  }
  const dismissed = new Set(config.dismissed)
  const out = []
  for (const members of groups.values()) {
    if (members.length < 2) continue
    const rooms = members.flatMap((m) => m.rooms).sort()
    const key = rooms.join('|')
    if (dismissed.has(key)) continue
    // prefer an existing person's name, then the longest name
    const named = members.find((m) => m.personId)
    // ...then the longest name, preferring the spelling with diacritics (Eglė over Egle)
    const score = (n) => n.length * 10 + (n.match(/[^\x00-\x7f]/g) || []).length
    const fromContacts = members.find((m) => m.contact)?.contact?.n
    const name = members.find((m) => m.nameSource === 'user')?.name || fromContacts || named?.name || [...members].sort((a, b) => score(b.name) - score(a.name))[0].name
    out.push({ key, name, members, rooms })
  }
  return out
}

// Chats that are certainly the same person: the same phone number, or the same contact
// card, once one of the chats is tied to that card by number or email (e.g. iMessage on
// his number + WhatsApp and Messenger under the card's full name). Combined without
// asking; chats you unlinked by hand are left alone, and so is anything you said isn't
// the same person. Matches by name alone (no number or email anywhere) stay suggestions.
export function autoMerges(model) {
  const { items, info, config } = model
  const skip = new Set(config.unlinked || [])
  const people = items.filter((i) => i.kind === 'person' && !i.rooms.some((id) => skip.has(id)))
  const parent = new Map(people.map((p) => [p.key, p.key]))
  const find = (k) => (parent.get(k) === k ? k : (parent.set(k, find(parent.get(k))), parent.get(k)))
  const union = (a, b) => parent.set(find(a), find(b))
  // A card counts once a chat is tied to it by number or email; chats that match that
  // same card by its (unique) full name then join it: WhatsApp hides most numbers from
  // linked devices, and Messenger/Instagram never had them.
  const cardKey = (c) => 'c:' + (c.id || c.n)
  const anchored = new Set()
  for (const p of people) for (const id of p.rooms) {
    const i = info[id]
    if (i.contact && (i.contactBy === 'phone' || i.contactBy === 'email' || i.contactBy === 'link')) anchored.add(cardKey(i.contact))
  }
  const seen = new Map()
  const link = (k, key) => { if (seen.has(k)) union(key, seen.get(k)); else seen.set(k, key) }
  for (const p of people) {
    for (const id of p.rooms) {
      const i = info[id]
      if (i.contact && anchored.has(cardKey(i.contact))) link(cardKey(i.contact), p.key)
      if (i.phone) link('p:' + i.phone.slice(-9), p.key)
    }
  }
  const groups = new Map()
  for (const p of people) { const r = find(p.key); if (!groups.has(r)) groups.set(r, []); groups.get(r).push(p) }
  const dismissed = new Set(config.dismissed)
  const out = []
  for (const members of groups.values()) {
    if (members.length < 2) continue
    const rooms = members.flatMap((m) => m.rooms).sort()
    if (dismissed.has(rooms.join('|'))) continue
    const user = members.find((m) => m.nameSource === 'user')?.name
    const name = user || members.find((m) => m.contact)?.contact?.n || members.find((m) => m.personId)?.name || members[0].name
    // default: an existing person's choice, else the chat with the newest message
    const def = members.find((m) => m.personId && m.defaultRoom)?.defaultRoom
      || members.flatMap((m) => m.rooms).sort((a, b) => (info[b].lastTs || 0) - (info[a].lastTs || 0))[0]
    out.push({ members, name, defaultRoom: def })
  }
  return out
}

export function applyAutoMerges(rawConfig, merges) {
  let c = normConfig(rawConfig)
  for (const m of merges) c = mergePeople(c, m.members, m.name, m.defaultRoom).config
  return c
}

// --- config edits (return new config objects) ---
const newId = () => Math.random().toString(36).slice(2, 10)

export function mergePeople(rawConfig, members, name, defaultRoom) {
  const c = normConfig(rawConfig)
  const pids = members.map((m) => m.personId).filter(Boolean)
  const pid = pids[0] || newId()
  const rooms = [...new Set(members.flatMap((m) => m.rooms))]
  for (const other of pids.slice(1)) delete c.people[other]
  c.people[pid] = { ...(c.people[pid] || {}), name, rooms, defaultRoom: defaultRoom || c.people[pid]?.defaultRoom || null }
  return { config: c, personId: pid }
}

export function linkRoom(rawConfig, item, roomId) {
  const c = normConfig(rawConfig)
  c.unlinked = c.unlinked.filter((r) => r !== roomId)
  for (const p of Object.values(c.people)) p.rooms = (p.rooms || []).filter((r) => r !== roomId)
  const { config, personId } = mergePeople(c, [item, { rooms: [roomId] }], item.name, item.defaultRoom)
  return { config: prune(config), personId }
}

export function unlinkRoom(rawConfig, personId, roomId) {
  const c = normConfig(rawConfig)
  const p = c.people[personId]
  if (!p) return c
  p.rooms = p.rooms.filter((r) => r !== roomId)
  if (p.defaultRoom === roomId) p.defaultRoom = null
  if (!c.unlinked.includes(roomId)) c.unlinked.push(roomId) // don't combine it again automatically
  return prune(c)
}

// make sure an item has a saved person (needed before renaming / choosing a default)
export function ensurePerson(rawConfig, item) {
  if (item.personId) return { config: normConfig(rawConfig), personId: item.personId }
  return mergePeople(rawConfig, [item], item.name, null)
}

export function setDefault(rawConfig, item, roomId) {
  const { config, personId } = ensurePerson(rawConfig, item)
  config.people[personId].defaultRoom = roomId
  return config
}

// A note about this person for the reply suggestions ("partner", "tennis buddy, formal")
export function setAbout(rawConfig, item, about) {
  const { config, personId } = ensurePerson(rawConfig, item)
  const t = about.trim().slice(0, 300)
  if (t) config.people[personId].about = t
  else delete config.people[personId].about
  return config
}

export function renamePerson(rawConfig, item, name) {
  const { config, personId } = ensurePerson(rawConfig, item)
  config.people[personId].name = name
  config.people[personId].nameSource = 'user'
  return config
}

// Go back to the phone-book name (or the app's, if they aren't in your contacts).
export function clearCustomName(rawConfig, item) {
  const c = normConfig(rawConfig)
  if (item.personId && c.people[item.personId]) delete c.people[item.personId].nameSource
  return c
}

export function dismissSuggestion(rawConfig, key) {
  const c = normConfig(rawConfig)
  if (!c.dismissed.includes(key)) c.dismissed.push(key)
  return c
}

function prune(c) {
  for (const [pid, p] of Object.entries(c.people)) if (!p.rooms?.length) delete c.people[pid]
  return c
}

// --- which app a new message goes out on ---
// 1. a channel you picked by hand in this conversation (until they write from another one)
// 2. where they last wrote to you, if that was within the reply window
// 3. the person's default channel
// 4. where they last wrote to you / where you last talked
export function chooseChannel(item, rooms, me, { override, windowHours = 12, now = Date.now() } = {}) {
  // imported history is read-only: never send there
  const ids = item.rooms.filter((id) => !rooms[id]?.archive)
  if (!ids.length) return { roomId: null, reason: 'history' }
  if (ids.length === 1) return { roomId: ids[0], reason: 'only' }
  let inbound = null
  for (const id of ids) {
    const tl = rooms[id]?.timeline || []
    for (let i = tl.length - 1; i >= 0; i--) {
      const e = tl[i]
      if (e.sender !== me && isDisplayable(e)) {
        if (!inbound || e.origin_server_ts > inbound.ts) inbound = { roomId: id, ts: e.origin_server_ts }
        break
      }
    }
  }
  if (override && ids.includes(override.roomId) && (!inbound || inbound.ts <= override.ts || inbound.roomId === override.roomId)) {
    return { roomId: override.roomId, reason: 'picked' }
  }
  if (inbound && now - inbound.ts < windowHours * 3600_000) return { roomId: inbound.roomId, reason: 'recent', ts: inbound.ts }
  if (item.defaultRoom && ids.includes(item.defaultRoom)) return { roomId: item.defaultRoom, reason: 'default' }
  if (inbound) return { roomId: inbound.roomId, reason: 'last', ts: inbound.ts }
  return { roomId: ids.includes(item.lastRoom) ? item.lastRoom : ids[0], reason: 'last' }
}

// The merged timeline: messages from all of a person's rooms, in time order.
// Stops at the newest "oldest loaded message" among rooms that still have
// older history, so we never show a gap as if nothing was said there.
export function mergedTimeline(item, rooms) {
  let cutoff = 0
  const all = []
  for (const id of item.rooms) {
    const r = rooms[id]
    if (!r) continue
    // removed messages in imported history are duplicates from the import: just hide them
    // a sent message stays shown from this device until the server's copy has arrived (hiding it as
    // soon as the send returned made it vanish for a moment and come back with the next sync)
    const tl = r.timeline.filter((e) => !(e.local && e.realId && r.byId[e.realId]) && !(r.archive && (e.redacted || e.unsigned?.redacted_because)))
    if (!r.reachedStart) {
      const oldest = tl.find((e) => !e.local)
      if (oldest) cutoff = Math.max(cutoff, oldest.origin_server_ts)
    }
    for (const e of tl) all.push({ ev: e, roomId: id })
  }
  const relations = collectRelations(item.rooms.map((id) => rooms[id]).filter(Boolean))
  return {
    cutoff,
    entries: all
      .filter(({ ev }) => ev.origin_server_ts >= cutoff && isDisplayable(ev))
      .map(({ ev, roomId }) => ({ ev: applyEdits(ev, relations), roomId, reactions: relations.reactions[ev.event_id] || null,
        votes: ev.type === POLL_START ? Object.fromEntries(Object.entries(relations.votes[ev.event_id] || {}).map(([k, v]) => [k, v.ids])) : null }))
      .sort((a, b) => a.ev.origin_server_ts - b.ev.origin_server_ts),
    hasMore: item.rooms.some((id) => rooms[id] && !rooms[id].reachedStart),
  }
}

function collectRelations(roomList) {
  const edits = {}
  const reactions = {}
  const votes = {} // poll event id -> { sender: { ids, ts } }
  const redacted = new Set()
  for (const r of roomList) {
    for (const e of r.timeline) {
      if (e.type === 'm.room.redaction') redacted.add(e.redacts)
    }
    for (const e of r.timeline) {
      const rel = e.content?.['m.relates_to']
      if (!rel || redacted.has(e.event_id)) continue
      if (e.type === POLL_RESPONSE && rel.event_id) {
        const v = (votes[rel.event_id] ||= {})
        const prev = v[e.sender]
        if (!prev || prev.ts <= e.origin_server_ts) v[e.sender] = { ids: e.content[POLL_RESPONSE]?.answers || [], ts: e.origin_server_ts }
        continue
      }
      if (rel.rel_type === 'm.replace' && e.content['m.new_content']) {
        const prev = edits[rel.event_id]
        if (!prev || prev.origin_server_ts < e.origin_server_ts) edits[rel.event_id] = e
      } else if (e.type === 'm.reaction' && rel.rel_type === 'm.annotation') {
        const map = (reactions[rel.event_id] ||= {})
        const entry = (map[rel.key] ||= { key: rel.key, count: 0, senders: [] })
        if (!entry.senders.includes(e.sender)) { entry.count++; entry.senders.push(e.sender) } // one per person (bridges can repeat one)
      }
    }
  }
  return { edits, reactions, votes }
}

function applyEdits(ev, { edits }) {
  const ed = edits[ev.event_id]
  if (!ed) return ev
  // bridges mark their own fix-ups (a reel's picture → its video) as not worth an "edited" label
  return { ...ev, content: { ...ed.content['m.new_content'], 'm.relates_to': ev.content['m.relates_to'] }, edited: !ed.content['com.beeper.dont_render_edited'] }
}

// Can you still edit this message of yours? The bridges say what the app allows
// (com.beeper.room_features: WhatsApp/Messenger/Instagram 15 min, Telegram any time;
// iMessage/SMS don't say, so no).
export function canEdit(room, ev, me, now = Date.now()) {
  if (!room || !ev || ev.sender !== me || ev.local || ev.type !== 'm.room.message') return false
  if (ev.redacted || ev.unsigned?.redacted_because) return false
  if (ev.content?.msgtype !== 'm.text') return false
  const f = room.features
  if (!f || !(f.edit > 0)) return false
  if (f.edit_max_age && now - ev.origin_server_ts > f.edit_max_age * 1000) return false
  return true
}

// Delete for everyone: your own messages, where the app allows it (WhatsApp: 2 days).
export function canDelete(room, ev, me, now = Date.now()) {
  if (!room || !ev || ev.sender !== me || ev.local) return false
  if (ev.redacted || ev.unsigned?.redacted_because) return false
  const f = room.features
  if (!f || !(f.delete > 0)) return false
  if (f.delete_max_age && now - ev.origin_server_ts > f.delete_max_age * 1000) return false
  return true
}

export function previewText(ev, me, room = null, group = false) {
  if (!ev) return ''
  if (ev.type === 'm.reaction') {
    const rel = ev.content?.['m.relates_to'] || {}
    const target = room?.byId?.[rel.event_id] || room?.timeline?.find((e) => e.event_id === rel.event_id)
    const quoted = target ? previewText(target, null).replace(/\s+/g, ' ').slice(0, 80) : ''
    const name = cleanName(room?.members?.[ev.sender]?.displayname || '')
    const who = ev.sender === me ? 'You reacted' : group && name ? `${name} reacted` : 'Reacted'
    return quoted ? `${who} ${rel.key} to "${quoted}"` : `${who} ${rel.key}`
  }
  const you = ev.sender === me ? 'You: ' : ''
  if (ev.redacted || ev.unsigned?.redacted_because) return you + 'Message deleted'
  if (ev.type === 'm.sticker') return you + 'Sticker'
  if (ev.type === POLL_START) return you + '📊 ' + (pollOf(ev)?.question || 'Poll')
  const c = ev.content || {}
  const said = c.msgtype === 'm.audio' && room?.transcripts?.t?.[ev.event_id]?.text
  if (said) return `${you}🎤 ${said}`
  if (c.external_url && /instagram\.com\/(reels?|stories)\//.test(c.external_url)) return you + (c.external_url.includes('/stories/') ? '📖 Story' : '🎬 Reel')
  const kinds = { 'm.image': '📷 Photo', 'm.video': '🎥 Video', 'm.audio': c['org.matrix.msc3245.voice'] ? '🎤 Voice message' : '🎵 Audio', 'm.file': '📎 ' + (c.body || 'File'), 'm.location': '📍 Location' }
  return you + (kinds[c.msgtype] || stripReply(c.body || ''))
}

// Remove the "> <@user> quoted text" fallback bridges put in front of replies.
export function stripReply(body) {
  if (!body.startsWith('> ')) return body
  const lines = body.split('\n')
  let i = 0
  while (i < lines.length && lines[i].startsWith('>')) i++
  if (lines[i] === '') i++
  return lines.slice(i).join('\n')
}

// Where my message has got to: 'sending' | 'failed' | 'sent' (on your server)
// | 'delivered' (the bridge handed it to WhatsApp etc.: the bridge bot's read
// receipt) | 'seen' (the other person's read receipt is at or past it).
export function deliveryStatus(room, ev, me) {
  if (ev.status === 'uploading' || ev.status === 'sending' || ev.status === 'failed') return ev.status
  if (!room) return 'sent'
  const idOf = ev.realId || ev.event_id
  const idx = room.timeline.findIndex((e) => e.event_id === idOf)
  if (idx < 0) return 'sent'
  const bot = room.bridge?.bridgebot
  let delivered = false
  for (const [uid, eid] of Object.entries(room.receipts || {})) {
    if (uid === me) continue
    const r = room.timeline.findIndex((e) => e.event_id === eid)
    if (r < idx) continue
    if (uid === bot || isBotLike(uid)) delivered = true
    else return 'seen'
  }
  return delivered ? 'delivered' : 'sent'
}

function isBotLike(uid) {
  const local = uid.slice(1).split(':')[0]
  return /bot$/.test(local) && !local.includes('_')
}
