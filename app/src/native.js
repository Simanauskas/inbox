// Bits that only exist in the iPhone app (Capacitor). In the browser these are no-ops
// and the web versions (file inputs, web push) are used instead.
import { Capacitor, registerPlugin } from '@capacitor/core'

export const isNative = Capacitor.isNativePlatform()

// The iPhone photo library, straight away (no Photo Library / Take Photo / Choose Files
// menu): photos and videos, several at once. Returns File objects, [] if cancelled.
export async function pickPhotos() {
  const { FilePicker } = await import('@capawesome/capacitor-file-picker')
  let res
  try {
    res = await FilePicker.pickMedia({ limit: 0, readData: false })
  } catch (e) {
    if (/cancel/i.test(e?.message || '')) return []
    throw e
  }
  return Promise.all((res.files || []).map(async (f) => {
    const blob = await (await fetch(Capacitor.convertFileSrc(f.path))).blob()
    return new File([blob], f.name || 'photo', { type: f.mimeType || blob.type })
  }))
}

// --- Face ID lock ---
const LOCK_KEY = 'inbox.faceIdLock'
export const lockEnabled = () => { try { return isNative && localStorage.getItem(LOCK_KEY) === '1' } catch { return false } }
export const setLockEnabled = (on) => { try { on ? localStorage.setItem(LOCK_KEY, '1') : localStorage.removeItem(LOCK_KEY) } catch {} }

export async function biometryName() {
  if (!isNative) return null
  const { BiometricAuth, BiometryType } = await import('@aparajita/capacitor-biometric-auth')
  const r = await BiometricAuth.checkBiometry()
  if (!r.isAvailable && !r.deviceIsSecure) return null
  return r.biometryType === BiometryType.touchId ? 'Touch ID' : r.biometryType === BiometryType.faceId ? 'Face ID' : 'passcode'
}

// true when unlocked (Face ID, or the iPhone passcode as a fallback)
export async function unlock() {
  const { BiometricAuth } = await import('@aparajita/capacitor-biometric-auth')
  try {
    await BiometricAuth.authenticate({ reason: 'Unlock Inbox', allowDeviceCredential: true, iosFallbackTitle: 'Use passcode' })
    return true
  } catch {
    return false
  }
}

// called when the app comes back from the background
export async function onResume(fn) {
  if (!isNative) return () => {}
  const { App } = await import('@capacitor/app')
  const h = await App.addListener('appStateChange', ({ isActive }) => fn(isActive))
  return () => h.remove()
}

// Hand a link to iOS (WhatsApp, FaceTime, phone, Messenger). Inside the app a plain
// location change would try to load it in the app's own web view and do nothing.
export async function openExternal(url) {
  if (!isNative) { window.location.href = url; return }
  const { AppLauncher } = await import('@capacitor/app-launcher')
  await AppLauncher.openUrl({ url })
}

// App start: no "form" bar (up / down / ✓) above the keyboard. The app itself shrinks to
// sit above the keyboard (capacitor.config.json Keyboard.resize = native), so the header
// with the contact stays in view.
export async function initNative() {
  if (!isNative) return
  try {
    const { Keyboard } = await import('@capacitor/keyboard')
    await Keyboard.setAccessoryBarVisible({ isVisible: false })
    // while the keyboard is up there's no home bar to leave room for
    // The app keeps its full size behind the keyboard (resizing the native view lagged and
    // showed black around the keyboard); the layout just leaves room for it.
    const root = document.documentElement
    const told = () => window.dispatchEvent(new Event('inbox:keyboard'))
    Keyboard.addListener('keyboardWillShow', ({ keyboardHeight }) => { root.style.setProperty('--kb', `${keyboardHeight}px`); root.classList.add('kb-open'); told() })
    Keyboard.addListener('keyboardDidShow', told)
    Keyboard.addListener('keyboardWillHide', () => { root.style.setProperty('--kb', '0px'); root.classList.remove('kb-open'); told() })
    // the app never scrolls as a whole: if iOS shifted or zoomed it to show a field, put it back
    const unshift = () => { if (window.scrollX || window.scrollY) window.scrollTo(0, 0) }
    Keyboard.addListener('keyboardDidHide', () => { unshift(); told() })
    window.visualViewport?.addEventListener('scroll', () => { if (!root.classList.contains('kb-open')) unshift() })
  } catch {}
}

