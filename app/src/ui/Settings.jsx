import React, { useEffect, useState } from 'react'
import { isNative, lockEnabled, setLockEnabled, biometryName, unlock, nativePushState, startNativePush, openExternal, pushError } from '../native.js'
import { go, back } from '../router.js'
import { PEOPLE_TYPE, VOCAB_TYPE } from '../matrix.js'
import { normConfig } from '../people.js'
import { pushState, enablePush, disablePush } from '../push.js'
import { NetBadge, TopBar, toast, copyText } from './common.jsx'
import { DEFAULT_REACTIONS, quickReactions, splitEmojis } from '../emoji.js'
import { THEMES, getTheme, setTheme } from '../theme.js'

// The emojis in your reaction bar (press and hold a message). Synced to all your devices.
function Reactions({ client, cfg }) {
  const current = quickReactions(cfg)
  const [text, setText] = useState(current.join(''))
  const picked = splitEmojis(text).slice(0, 8)
  const changed = picked.join('') !== current.join('')
  const save = (list) => client.setAccountData(PEOPLE_TYPE, { ...cfg, quickReactions: list })
  return (
    <div className="card">
      <input className="reaction-edit" value={text} onChange={(e) => setText(e.target.value)} aria-label="Your reaction emojis" inputMode="text" />
      <p className="hint">Type up to 8 emojis, in the order you want them. Any other emoji is one tap away under ＋.</p>
      <div className="sugg-actions">
        <button className="text-btn" onClick={() => { setText(DEFAULT_REACTIONS.join('')); save(DEFAULT_REACTIONS) }}>Reset</button>
        <button className="primary" disabled={!changed || !picked.length} onClick={() => save(picked)}>Save</button>
      </div>
    </div>
  )
}

