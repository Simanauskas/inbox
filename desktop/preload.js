// What the Inbox web app sees as window.inboxDesktop (see app/src/desktop.js).
const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('inboxDesktop', {
  mac: true,
  notify: (n) => ipcRenderer.send('notify', n),
  setBadge: (count) => ipcRenderer.send('badge', Number(count) || 0),
  onAction: (fn) => {
    const h = (_e, data) => fn(data)
    ipcRenderer.on('action', h)
    return () => ipcRenderer.removeListener('action', h)
  },
})