// iPhone app: open Apple Calendar's own "New Event" screen, filled in, with the calendar
// preselected (his "Simanauskas | Personal"; Settings can't pick one yet). Reading the
// calendar list needs calendar access once. Returns false if it couldn't open.
export const CALENDAR_NAME = 'Simanauskas | Personal'
export async function addToAppleCalendar({ title, start, end, place, notes }) {
  if (!isNative) return false
  const { CapacitorCalendar } = await import('@ebarooni/capacitor-calendar')
  let calendarId
  try {
    const p = await CapacitorCalendar.requestFullCalendarAccess()
    if (p.result === 'granted') {
      const { result } = await CapacitorCalendar.listCalendars()
      const want = CALENDAR_NAME.toLowerCase()
      const label = (c) => `${c.source?.title || c.accountName || ''} | ${c.title || ''}`.toLowerCase()
      const hit = result.find((c) => (c.title || '').toLowerCase() === want) || result.find((c) => label(c) === want)
        || result.find((c) => (c.title || '').toLowerCase() === 'personal' && label(c).includes('simanauskas'))
      calendarId = hit?.id
    }
  } catch {}
  await CapacitorCalendar.createEventWithPrompt({
    title, startDate: start.getTime(), endDate: end.getTime(), location: place || undefined, description: notes || undefined,
    ...(calendarId ? { calendarId } : {}),
  })
  return true
}

// --- Notifications (Apple push) ---
// The iPhone gives the app a device token; the server (Sygnal) sends notifications to it
// through Apple. Pusher app id must match the "fit.simas.inbox.ios" app in sygnal.yaml.
export const IOS_PUSH_APP_ID = 'fit.simas.inbox.ios'
const GATEWAY_URL = 'http://sygnal:5000/_matrix/push/v1/notify'
const hexToB64 = (hex) => btoa(String.fromCharCode(...(hex.match(/../g) || []).map((h) => parseInt(h, 16))))

// 'on' | 'off' (not asked yet) | 'denied' | null (not the iPhone app)
export async function nativePushState() {
  if (!isNative) return null
  const { PushNotifications } = await import('@capacitor/push-notifications')
  const { receive } = await PushNotifications.checkPermissions()
  return receive === 'granted' ? 'on' : receive === 'denied' ? 'denied' : 'off'
}

let pushStarted = false
export let pushError = null // why Apple refused to register, if it did
// Ask once (iOS shows its own prompt), then register with Apple on every start so the
// server always has the current token. Tapping a notification opens that chat.
export async function startNativePush(client, { ask = true, onOpen } = {}) {
  if (!isNative) return
  const { PushNotifications } = await import('@capacitor/push-notifications')
  if (!pushStarted) {
    pushStarted = true
    PushNotifications.addListener('registration', async ({ value }) => {
      const pushkey = hexToB64(value)
      try {
        await client.setPusher({
          kind: 'http', app_id: IOS_PUSH_APP_ID, pushkey, app_display_name: 'Inbox', device_display_name: 'iPhone app',
          lang: navigator.language || 'en', data: { url: GATEWAY_URL },
        })
        // the Home Screen web app on this phone would notify a second time
        const { pushers = [] } = await client.api('GET', '/_matrix/client/v3/pushers')
        for (const p of pushers) {
          if (p.app_id !== IOS_PUSH_APP_ID && p.device_display_name === 'iPhone') {
            await client.setPusher({ kind: null, app_id: p.app_id, pushkey: p.pushkey }).catch(() => {})
          }
        }
        // the bridges invite you to a new room for every chat they import; don't notify for those
        await client.setPushRuleEnabled('override', '.m.rule.invite_for_me', false).catch(() => {})
      } catch {}
    })
    PushNotifications.addListener('registrationError', ({ error }) => { pushError = String(error || 'unknown error') })
    PushNotifications.addListener('pushNotificationActionPerformed', ({ notification }) => {
      const roomId = notification?.data?.room_id
      if (roomId) onOpen?.(`#/t/${encodeURIComponent('r:' + roomId)}`)
    })
  }
  let { receive } = await PushNotifications.checkPermissions()
  if (receive !== 'granted' && receive !== 'denied' && ask) receive = (await PushNotifications.requestPermissions()).receive
  if (receive === 'granted') await PushNotifications.register()
  return receive
}

