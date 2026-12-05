import React, { useEffect, useRef, useState } from 'react'
import { ask, confirm as confirmAction, choose as chooseAction, speechUrl, vadStep, sendAnyway, liveListen } from '../assistant.js'
import { haptic } from '../native.js'
import { sendLatestPhotos, LatestPhotos } from '../donnaPhotos.jsx'
import { go } from '../router.js'
import { Icon, NetBadge } from './common.jsx'
import { networkInfo } from '../networks.js'

// Voice mode: talk to the assistant (Action Button → "Ask Donna", or the mic in the Inbox header).
// Listens straight away and stops by itself when he stops talking (sky hears that from the recording it
// gets live, and sends back the words so far, shown as he speaks); the reply is spoken (sky makes the
// voice) and shown. Messages and money requests come back as a card he confirms with a tap or a
// spoken "taip" / "ne". Like the best assistants: one clear state at a time (listening → thinking →
// speaking), what it heard shown, a sound and a tap of the phone when it starts and stops listening,
// tap the orb to interrupt, and it gets out of the way when done.

const REC_TYPES = ['audio/mp4', 'audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus']
const NET_KEY = { WhatsApp: 'whatsapp', Messenger: 'facebook', Instagram: 'instagram', Telegram: 'telegram', iMessage: 'imessage', SMS: 'sms' }
const CLOSE_AFTER_MS = 8000

let audioCtx = null
function ctx() {
  const C = window.AudioContext || window.webkitAudioContext
  if (!C) return null
  if (!audioCtx || audioCtx.state === 'closed') audioCtx = new C()
  audioCtx.resume?.().catch(() => {})
  return audioCtx
}

// Short tones: up = listening, down = done listening (earcons, like Siri and Google)
function earcon(kind) {
  const c = ctx()
  if (!c) return
  const notes = kind === 'start' ? [660, 880] : kind === 'stop' ? [700, 520] : [520]
  notes.forEach((f, i) => {
    const o = c.createOscillator()
    const g = c.createGain()
    o.type = 'sine'
    o.frequency.value = f
    const t = c.currentTime + i * 0.09
    g.gain.setValueAtTime(0.0001, t)
    g.gain.exponentialRampToValueAtTime(0.12, t + 0.015)
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.12)
    o.connect(g).connect(c.destination)
    o.start(t)
    o.stop(t + 0.13)
  })
}

