// Donna: the voice assistant on sky (/root/projects/donna, https://assistant.simas.fit).
// Inbox signs in to it with his own Matrix sign-in (the server checks it is him), so no
// extra password lives in the app.
//
//   ask(client, blobOrText) -> { say, lang, listen, confirm, cards: [{ who, network, text, room }],
//                                sent: [{ who, room, network }], speech?: '/speech/<id>.mp3', heard? }
//   confirm(client, id, yes) -> the same shape
export const ASSISTANT_URL = (import.meta.env && import.meta.env.VITE_ASSISTANT_URL) || 'https://assistant.simas.fit'

async function post(client, path, body, type) {
  const res = await fetch(ASSISTANT_URL + path, {
    method: 'POST',
    headers: { Authorization: `Bearer ${client.token}`, 'Content-Type': type },
    body,
  })
  if (!res.ok) throw new Error(res.status === 401 ? 'The assistant didn’t accept your sign-in.' : `The assistant answered ${res.status}.`)
  return res.json()
}

export function ask(client, input) {
  if (typeof input === 'string') return post(client, '/ask', JSON.stringify({ text: input }), 'application/json')
  return post(client, '/ask', input, input.type || 'audio/mp4')
}

export function confirm(client, id, yes, appDone = false) {
  return post(client, '/confirm', JSON.stringify({ id, yes, app_done: appDone }), 'application/json')
}

// A tapped choice (send / another wording / cancel / a suggested next step)
export function choose(client, choice) {
  return post(client, '/choose', JSON.stringify({ choice }), 'application/json')
}

export const speechUrl = (path) => (path ? ASSISTANT_URL + path : null)

// --- listening: when did he start and stop talking? (simple energy-based end-of-speech) ---
// The first quarter second sets the room's noise level (its QUIETEST frame, capped, so talking straight
// away can't make his own voice the "noise"); speech is clearly louder than that; after he has spoken,
// END_MS of quiet ends the turn. `peak` is the loudest frame: on 'nothing' the app still sends the
// recording when the meter heard something, or heard nothing at all (a dead meter on iOS, not silence).
// Pure, so it can be tested.
export const VAD = { CALIBRATE_MS: 250, START_FRAMES: 3, END_MS: 1100, NO_SPEECH_MS: 8000, MAX_MS: 45000, FLOOR_CAP: 0.015 }

export function vadStep(state, rms, now) {
  const s = { ...state }
  if (!s.t0) { s.t0 = now; s.floor = rms; s.peak = 0 }
  s.peak = Math.max(s.peak || 0, rms)
  const age = now - s.t0
  if (age < VAD.CALIBRATE_MS) {
    s.floor = Math.min(s.floor, rms)
    return { ...s, event: null }
  }
  const floor = Math.min(Math.max(s.floor, 0.004), VAD.FLOOR_CAP)
  const loud = rms > Math.max(0.02, floor * 2.5)
  const quiet = rms < Math.max(0.012, floor * 1.6)
  if (!s.speaking) {
    s.loudFrames = loud ? (s.loudFrames || 0) + 1 : 0
    if (s.loudFrames >= VAD.START_FRAMES) { s.speaking = true; s.lastLoud = now; return { ...s, event: 'start' } }
    if (age > VAD.NO_SPEECH_MS) return { ...s, event: 'nothing' }
  } else {
    if (!quiet) s.lastLoud = now
    if (now - s.lastLoud > VAD.END_MS) return { ...s, event: 'end' }
  }
  if (age > VAD.MAX_MS) return { ...s, event: s.speaking ? 'end' : 'nothing' }
  return { ...s, event: null }
}

// After 'nothing': send the recording anyway? Yes when the meter was dead (all ~0: iOS gave no levels)
// or something was clearly heard; no for a quiet room (the app says it heard nothing instead).
export const sendAnyway = (peak) => peak < 0.0005 || peak > 0.02
