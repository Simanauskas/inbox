// The Mac app (Electron shell in /desktop) loads this same web app and gives it `window.inboxDesktop`
// (its preload). Here the web app uses it: Mac look (no touch UI), the Dock badge, Mac notifications
// with inline reply and Donna's buttons, and "Ask Donna" from the menu or ⌥Space anywhere.
// In a browser or the iPhone app `desktop` is null and everything here does nothing.
export const desktop = typeof window !== 'undefined' && window.inboxDesktop ? window.inboxDesktop : null

export function markDesktop() {
  if (!desktop) return false
  document.documentElement.classList.add('mac-app', 'desktop-app')
  return true
}

export function desktopBadge(n) {
  desktop?.setBadge(n || 0)
}

// a new message while the window isn't in front: a Mac notification (reply inline; Donna's choices as buttons)
export function desktopNotify({ id, title, body, roomId, hash, choices }) {
  if (!desktop || document.hasFocus()) return false
  const buttons = (choices || []).filter((c) => !c.app).slice(0, 3) // photo choices need the open app
  desktop.notify({ id, title, body, roomId, hash, choices: buttons })
  return true
}

// what he did with a notification or the menu: { hash } open a chat, { roomId, reply } a typed reply,
// { roomId, choice } one of Donna's buttons, { donna: true } Ask Donna
export const onDesktopAction = (fn) => (desktop ? desktop.onAction(fn) : () => {})

// The Mac app notifies by itself. A browser push registration from a Mac (Safari, or the old Dock
// web app) would show every message a second time, so the Mac app removes those when it starts.
// The iPhone app's and other browsers' registrations are left alone.
export async function dropMacWebPush(client) {
  if (!desktop) return 0
  let n = 0
  const { pushers = [] } = await client.api('GET', '/_matrix/client/v3/pushers')
  for (const p of pushers) {
    if (p.kind !== 'http' || p.device_display_name !== 'Mac' || !p.data?.endpoint) continue
    await client.setPusher({ kind: null, app_id: p.app_id, pushkey: p.pushkey })
    n++
  }
  return n
}