export default function Voice({ client, onClose }) {
  const [phase, setPhase] = useState('listening') // listening | thinking | speaking | idle | error
  const [turn, setTurnState] = useState(null) // the latest exchange: { heard, say, cards, confirm, sent }
  const turnRef = useRef(null) // the same, for callbacks made in an earlier render (listening, audio ended)
  const setTurn = (v) => { turnRef.current = v; setTurnState(v) }
  const [err, setErr] = useState(null)
  const [typing, setTyping] = useState(false)
  const [text, setText] = useState('')
  const [partial, setPartial] = useState('') // his words so far, while he is still talking
  const orb = useRef(null)
  const live = useRef({}) // stream, recorder, timer, audio, closeTimer
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    listen()
    return () => { alive.current = false; stopAll() }
  }, [])

  function stopAll() {
    const l = live.current
    clearInterval(l.timer)
    clearTimeout(l.closeTimer)
    if (l.recorder && l.recorder.state !== 'inactive') { l.recorder.onstop = null; try { l.recorder.stop() } catch {} }
    l.stream?.getTracks().forEach((t) => t.stop())
    if (l.audio) { l.audio.onended = null; l.audio.pause() }
    live.current = {}
  }

  function holdOpen() { clearTimeout(live.current.closeTimer) }
  function closeSoon() {
    clearTimeout(live.current.closeTimer)
    live.current.closeTimer = setTimeout(() => alive.current && onClose(), CLOSE_AFTER_MS)
  }

  async function listen() {
    stopAll()
    setErr(null)
    setTyping(false)
    let stream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
    } catch {
      setPhase('error')
      setErr('Inbox can’t use the microphone. Allow it in Settings, or type instead.')
      return
    }
    if (!alive.current) { stream.getTracks().forEach((t) => t.stop()); return }
    const mimeType = REC_TYPES.find((t) => window.MediaRecorder?.isTypeSupported?.(t))
    const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined)
    const chunks = []
    setPartial('')
    // live: every piece goes to sky, which says when he is done and what it heard so far
    const stream_ = liveListen(client, (r) => {
      if (!alive.current || live.current.recorder !== recorder) return
      if (r.partial) setPartial(r.partial)
      if (r.state === 'end') finish(true)
      else if (r.state === 'nothing') finish(false)
    })
    recorder.ondataavailable = (e) => { if (e.data.size) { chunks.push(e.data); stream_.send(e.data) } }
    // how loud is it, every 50 ms: drives the orb and the end-of-speech check
    const c = ctx()
    const analyser = c?.createAnalyser()
    let buf = null
    if (analyser) {
      analyser.fftSize = 1024
      c.createMediaStreamSource(stream).connect(analyser)
      buf = new Float32Array(analyser.fftSize)
    }
    let vad = {}
    const timer = setInterval(() => {
      if (!analyser) return
      analyser.getFloatTimeDomainData(buf)
      let sum = 0
      for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i]
      const rms = Math.sqrt(sum / buf.length)
      if (orb.current) orb.current.style.setProperty('--level', Math.min(1, rms * 9).toFixed(3))
      vad = vadStep(vad, rms, Date.now())
      if (vad.event === 'end') finish(true)
      // sky decides "nothing" while the live upload works (here the meter may just be dead)
      else if (vad.event === 'nothing' && stream_.broken) finish(sendAnyway(vad.peak) ? 'unsure' : false)
    }, 50)
    live.current = { stream, recorder, timer }
    recorder.start(250)
    setPhase('listening')
    earcon('start')
    haptic('medium')

    function finish(send) {
      const l = live.current
      if (l.recorder !== recorder || recorder.state === 'inactive') return // sky and the meter may both say "done"
      clearInterval(timer)
      if (orb.current) orb.current.style.setProperty('--level', '0')
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop())
        if (!alive.current) return
        earcon('stop')
        haptic('light')
        if (!send || !chunks.length) {
          setPartial('')
          setPhase('idle') // nothing said: a card on screen keeps its buttons
          if (!chunks.length) setErr('The microphone gave no sound. Tap the mic and try again.')
          else if (!turnRef.current) { onClose(); return } // pressed by mistake: just go away
          if (!turnRef.current?.confirm) closeSoon()
          return
        }
        const blob = new Blob(chunks, { type: recorder.mimeType || chunks[0].type })
        run(stream_.final().catch(() => ask(client, blob)))
      }
      recorder.stop()
    }
    live.current.finish = finish
  }

  // tap the orb while listening: done talking now
  function stopListening() { live.current.finish?.(true) }

  async function run(promise, prev) {
    setPhase('thinking')
    setErr(null)
    holdOpen()
    let r
    try {
      r = await promise
    } catch (e) {
      if (!alive.current) return
      setPhase('error')
      setErr(e.message || 'The assistant isn’t answering.')
      return
    }
    if (!alive.current) return
    setPartial('')
    // nothing was said (a press by mistake): no answer; close if that was all
    if (r.dismissed) {
      setPhase('idle')
      if (!turnRef.current) onClose()
      else if (!turnRef.current.confirm) closeSoon()
      return
    }
    // a spoken "taip" to a photo card: the server asks the app to attach and send the photos now
    for (const d of r.do || []) {
      if (d.send_photo) {
        try { await sendLatestPhotos(client, d.send_photo) } catch (e) { setErr(e.message || 'The photo could not be sent.') }
      }
    }
    // a spoken "taip" to a card answers that card: keep showing it, now as sent
    const before = prev || turnRef.current
    const answered = !r.cards?.length && !!before?.confirm // this reply answered the card on screen
    const cards = r.cards?.length ? r.cards : answered || r.sent?.length ? before?.cards || [] : []
    const next = { heard: r.heard ?? '', say: r.text || r.say, cards, confirm: r.confirm, sent: r.sent || [], cancelled: answered && !r.sent?.length, choices: r.choices || [] }
    setTurn(next)
    speak(r)
  }

  function speak(r) {
    const url = speechUrl(r.speech)
    const after = () => {
      if (!alive.current) return
      if (r.listen) listen()
      else { setPhase('idle'); if (!turnRef.current?.confirm) closeSoon() }
    }
    if (!url) { setPhase('idle'); setTimeout(after, 1200); return }
    const audio = new Audio(url)
    live.current.audio = audio
    audio.onended = after
    audio.onerror = after
    setPhase('speaking')
    audio.play().catch(after)
  }

  // tap the orb while it speaks: stop and listen (barge-in)
  function interrupt() {
    const a = live.current.audio
    if (a) { a.onended = null; a.pause() }
    listen()
  }

  function decide(yes) {
    const t = turnRef.current
    if (!t?.confirm) return
    stopAll()
    haptic(yes ? 'medium' : 'light')
    setTurn({ ...t, confirm: '' })
    const photos = yes ? (t.cards || []).filter((c) => c.kind === 'photo') : []
    run(photos.length ? sendPhotos(photos).then(() => confirmAction(client, t.confirm, true, true)) : confirmAction(client, t.confirm, yes), { ...t, heard: '' })
  }

  // her photo card: the app attaches the newest photos from the gallery and sends them itself
  async function sendPhotos(cards) {
    for (const c of cards) await sendLatestPhotos(client, { room: c.room, count: c.count || 1, caption: c.caption || '' })
  }

  // A/B/C: send as it is, another wording, change it, cancel — or one of her suggested next steps
  function pick(ch) {
    const t = turnRef.current
    stopAll()
    haptic(ch.primary ? 'medium' : 'light')
    setTurn({ ...t, confirm: '', choices: [] })
    const photos = ch.app === 'send_photo' ? (t.cards || []).filter((c) => c.kind === 'photo') : []
    run(photos.length ? sendPhotos(photos).then(() => chooseAction(client, { ...ch, app_done: true })) : chooseAction(client, ch), { ...t, heard: '' })
  }

  function sendTyped(e) {
    e.preventDefault()
    const s = text.trim()
    if (!s) return
    setText('')
    stopAll()
    setTurn({ heard: s, say: '', cards: [] })
    run(ask(client, s))
  }

  function openChat(room) {
    onClose()
    go('t', `r:${room}`)
  }

  const status = phase === 'listening' ? 'Listening…' : phase === 'thinking' ? 'Thinking…' : phase === 'speaking' ? '' : phase === 'error' ? '' : ''
  const orbAction = phase === 'listening' ? stopListening : phase === 'speaking' ? interrupt : phase === 'thinking' ? null : listen
  const orbLabel = phase === 'listening' ? 'Done talking' : phase === 'speaking' ? 'Stop and talk' : 'Talk again'

  return (
    <div className="vm" role="dialog" aria-label="Donna" onPointerDown={phase === 'idle' ? holdOpen : undefined}>
      <header className="vm-top">
        <button className="icon-btn" onClick={onClose} aria-label="Close"><Icon name="close" /></button>
        <span className="vm-name">Donna</span>
        <button className="icon-btn" onClick={() => { stopAll(); setPhase('idle'); setTyping((v) => !v) }} aria-label="Type instead"><span className="vm-aa">Aa</span></button>
      </header>

      <div className="vm-body">
        {partial && (phase === 'listening' || phase === 'thinking') ? <p className="vm-heard live">“{partial}”</p>
          : turn?.heard ? <p className="vm-heard">“{turn.heard}”</p> : null}
        {turn?.say && phase !== 'thinking' ? <p className="vm-say">{turn.say}</p> : null}
        {err && <p className="vm-err">{err}</p>}
        {!turn && !partial && phase === 'listening' && (
          <div className="vm-examples muted">
            <p>Try:</p>
            <p>„Parašyk Ilonai, kad vėluoju 5 minutes“</p>
            <p>„Paprašyk Inos pinigų už tenisą, sumokėjau 27“</p>
            <p>„Kokia šiandien treniruotė?“</p>
          </div>
        )}

        {turn?.cards?.map((c, i) => {
          const event = c.kind === 'event'
          const done = turn.sent?.some((s) => (event ? s.title === c.title : s.room === c.room))
          const net = NET_KEY[c.network] || 'matrix'
          return (
            <div key={i} className={`vm-card ${done ? 'sent' : ''} ${turn.cancelled ? 'cancelled' : ''}`}>
              <div className="vm-card-head">
                {event
                  ? <span className="vm-initial vm-cal" aria-hidden="true">📅</span>
                  : <span className="vm-initial" style={{ background: networkInfo(net).color }}>{(c.who || '?').trim()[0]}</span>}
                <span className="grow bold">{c.who}</span>
                {!event && <NetBadge net={net} label />}
              </div>
              <p className="vm-card-text">{c.text}</p>
              {c.kind === 'photo' && !done && !turn.cancelled && <LatestPhotos count={c.count || 1} className="vm-photos" />}
              {turn.confirm && turn.choices?.length ? null : turn.confirm ? (
                <div className="vm-card-actions">
                  <button className="vm-btn" onClick={() => decide(false)}>Cancel</button>
                  <button className="vm-btn primary" onClick={() => decide(true)}>
                    {event ? <><Icon name="check" size={18} /> Add</> : <><Icon name="send" size={18} /> Send</>}
                  </button>
                </div>
              ) : done ? (
                <div className="vm-card-actions">
                  <span className="vm-sent"><Icon name="check" size={18} /> {event ? 'Added' : 'Sent'}</span>
                  {!event && <button className="vm-btn" onClick={() => openChat(c.room)}>Open chat</button>}
                </div>
              ) : turn.cancelled ? <div className="vm-card-actions"><span className="muted">{event ? 'Not added' : 'Not sent'}</span></div> : null}
            </div>
          )
        })}
        {turn?.choices?.length > 0 && phase !== 'thinking' && (
          <div className="vm-choices">
            {turn.choices.map((ch, i) => (
              <button key={i} className={`vm-choice ${ch.primary ? 'primary' : ''} ${ch.variant !== undefined ? 'variant' : ''}`} onClick={() => pick(ch)}>
                {ch.variant !== undefined && <span className="donna-letter">{String.fromCharCode(66 + ch.variant)}</span>}
                {ch.primary && turn.choices.some((x) => x.variant !== undefined) && <span className="donna-letter">A</span>}
                <span>{ch.label}</span>
              </button>
            ))}
          </div>
        )}
        {turn?.confirm && <p className="vm-hint muted small">or just say it: “taip”, “antrą”, “ne”…</p>}
      </div>

      {typing ? (
        <form className="vm-type" onSubmit={sendTyped}>
          <input autoFocus value={text} onChange={(e) => setText(e.target.value)} placeholder="Type to Donna" enterKeyHint="send" />
          <button className="icon-btn" type="submit" aria-label="Send"><Icon name="send" /></button>
        </form>
      ) : (
        <div className="vm-bottom">
          <button ref={orb} className={`vm-orb ${phase}`} onClick={orbAction || undefined} disabled={!orbAction} aria-label={orbLabel}>
            <span className="vm-orb-core">{phase === 'idle' || phase === 'error' ? <Icon name="mic" size={30} /> : null}</span>
          </button>
          <p className="vm-status muted">{status || (phase === 'idle' || phase === 'error' ? 'Tap to talk' : phase === 'speaking' ? 'Tap to interrupt' : '')}</p>
        </div>
      )}
    </div>
  )
}
