import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import './styles.css'
import './themes.css'
import { isNative, initNative, markMacApp } from './native.js'
import { markDesktop } from './desktop.js'
import { applyTheme } from './theme.js'

applyTheme()

createRoot(document.getElementById('root')).render(<App />)
initNative()
markMacApp()
markDesktop()

if ('serviceWorker' in navigator && import.meta.env.PROD && !isNative) {
  navigator.serviceWorker.register('/sw.js').catch(() => {})
}