// Clear a chat's notifications from the lock screen once you've read it.
export async function clearNativeNotifications(roomIds) {
  if (!isNative) return
  try {
    const { PushNotifications } = await import('@capacitor/push-notifications')
    const { notifications } = await PushNotifications.getDeliveredNotifications()
    const gone = notifications.filter((n) => roomIds.includes(n.data?.room_id))
    if (gone.length) await PushNotifications.removeDeliveredNotifications({ notifications: gone })
  } catch {}
}

// --- The iPhone app running on a Mac (Apple silicon): mouse and trackpad, not touch ---
// The native side scales the page back up (macOS draws iPad apps at 77 %); here the html gets
// class "mac-app" so hover looks and keyboard behaviour are the Mac ones.
export async function markMacApp() {
  if (!isNative) return false
  try {
    const { mac } = await registerPlugin('InboxShare').isMacApp()
    if (mac) document.documentElement.classList.add('mac-app')
    return !!mac
  } catch { return false }
}
// a finger, not a mouse: phones and iPads, but not the app on a Mac
export const touchUI = () => typeof window !== 'undefined' && !document.documentElement.classList.contains('mac-app') && !!window.matchMedia?.('(pointer: coarse)').matches

// --- Haptics (iPhone app): a light tap for every button, firmer for press-and-hold ---
let hapticsMod = null
export function haptic(kind = 'light') {
  if (!isNative) return
  const go = (m) => {
    const { Haptics, ImpactStyle } = m
    Haptics.impact({ style: kind === 'medium' ? ImpactStyle.Medium : kind === 'heavy' ? ImpactStyle.Heavy : ImpactStyle.Light }).catch(() => {})
  }
  if (hapticsMod) go(hapticsMod)
  else import('@capacitor/haptics').then((m) => { hapticsMod = m; go(m) }).catch(() => {})
}

// Every tap on a button (or anything acting as one) answers with a light tap in the hand.
export function buttonHaptics() {
  if (!isNative) return () => {}
  const on = (e) => {
    const b = e.target.closest?.('button, [role="button"], a[href], .row, label')
    if (b && !b.disabled) haptic('light')
  }
  document.addEventListener('click', on, { capture: true })
  return () => document.removeEventListener('click', on, { capture: true })
}

// Touch screens: tap anywhere outside a text field to put the keyboard away (there's no
// "Done" button above it). Not inside the chat's message box area, where buttons like
// send must keep the keyboard up.
export function tapToDismissKeyboard() {
  if (typeof window === 'undefined' || !touchUI()) return () => {}
  const field = (el) => el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable)
  const on = (e) => {
    const a = document.activeElement
    if (!field(a)) return
    const t = e.target
    if (field(t) || t.closest?.('label, .composer, .mention-list, .attach-menu, .sheet')) return
    a.blur()
  }
  document.addEventListener('touchstart', on, { capture: true, passive: true })
  return () => document.removeEventListener('touchstart', on, { capture: true })
}

// --- Sharing in from other apps (the Share extension) and share-sheet suggestions ---
const InboxShare = isNative ? registerPlugin('InboxShare') : null

