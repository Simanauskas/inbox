export const go = (view, arg) => { location.hash = arg ? `/${view}/${encodeURIComponent(arg)}` : view === 'inbox' ? '' : `/${view}` }

// A chat opened from a notification sits straight on top of the chat list: swiping back
// goes home, never to whatever chat was open before. The browser's own history still has
// that older chat, so back() goes home by hand while the chat list is what's underneath.
let freshNext = false
let homeUnder = false
export const openFresh = (hash) => { if (location.hash !== hash) { freshNext = true; location.hash = hash } }
export const takeFresh = () => { const f = freshNext; freshNext = false; return f }
export const setHomeUnder = (v) => { homeUnder = v }
export const back = () => { if (homeUnder || !(history.length > 1 && location.hash)) go('inbox'); else history.back() }

// Opening a message from search: the chat jumps to it (loading history back to it) and
// shows it with the messages around it. Search sets it, the chat takes it once.
let jumpTarget = null
export const jumpTo = (t) => { jumpTarget = t; window.dispatchEvent(new Event('inbox:jump')) }
export const takeJump = (key) => { if (jumpTarget?.key !== key) return null; const t = jumpTarget; jumpTarget = null; return t }
