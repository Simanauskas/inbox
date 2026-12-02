// The app's look (Settings → Look). Saved on this device; the styles are in themes.css,
// keyed by <html data-theme="...">. "default" is the original look and follows light/dark.
export const THEMES = [
  { id: 'default', name: 'Classic', desc: 'The original look, light or dark like your phone', dark: null,
    swatch: { bg: '#111214', surface: '#1b1c1f', accent: '#4c8dff', text: '#eceef1', font: '-apple-system, sans-serif', radius: 10 } },
  { id: 'terminal', name: 'Terminal', desc: 'Monospace, green on black', dark: true,
    swatch: { bg: '#0a0d0a', surface: '#0f140f', accent: '#5cf27a', text: '#c6d4c6', font: 'ui-monospace, Menlo, monospace', radius: 2 } },
  { id: 'brutalist', name: 'Brutalist', desc: 'Hard edges, thick lines, acid lime', dark: null,
    swatch: { bg: '#f2f0ea', surface: '#ffffff', accent: '#d4ff3a', text: '#111111', font: "'Helvetica Neue', Arial, sans-serif", radius: 0, border: '#111111' } },
  { id: 'editor', name: 'Editor', desc: 'Dense dark code-editor look, each chat edged in its app colour', dark: true,
    swatch: { bg: '#0e0f13', surface: '#17181f', accent: '#8b9cff', text: '#c9ccd6', font: '-apple-system, sans-serif', radius: 6 } },
]

const KEY = 'inbox.theme'

export function getTheme() {
  let id = 'default'
  try { id = localStorage.getItem(KEY) || 'default' } catch {}
  return THEMES.some((t) => t.id === id) ? id : 'default'
}

export function applyTheme(id = getTheme()) {
  const t = THEMES.find((x) => x.id === id) || THEMES[0]
  const root = document.documentElement
  if (t.id === 'default') delete root.dataset.theme
  else root.dataset.theme = t.id
  // the browser / Home Screen app's bar colour follows the theme's background
  requestAnimationFrame(() => {
    const bg = getComputedStyle(document.body).backgroundColor
    for (const m of document.querySelectorAll('meta[name="theme-color"]')) {
      if (!m.dataset.orig) m.dataset.orig = m.content
      m.content = t.id === 'default' ? m.dataset.orig : bg
    }
  })
}

export function setTheme(id) {
  try { localStorage.setItem(KEY, id) } catch {}
  applyTheme(id)
}
