// Starting iMessage chats from Inbox. Since 4 Dec 2026 iMessage runs on the Mac-free bridge
// (imessage2, rustpush). It starts chats from its own chat ("start-chat +370…"); the old
// BlueBubbles bridge (whose command was "pm") is switched off and its chats are read-only history.
import { phoneFromUser, emailFromUser } from './networks.js'

const BOT = '@imessage2bot:'
const GHOST = '@imessage2_'

// What start-chat takes: +<digits> or an email address. Anything else (short codes like
// "SmartPosti", or nothing) can't be started.
export function normTarget(t) {
  const s = String(t || '').trim()
  if (/^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i.test(s)) return s.toLowerCase()
  const digits = s.replace(/\D/g, '')
  return /^\+?[\d\s().-]+$/.test(s) && digits.length >= 8 ? '+' + digits : null
}

// The person's number or email, from the old iMessage history chats in this thread
// (written by server/imessage-history/mark-history.py). Null when there's none to start from.
export function historyTarget(item, rooms) {
  for (const id of item?.rooms || []) {
    const a = rooms[id]?.archive
    if (a?.source !== 'imessage-bluebubbles') continue
    for (const p of a.participants || []) {
      const t = normTarget(p)
      if (t) return t
    }
  }
  return null
}

// The new bridge's own chat (where you type its commands)
export function iMessageConnection(rooms) {
  // (a chat the bridge opened says who it is with in its bridge info; the command chat doesn't,
  // which tells it apart from the chat with yourself, where also only you and the bot are)
  return Object.values(rooms).find((r) => r.membership === 'join' && !r.archive && !r.bridge?.channel?.id &&
    Object.entries(r.members || {}).some(([uid, m]) => uid.startsWith(BOT) && m.membership === 'join') &&
    !Object.keys(r.members || {}).some((uid) => uid.startsWith(GHOST))) || null
}

// A live one-to-one iMessage chat with this number or email
export function isIMessageChatWith(room, target) {
  if (!room || room.membership !== 'join' || room.archive) return false
  const t = normTarget(target)
  if (!t) return false
  // the bridge says who the chat is with ("tel:+370…" / "mailto:…"). This also finds the chat
  // with yourself, which has no contact account in it (you are on both ends).
  const b = room.bridge
  if (b?.bridgebot?.startsWith(BOT) && (b['com.beeper.room_type.v2'] || b['com.beeper.room_type']) === 'dm' && b.channel?.id) {
    return normTarget(String(b.channel.id).replace(/^(tel|mailto|sms):/i, '')) === t
  }
  const joined = Object.entries(room.members || {}).filter(([, m]) => m.membership === 'join').map(([uid]) => uid)
  const ghosts = joined.filter((uid) => uid.startsWith(GHOST))
  if (ghosts.length !== 1 || joined.length > 3) return false
  const uid = ghosts[0]
  if (t.startsWith('+')) {
    const ph = phoneFromUser(uid)
    return !!ph && ph.slice(-9) === t.slice(-9)
  }
  return emailFromUser(uid) === t
}

// Opens (or finds) the iMessage chat with a number or email; resolves with its room.
export async function startIMessage(client, target) {
  const t = normTarget(target)
  if (!t) throw new Error('No phone number or email to start an iMessage with.')
  const existing = Object.values(client.rooms).find((r) => isIMessageChatWith(r, t))
  if (existing) return existing
  const conn = iMessageConnection(client.rooms)
  if (!conn) throw new Error('iMessage isn\'t connected (no chat with the iMessage bridge).')
  await client.send(conn.id, { msgtype: 'm.text', body: `start-chat ${t}` })
  const room = await client.waitFor((r) => isIMessageChatWith(r, t), 30000)
  if (!room) throw new Error('iMessage is still setting up the chat. It shows up in your inbox in a moment.')
  return room
}
