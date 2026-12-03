import React, { useEffect, useState } from 'react'
import { networkInfo } from '../networks.js'
import { PEOPLE_TYPE as PEOPLE_TYPE_KEY } from '../matrix.js'
import { setBot as setBotConfig } from '../people.js'

const COLORS = ['#e8590c', '#1c7ed6', '#2b8a3e', '#c2255c', '#7048e8', '#0c8599', '#e67700', '#5c940d']

// the same colour a person's initials get, for their name above their messages in groups
export function nameColor(name) {
  let h = 0
  for (const ch of name || '') h = (h * 31 + ch.codePointAt(0)) >>> 0
  return COLORS[h % COLORS.length]
}

export function Avatar({ client, mxc, name, size = 44 }) {
  const url = useMedia(client, mxc, size * 2)
  const initials = (name || '?').replace(/[^\p{L}\p{N} ]/gu, '').trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join('').toUpperCase() || '?'
  let h = 0
  for (const ch of name || '') h = (h * 31 + ch.codePointAt(0)) >>> 0
  return (
    <div className="avatar" style={{ width: size, height: size, fontSize: size * 0.38, background: url ? 'transparent' : COLORS[h % COLORS.length] }}>
      {url ? <img src={url} alt="" /> : initials}
    </div>
  )
}

export function useMedia(client, mxc, width) {
  const [url, setUrl] = useState(() => client.mediaCached?.(mxc, width ? { width } : {}) || null)
  useEffect(() => {
    let live = true
    const cached = client.mediaCached?.(mxc, width ? { width } : {})
    if (cached) { setUrl(cached); return }
    setUrl(null)
    const p = client.mediaUrl(mxc, width ? { width, height: width } : {})
    p?.then((u) => live && setUrl(u)).catch(() => {})
    return () => { live = false }
  }, [client, mxc, width])
  return url
}

// A photo for a bubble or a grid tile. Synapse can only shrink JPEG/PNG/WebP/GIF, so
// iPhone HEIC photos have no small version: fall back to the original (the iPhone and
// Safari show HEIC). `gone` = the file isn't on the server at all (404).
export function usePhoto(client, c, width) {
  const small = c.info?.thumbnail_url || c.url
  const cached = () => client.mediaCached?.(small, { width }) || client.mediaCached?.(c.url, { download: true }) || null
  const [st, setSt] = useState(() => ({ url: cached(), gone: false }))
  useEffect(() => {
    let live = true
    const hit = cached()
    if (hit) { setSt({ url: hit, gone: false }); return }
    setSt({ url: null, gone: false })
    const thumb = client.mediaUrl(small, { width, height: width }) || Promise.reject(new Error('0'))
    thumb.catch((e) => (e.message === '404' && small === c.url ? Promise.reject(e) : client.mediaUrl(c.url, { download: true }) || Promise.reject(e)))
      .then((u) => live && setSt({ url: u, gone: false }))
      .catch((e) => live && setSt({ url: null, gone: true, status: e.message }))
    return () => { live = false }
  }, [client, small, c.url, width])
  return st
}

export function NetBadge({ net, label = false, title }) {
  const n = networkInfo(net)
  return (
    <span className={`net ${label ? 'net-label' : ''}`} style={{ '--net': n.color }} title={title || n.name}>
      {label ? n.name : n.short}
    </span>
  )
}

export function TopBar({ title, onBack, right, children }) {
  return (
    <header className="topbar">
      {onBack && <button className="icon-btn back" onClick={onBack} aria-label="Back"><Icon name="back" /></button>}
      <div className="topbar-title">{children || <h1>{title}</h1>}</div>
      <div className="topbar-right">{right}</div>
    </header>
  )
}