function NativeNotifications({ client }) {
  const [state, setState] = useState(null)
  const refresh = () => nativePushState().then(setState)
  useEffect(() => { refresh() }, [])
  if (state === null) return <div className="card"><span className="spinner small" /></div>
  return (
    <div className="card">
      {state === 'on' && !pushError && <p>✓ On. New messages show on your iPhone even when Inbox is closed. You can mute a chat to silence it.</p>}
      {state === 'on' && pushError && <p className="error">Allowed, but Apple didn't register this iPhone: {pushError}</p>}
      {state === 'off' && <>
        <p>Get notified of new messages even when Inbox is closed.</p>
        <button className="wide-btn" onClick={() => startNativePush(client).then(refresh)}>Turn on notifications</button>
      </>}
      {state === 'denied' && <>
        <p>Notifications are off for Inbox. Turn them on in the iPhone's Settings → Inbox → Notifications.</p>
        <button className="wide-btn" onClick={() => openExternal('app-settings:')}>Open Settings</button>
      </>}
    </div>
  )
}

function Notifications({ client }) {
  const [state, setState] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const refresh = () => pushState(client).then(setState)
  useEffect(() => { refresh() }, [])

  async function run(fn) {
    setBusy(true)
    setErr(null)
    try { await fn(client) } catch (e) { setErr(e.message) }
    setBusy(false)
    refresh()
  }

  if (state === null) return <div className="card"><span className="spinner small" /></div>
  return (
    <div className="card">
      {state === 'on' && <>
        <p>✓ On. You'll be notified of new messages even when Inbox is closed.</p>
        <button className="wide-btn" disabled={busy} onClick={() => run(disablePush)}>Turn off</button>
      </>}
      {state === 'off' && <>
        <p>Get notified of new messages even when Inbox is closed.</p>
        <button className="wide-btn" disabled={busy} onClick={() => run(enablePush)}>{busy ? 'Turning on…' : 'Turn on notifications'}</button>
      </>}
      {state === 'install' && <p>On iPhone, notifications only work for apps on the Home Screen: tap <b>Share</b> → <b>Add to Home Screen</b>, open Inbox from there, then come back here.</p>}
      {state === 'denied' && <p>Notifications are blocked for Inbox. Allow them in your phone's or browser's settings, then come back here.</p>}
      {state === 'unconfigured' && <p className="muted">Your server doesn't have push notifications set up yet. Run <code>./setup.sh</code> again on the server to add them.</p>}
      {state === 'unsupported' && <p className="muted">This browser doesn't support push notifications.</p>}
      {err && <p className="error">{err}</p>}
    </div>
  )
}

// Settings → Look: tap a theme to switch straight away (saved on this device)
export function ThemePicker() {
  const [current, setCurrent] = useState(getTheme)
  return (
    <div className="theme-grid" role="radiogroup" aria-label="Theme">
      {THEMES.map((t) => {
        const s = t.swatch
        return (
          <button key={t.id} role="radio" aria-checked={current === t.id} className={`theme-opt ${current === t.id ? 'on' : ''}`}
            onClick={() => { setTheme(t.id); setCurrent(t.id) }}>
            <span className="theme-preview" style={{ background: s.bg, color: s.text, fontFamily: s.font, borderColor: s.border || 'transparent' }}>
              <span className="tp-row" style={{ background: s.surface, borderRadius: s.radius, outline: s.border ? `2px solid ${s.border}` : undefined }}>
                <span className="tp-dot" style={{ background: s.accent, borderRadius: s.radius > 4 ? '50%' : s.radius }} />
                <span className="tp-lines"><b style={{ background: s.text }} /><i style={{ background: s.text }} /></span>
              </span>
              <span className="tp-bubble" style={{ background: s.accent, borderRadius: s.radius, outline: s.border ? `2px solid ${s.border}` : undefined }} />
            </span>
            <span className="theme-name">{t.name}</span>
            <span className="theme-desc">{t.desc}</span>
          </button>
        )
      })}
    </div>
  )
}

// bot user names the server setup script gives each bridge
const BRIDGES = [
  { net: 'whatsapp', bot: 'whatsappbot', how: 'Send "login qr", then scan the code in WhatsApp: Settings, Linked devices, Link a device.' },
  { net: 'telegram', bot: 'telegrambot', how: 'Send "login" and follow the steps (phone number, then the code Telegram sends you).' },
  { net: 'facebook', bot: 'facebookbot', how: 'Send "login", then pick a method. Username and password is easiest; the setup guide covers the cookie method.' },
  { net: 'instagram', bot: 'instagrambot', how: 'Send "login" and follow the steps. It asks for cookies from instagram.com; the setup guide shows how.' },
  { net: 'imessage', bot: 'imessagebot', how: 'Works through the BlueBubbles app on your Mac. Once that is set up it connects by itself; open this to check it is connected.' },
]
const WINDOWS = [1, 3, 6, 12, 24, 48, 168]

export default function Settings({ ctx }) {
  const { client, model, onLogout } = ctx
  const cfg = normConfig(client.accountData[PEOPLE_TYPE])
  const [busy, setBusy] = useState(null)
  const [err, setErr] = useState(null)
  const server = client.userId.split(':').slice(1).join(':')
  const broken = bridgeTrouble(client)

  async function openBridge(b) {
    const botId = `@${b.bot}:${server}`
    const existing = model.connections.find((c) => client.rooms[c.rooms[0]]?.members[botId] || client.rooms[c.rooms[0]]?.heroes.includes(botId))
    if (existing) return go('t', existing.key)
    setBusy(b.net)
    setErr(null)
    try {
      const roomId = await client.createDM(botId)
      // wait for the room to show up in sync
      for (let i = 0; i < 40 && !client.rooms[roomId]; i++) await new Promise((r) => setTimeout(r, 250))
      await client.send(roomId, { msgtype: 'm.text', body: 'help' }).catch(() => {})
      go('t', `r:${roomId}`)
    } catch (e) {
      setErr(`Couldn't reach the ${b.net} bridge (${e.message}). Is it running on the server?`)
    } finally { setBusy(null) }
  }

  return (
    <div className="page settings">
      <TopBar onBack={back} title="Settings" />
      <div className="scroll">
        <h3 className="section">Look</h3>
        <ThemePicker />
        <p className="hint">Saved on this device only, so you can try a different one on each.</p>

        <h3 className="section">Replies</h3>
        <div className="card">
          <label className="setting">
            <span>Reply on the app they last wrote from, if it was within</span>
            <select value={cfg.replyWindowHours} onChange={(e) => client.setAccountData(PEOPLE_TYPE, { ...cfg, replyWindowHours: Number(e.target.value) })}>
              {WINDOWS.map((h) => <option key={h} value={h}>{h < 24 ? `${h} h` : h === 168 ? '1 week' : `${h / 24} days`}</option>)}
            </select>
          </label>
          <p className="hint">After that, new messages go to the person's default app.</p>
        </div>

        <h3 className="section">Reply suggestions</h3>
        <SuggestionsStatus client={client} />

        <h3 className="section">Dictation words</h3>
        <VocabSettings client={client} />

        <h3 className="section">Reactions</h3>
        <Reactions client={client} cfg={cfg} />

        <h3 className="section">Notifications</h3>
        {isNative ? <NativeNotifications client={client} /> : <Notifications client={client} />}

        {isNative && <><h3 className="section">Privacy</h3><LockSetting /></>}

        <h3 className="section">Connected apps</h3>
        <p className="hint">Each app is connected through a bridge bot on your server. Open one and follow its instructions to log in.</p>
        {err && <p className="error">{err}</p>}
        <ul className="card-list">
          {BRIDGES.map((b) => (
            <li key={b.net} className="channel-row">
              <NetBadge net={b.net} label />
              {broken[b.net] ? <span className="grow error small">⚠️ {bridgeProblem(broken[b.net])}</span> : <span className="grow muted small">{b.how}</span>}
              <button className="pill" disabled={busy === b.net} onClick={() => openBridge(b)}>{busy === b.net ? '…' : 'Open'}</button>
            </li>
          ))}
        </ul>
        {model.connections.length > 0 && <>
          <h3 className="section">Bridge chats</h3>
          <ul className="card-list">
            {model.connections.map((c) => (
              <li key={c.key}><button className="row" onClick={() => go('t', c.key)}><span className="grow">{c.name}</span></button></li>
            ))}
          </ul>
        </>}

        <h3 className="section">Account</h3>
        <div className="card">
          <p>Signed in as <b>{client.userId}</b></p>
          <p className="muted small">{client.baseUrl}</p>
          <button className="wide-btn danger" onClick={async () => { await disablePush(client).catch(() => {}); await client.logout(); onLogout() }}>Sign out</button>
        </div>
      </div>
    </div>
  )
}

// iPhone app: lock Inbox with Face ID (or the passcode)
function LockSetting() {
  const [on, setOn] = useState(lockEnabled)
  const [kind, setKind] = useState(null)
  useEffect(() => { biometryName().then(setKind).catch(() => setKind(null)) }, [])
  if (!kind) return <p className="hint">Set up Face ID or a passcode on this iPhone to lock Inbox.</p>
  async function toggle() {
    if (!on && !(await unlock())) return // prove it works before turning it on
    setLockEnabled(!on)
    setOn(!on)
  }
  return (
    <div className="card">
      <label className="radio">
        <input type="checkbox" checked={on} onChange={toggle} />
        <span>Lock with {kind}</span>
      </label>
      <p className="muted small">Asks when you open Inbox and after it's been in the background for a minute.</p>
    </div>
  )
}

// Reply suggestions are written by Claude on your subscription. The sign-in token lasts a
// year and can only be renewed by signing in again; the server checks it daily (suggest.py).
export const STATUS_TYPE = 'fit.simas.inbox.status'
export const HEALTH_TYPE = 'fit.simas.inbox.health' // bridge logins, from server/health

// A bridge that needs him: logged out now, or disconnected for a while (sky waits 15 min).
// Skipped if sky hasn't checked for a day (the checker itself is down: no stale alarms).
export function bridgeTrouble(client) {
  const h = client.accountData[HEALTH_TYPE]
  if (!h?.bridges || Date.now() - (h.checked || 0) > 86400_000) return {}
  return Object.fromEntries(Object.entries(h.bridges).filter(([, b]) => !b.ok))
}

const STATE_TEXT = {
  LOGGED_OUT: 'Logged out. Open it and log in again.',
  BAD_CREDENTIALS: 'The login stopped working. Open it and log in again.',
  NO_LOGIN: 'Not logged in. Open it to log in.',
  UNREACHABLE: "The bridge isn't answering on sky.",
  TRANSIENT_DISCONNECT: "Can't connect for a while now.",
}
export const bridgeProblem = (b) => STATE_TEXT[b.state] || `Not working (${String(b.state || '').toLowerCase().replace(/_/g, ' ')}).`

// The red number on the Settings button: things in Settings that need him.
export function settingsAlerts(client) {
  return (claudeTrouble(client) ? 1 : 0) + Object.keys(bridgeTrouble(client)).length
}
export function claudeTrouble(client) {
  const st = client.accountData[STATUS_TYPE]?.claude
  if (!st?.configured) return null
  if (!st.ok) return 'expired'
  if (st.expires && st.expires - Date.now() < 14 * 86400_000) return 'expiring'
  return null
}

const RENEW_1 = 'ssh -t inbox /root/.local/bin/claude setup-token'
const RENEW_2 = `ssh -t inbox 'read -rsp "Paste token: " T; echo; [ -n "$T" ] && sed -i "/^SUGGEST_CLAUDE_TOKEN=/d" /root/projects/inbox/server/.env && echo "SUGGEST_CLAUDE_TOKEN=$T" >> /root/projects/inbox/server/.env && cd /root/projects/inbox/server && docker compose up -d suggest && echo "Saved and restarted ✓"'`

function SuggestionsStatus({ client }) {
  const st = client.accountData[STATUS_TYPE]?.claude
  const trouble = claudeTrouble(client)
  const copy = (t) => copyText(t).then((ok) => toast(ok ? 'Copied' : "Couldn't copy"))
  const date = (ms) => new Date(ms).toLocaleDateString([], { day: 'numeric', month: 'long', year: 'numeric' })
  return (
    <div className="card">
      {!st?.configured && <p className="muted">Written by the free model on your server.</p>}
      {st?.configured && !trouble && <p>✓ Written by Claude on your subscription. The sign-in is good until about {date(st.expires)}; you'll be told two weeks before.</p>}
      {trouble === 'expiring' && <p>⚠️ The Claude sign-in runs out around <b>{date(st.expires)}</b>. Renew it with the two commands below.</p>}
      {trouble === 'expired' && <p className="error">The Claude sign-in stopped working{st.error ? ` (${st.error.slice(0, 80)})` : ''}. Until it's renewed, the free model writes the suggestions.</p>}
      {trouble && <>
        <p className="small">On your Mac, in Terminal: 1) sign in and copy the token it prints</p>
        <pre className="cmd" onClick={() => copy(RENEW_1)}>{RENEW_1}</pre>
        <p className="small">2) save it on the server (paste when asked)</p>
        <pre className="cmd" onClick={() => copy(RENEW_2)}>{RENEW_2}</pre>
        <p className="hint">Tap a command to copy it.</p>
      </>}
    </div>
  )
}

// Names and words for dictation and voice transcripts (server/transcribe): his own, the ones
// learned from what he corrects in dictated messages, plus his contacts' names automatically.
const LEARNED_AFTER = 2
function VocabSettings({ client }) {
  const doc = client.accountData[VOCAB_TYPE] || {}
  const [word, setWord] = useState('')
  const removed = new Set((doc.removed || []).map((w) => w.toLowerCase()))
  const mine = (doc.words || []).filter((w) => !removed.has(w.toLowerCase()))
  const learned = Object.entries(doc.edits || {}).filter(([w, e]) => e.count >= LEARNED_AFTER && !removed.has(w.toLowerCase()))
  const add = (e) => {
    e.preventDefault()
    const w = word.trim()
    if (!w) return
    setWord('')
    client.updateVocab((d) => {
      d.removed = d.removed.filter((x) => x.toLowerCase() !== w.toLowerCase())
      if (!d.words.some((x) => x.toLowerCase() === w.toLowerCase())) d.words.push(w)
    }).catch(() => {})
  }
  const drop = (w) => client.updateVocab((d) => {
    d.words = d.words.filter((x) => x !== w)
    if (d.edits[w]) d.removed.push(w) // learned: don't learn it back
  }).catch(() => {})
  return (
    <div className="vocab">
      <p className="hint">Names and words that voice transcripts and dictation should get right, like your dog's name. Your contacts' names are included automatically, and words you correct in dictated messages are learned after the second time.</p>
      <form className="vocab-add" onSubmit={add}>
        <input value={word} onChange={(e) => setWord(e.target.value)} placeholder="Add a name or word (e.g. Kraulis)" enterKeyHint="done" aria-label="Add a word" />
        <button className="pill" disabled={!word.trim()}>Add</button>
      </form>
      {(mine.length > 0 || learned.length > 0) && (
        <div className="vocab-words">
          {mine.map((w) => <span key={w} className="chip">{w}<button onClick={() => drop(w)} aria-label={`Remove ${w}`}>×</button></span>)}
          {learned.map(([w, e]) => (
            <span key={w} className="chip learned" title={`Learned: heard as ${(e.from || []).join(', ')}`}>{w}<small>learned</small><button onClick={() => drop(w)} aria-label={`Remove ${w}`}>×</button></span>
          ))}
        </div>
      )}
    </div>
  )
}