// What was shared to Inbox, if anything: { conversation (Inbox chat key or null), files, text }.
// Taken once: the shared copy is removed afterwards.
export async function takePendingShare() {
  if (!InboxShare) return null
  let share
  try { share = await InboxShare.getPendingShare() } catch { return null }
  if (!share?.items?.length) return null
  const files = []
  const texts = []
  for (const it of share.items) {
    if (it.kind === 'text' && it.text) texts.push(it.text)
    else if (it.path) {
      try {
        const blob = await (await fetch(Capacitor.convertFileSrc(it.path))).blob()
        files.push(new File([blob], it.name || 'file', { type: it.type || blob.type }))
      } catch {}
    }
  }
  InboxShare.clearShare().catch(() => {})
  if (!files.length && !texts.length) return null
  return { conversation: share.conversation || null, files, text: texts.join('\n') }
}

// The sign-in, handed to the iPhone app's Keychain so a reply typed on a notification can be sent
// without opening Inbox. null = signed out. Old builds don't have it: no-op.
export function shareSession(s) {
  if (!InboxShare) return
  InboxShare.setSession(s ? { baseUrl: s.baseUrl, token: s.accessToken, userId: s.userId } : { token: '' }).catch(() => {})
}

// "Ask Donna" (Action Button / Shortcuts / Siri): the App Intent leaves a request in the
// App Group and also fires an event while Inbox runs. Old app builds don't have it: no-ops.
export async function takeAssistantRequest() {
  if (!InboxShare) return false
  try { return !!(await InboxShare.takeAssistantRequest()).pending } catch { return false }
}
export function onAssistantRequest(fn) {
  if (!InboxShare) return () => {}
  let h = null
  InboxShare.addListener('assistant', () => fn()).then((x) => { h = x }).catch(() => {})
  return () => h?.remove()
}

// Tell iOS you messaged this chat, so it's suggested (with its photo) at the top of the
// share sheet. image: a small avatar Blob, optional.
const donated = new Map()
export async function donateConversation(key, name, image) {
  if (!InboxShare || !key || !name) return
  if (Date.now() - (donated.get(key) || 0) < 10 * 60_000) return // iOS needs it once in a while, not per message
  donated.set(key, Date.now())
  let b64
  if (image) {
    b64 = await new Promise((resolve) => {
      const r = new FileReader()
      r.onload = () => resolve(String(r.result).split(',')[1])
      r.onerror = () => resolve(undefined)
      r.readAsDataURL(image)
    })
  }
  InboxShare.donate({ key, name, ...(b64 ? { image: b64 } : {}) }).catch(() => {})
}

// --- Attach sheet (like Telegram): recent photos straight away ---
// Old app builds don't have these methods yet: callers fall back to Apple's picker.
let recentCache = null
export const cachedRecentPhotos = () => recentCache
export async function recentPhotos(limit = 90) {
  if (!InboxShare) return null
  try {
    const r = await InboxShare.recentPhotos({ limit, size: 300 })
    recentCache = {
      status: r.status,
      items: (r.items || []).map((it) => ({ ...it, src: Capacitor.convertFileSrc(it.thumb) })),
    }
    return recentCache
  } catch { return null }
}

// the chosen photos/videos as File objects, in the order picked
export async function exportPhotos(ids) {
  const { files } = await InboxShare.exportAssets({ ids })
  return Promise.all((files || []).map(async (f) => {
    const blob = await (await fetch(Capacitor.convertFileSrc(f.path))).blob()
    return new File([blob], f.name || 'photo', { type: f.type || blob.type })
  }))
}

export const manageLimitedPhotos = () => InboxShare?.manageLimitedPhotos().catch(() => {})
export const openAppSettings = () => InboxShare?.openSettings().catch(() => {})

// Files app (documents), not the photo library
export async function pickDocuments() {
  const { FilePicker } = await import('@capawesome/capacitor-file-picker')
  let res
  try { res = await FilePicker.pickFiles({ limit: 0, readData: false }) } catch (e) {
    if (/cancel/i.test(e?.message || '')) return []
    throw e
  }
  return Promise.all((res.files || []).map(async (f) => {
    const blob = await (await fetch(Capacitor.convertFileSrc(f.path))).blob()
    return new File([blob], f.name || 'file', { type: f.mimeType || blob.type })
  }))
}