const PATHS = {
  back: 'M15 5l-7 7 7 7',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.3-4.3',
  gear: 'M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z',
  send: 'M5 12l14-7-5 15-3-6-6-2z',
  attach: 'M21 11.5l-8.5 8.5a5 5 0 0 1-7-7L14 4.5a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L15 7.5',
  chevron: 'M6 9l6 6 6-6',
  reply: 'M10 9V5l-7 7 7 7v-4.1c5 0 8.5 1.6 11 5.1-1-5-4-10-11-11z',
  close: 'M6 6l12 12M18 6L6 18',
  link: 'M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1',
  filter: 'M4 5h16l-6.5 7.5V19l-3-1.5v-5z',
  bot: 'M5 9h14v10H5zM12 9V5M12 4.5a.5.5 0 1 0 0-.01M9 13.5h.01M15 13.5h.01M9.5 16.5h5M3 13v2M21 13v2',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01',
  inbox: 'M3 13l3-8h12l3 8v6H3zM3 13h5l1 3h6l1-3h5',
  unread: 'M4 6h16v12H4zM4 7l8 6 8-6',
  people: 'M16 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM22 19v-1a4 4 0 0 0-3-3.9M16 4.1a3.5 3.5 0 0 1 0 6.8',
  check: 'M5 12l5 5 9-10',
  chat: 'M4 5h16v11H9l-5 4z',
  edit: 'M4 20h4L19 9l-4-4L4 16zM14 6l4 4',
  forward: 'M14 5l7 7-7 7M21 12H9a6 6 0 0 0-6 6v1',
  copy: 'M9 9h11v11H9zM5 15H4V4h11v1',
  poll: 'M5 20V10M12 20V4M19 20v-7',
  pin: 'M12 21s-7-6.3-7-11a7 7 0 0 1 14 0c0 4.7-7 11-7 11zM12 12.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z',
  more: 'M5 12h.01M12 12h.01M19 12h.01',
  block: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM5.6 5.6l12.8 12.8',
  timer: 'M12 8v5l3 2M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z',
  pinchat: 'M15 3l6 6-4 1-4 4 1 5-3-3-5 5 5-5-3-3 5 1 4-4z',
  mic: 'M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM19 11a7 7 0 0 1-14 0M12 18v3',
  trash: 'M4 7h16M10 11v6M14 11v6M9 7V4h6v3M6 7l1 13h10l1-13',
  star: 'M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z',
  phone: 'M5 4h3l2 5-2.5 1.5a11 11 0 0 0 6 6L15 14l5 2v3a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z',
  lock: 'M6 11h12v9H6zM8 11V8a4 4 0 0 1 8 0v3',
  archive: 'M3 5h18v4H3zM5 9v10h14V9M10 13h4',
  dot: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  muted: 'M9 5.5A6 6 0 0 1 18 10v3l2 3H8M6 10v3l-2 3h4M10 20a2 2 0 0 0 4 0M3 3l18 18',
  bell: 'M18 10a6 6 0 0 0-12 0v3l-2 3h16l-2-3zM10 20a2 2 0 0 0 4 0',
  plus: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 8v8M8 12h8',
  camera: 'M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1zM12 17a4 4 0 1 0 0-8 4 4 0 0 0 0 8z',
  clip: 'M21 11.5l-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.6-8.6a3.7 3.7 0 0 1 5.2 5.2l-8.6 8.6a1.8 1.8 0 0 1-2.6-2.6l7.9-7.9',
  file: 'M14 3H6v18h12V7zM14 3v4h4M9 13h6M9 17h6',
  gallery: 'M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zM3 16l5-5 4 4 3-3 6 6M15.5 9.5a1.5 1.5 0 1 0 0-.01',
}

export function Icon({ name, size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  )
}

export function timeShort(ts, now = Date.now()) {
  if (!ts) return ''
  const d = new Date(ts)
  const today = new Date(now)
  if (d.toDateString() === today.toDateString()) return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
  const diff = (now - ts) / 86400_000
  if (diff < 6) return d.toLocaleDateString([], { weekday: 'short' })
  if (d.getFullYear() === today.getFullYear()) return d.toLocaleDateString([], { day: 'numeric', month: 'short' })
  return d.toLocaleDateString([], { day: 'numeric', month: 'short', year: '2-digit' })
}

export function ago(ts, now = Date.now()) {
  const m = Math.round((now - ts) / 60000)
  if (m < 1) return 'just now'
  if (m < 60) return `${m} min ago`
  const h = Math.round(m / 60)
  if (h < 24) return `${h}h ago`
  return `${Math.round(h / 24)}d ago`
}

// what to show as "who is this on that app": phone, username, or the chat name
export function identityOf(client, info, roomId) {
  const i = info[roomId]
  if (!i) return ''
  if (i.phone) return '+' + i.phone
  const room = client.rooms[roomId]
  const dn = i.remote && room?.members[i.remote]?.displayname
  return dn || i.title
}

// A short message at the bottom of the screen ("Copied"), gone after a moment.
export function toast(text) {
  window.dispatchEvent(new CustomEvent('inbox:toast', { detail: text }))
}

export function Toaster() {
  const [msg, setMsg] = useState(null)
  useEffect(() => {
    let t
    const on = (e) => { setMsg({ text: e.detail, k: Date.now() }); clearTimeout(t); t = setTimeout(() => setMsg(null), 1500) }
    window.addEventListener('inbox:toast', on)
    return () => { window.removeEventListener('inbox:toast', on); clearTimeout(t) }
  }, [])
  return msg ? <div className="toast" key={msg.k} role="status">{msg.text}</div> : null
}

// Copy text, with the old way as a fallback (some web views refuse the clipboard API).
export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true } catch {}
  try {
    const el = document.createElement('textarea')
    el.value = text
    el.setAttribute('readonly', '')
    el.style.cssText = 'position:fixed;top:0;left:0;opacity:0'
    document.body.appendChild(el)
    el.select()
    const ok = document.execCommand('copy')
    el.remove()
    return ok
  } catch { return false }
}

// "Bots list" switch on a contact or group page: Donna, Pirkiniai, watchers… are found by
// themselves; this moves any chat in or out of the Bots list by hand.
export function BotRow({ client, item }) {
  const flip = () => client.setAccountData(PEOPLE_TYPE_KEY, setBotConfig(client.accountData[PEOPLE_TYPE_KEY], item, !item.bot)).catch(() => {})
  return (
    <ul className="card-list wa-card">
      <li><button className="setting-row" onClick={flip} aria-pressed={!!item.bot}>
        <Icon name="bot" size={20} /><span className="grow">Bots list</span><span className="muted">{item.bot ? 'In Bots' : 'Off'}</span>
      </button></li>
    </ul>
  )
}
