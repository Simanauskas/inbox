// Inbox for Mac: a real Mac app around the Inbox web app (https://inbox.simas.fit).
// The web app does everything (chats, Donna); this shell adds what only a Mac app can:
// a Mac window and menus, Dock badge, Mac notifications with inline reply and Donna's buttons,
// ⌥Space for "Ask Donna" from anywhere, the microphone for voice mode, and it keeps running
// when the window is closed (like Messages), so notifications keep coming.
const { app, BrowserWindow, Menu, Notification, globalShortcut, ipcMain, shell, session, systemPreferences, nativeTheme } = require('electron')
const path = require('path')
const fs = require('fs')

const HOME = process.env.INBOX_URL || 'https://inbox.simas.fit'
const ORIGINS = [new URL(HOME).origin, 'https://assistant.simas.fit', 'https://matrix.simas.fit']
let win = null
let quitting = false
const notes = new Map() // keep notifications alive so their click/reply handlers fire

if (!app.requestSingleInstanceLock()) app.quit()
app.on('second-instance', () => show())

const stateFile = () => path.join(app.getPath('userData'), 'window.json')
function loadState() {
  try { return JSON.parse(fs.readFileSync(stateFile(), 'utf8')) } catch { return { width: 1200, height: 800 } }
}
function saveState() {
  if (!win || win.isDestroyed() || win.isMinimized() || win.isFullScreen()) return
  try { fs.writeFileSync(stateFile(), JSON.stringify(win.getBounds())) } catch {}
}

function createWindow() {
  const st = loadState()
  win = new BrowserWindow({
    ...st, minWidth: 420, minHeight: 520, title: 'Inbox', show: false,
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#000000' : '#ffffff',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true, spellcheck: true },
  })
  win.loadURL(HOME)
  win.once('ready-to-show', () => win.show())
  win.on('resize', saveState)
  win.on('move', saveState)
  // closing the window hides it (⌘Q quits), so messages and notifications keep arriving
  win.on('close', (e) => { if (!quitting) { e.preventDefault(); win.hide() } })
  // links to other sites open in the browser
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith(HOME)) return { action: 'allow' }
    shell.openExternal(url)
    return { action: 'deny' }
  })
  win.webContents.on('will-navigate', (e, url) => {
    if (!url.startsWith(HOME)) { e.preventDefault(); shell.openExternal(url) }
  })
  win.on('focus', () => { for (const n of notes.values()) n.close(); notes.clear() })
}

function show() {
  if (!win || win.isDestroyed()) createWindow()
  if (win.isMinimized()) win.restore()
  win.show()
  win.focus()
}
const toPage = (data) => { if (win && !win.isDestroyed()) win.webContents.send('action', data) }

function askDonna() {
  show()
  toPage({ donna: true })
}

// microphone (Donna's voice mode) and notifications, only for Inbox's own sites
function permissions() {
  const allowed = new Set(['media', 'notifications', 'clipboard-sanitized-write', 'clipboard-read', 'fullscreen'])
  const ours = (url) => ORIGINS.some((o) => (url || '').startsWith(o))
  session.defaultSession.setPermissionRequestHandler(async (wc, perm, cb, details) => {
    if (!allowed.has(perm) || !ours(details.requestingUrl || wc.getURL())) return cb(false)
    if (perm === 'media' && (details.mediaTypes || []).includes('audio')) {
      return cb(await systemPreferences.askForMediaAccess('microphone'))
    }
    cb(true)
  })
  session.defaultSession.setPermissionCheckHandler((wc, perm, origin) => allowed.has(perm) && ours(origin))
}

ipcMain.on('notify', (_e, n) => {
  if (!Notification.isSupported()) return
  const note = new Notification({
    title: n.title || 'Inbox', body: n.body || '', hasReply: !!n.roomId, replyPlaceholder: 'Reply…',
    actions: (n.choices || []).map((c) => ({ type: 'button', text: String(c.label).slice(0, 40) })),
  })
  const key = n.id || String(Date.now())
  notes.set(key, note)
  const done = () => notes.delete(key)
  note.on('click', () => { show(); toPage({ hash: n.hash }); done() })
  note.on('reply', (_ev, reply) => { if (reply?.trim()) toPage({ roomId: n.roomId, reply: reply.trim() }); done() })
  note.on('action', (_ev, i) => { const c = (n.choices || [])[i]; if (c) toPage({ roomId: n.roomId, choice: c }); done() })
  note.on('close', done)
  note.show()
})

ipcMain.on('badge', (_e, count) => {
  app.dock?.setBadge(count > 0 ? String(count > 99 ? '99+' : count) : '')
})

function menu() {
  const tpl = [
    { role: 'appMenu' },
    { role: 'editMenu' },
    {
      label: 'View',
      submenu: [
        { role: 'reload' }, { role: 'forceReload' },
        { type: 'separator' },
        { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' },
        { type: 'separator' },
        { role: 'togglefullscreen' },
        { type: 'separator' },
        { role: 'toggleDevTools' },
      ],
    },
    {
      label: 'Donna',
      submenu: [
        { label: 'Ask Donna', accelerator: 'Alt+Space', registerAccelerator: false, click: askDonna },
        { label: 'Ask Donna (in Inbox)', accelerator: 'CmdOrCtrl+D', click: askDonna },
      ],
    },
    { role: 'windowMenu' },
  ]
  Menu.setApplicationMenu(Menu.buildFromTemplate(tpl))
}

app.whenReady().then(() => {
  app.setAppUserModelId('fit.simas.inbox.mac')
  permissions()
  menu()
  createWindow()
  // ⌥Space anywhere on the Mac: Inbox comes forward and Donna listens
  globalShortcut.register('Alt+Space', askDonna)
})

app.on('activate', show) // Dock icon clicked
app.on('before-quit', () => { quitting = true })
app.on('will-quit', () => globalShortcut.unregisterAll())
