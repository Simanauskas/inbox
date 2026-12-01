// Text formatting, the way WhatsApp/Telegram write it: *bold*, _italic_, ~strike~,
// `code`, ```block```, "> quote", plus @mentions in groups. Sent as HTML so every bridge
// turns it into its app's formatting. Pure (tested); showing received HTML is in ui/Rich.jsx.
const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

// mentions: [{ name, userId }] chosen in the composer; returns null when there's nothing to format
export function markdownToHtml(text, mentions = []) {
  if (!text) return null
  const keep = []
  const hold = (html) => { keep.push(html); return `\u0000${keep.length - 1}\u0000` }
  let s = esc(text)
  s = s.replace(/```\n?([\s\S]+?)```/g, (_, c) => hold(`<pre><code>${c.replace(/\n$/, '')}</code></pre>`))
  s = s.replace(/`([^`\n]+)`/g, (_, c) => hold(`<code>${c}</code>`))
  for (const m of mentions) {
    const at = esc('@' + m.name)
    if (s.includes(at)) s = s.split(at).join(hold(`<a href="https://matrix.to/#/${encodeURIComponent(m.userId)}">${esc(m.name)}</a>`))
  }
  const wrap = (ch, tag) => {
    const c = ch.replace(/[*~]/g, '\\$&')
    s = s.replace(new RegExp(`(^|[\\s(])${c}(?=\\S)([^${c}\\n]*?\\S)${c}(?=$|[\\s.,!?:;)])`, 'g'), `$1<${tag}>$2</${tag}>`)
  }
  wrap('*', 'b'); wrap('_', 'i'); wrap('~', 's')
  // "> " lines become a quote
  s = s.split('\n').reduce((acc, line) => {
    const q = /^&gt; ?(.*)$/.exec(line)
    const last = acc[acc.length - 1]
    if (q && last?.q) last.lines.push(q[1])
    else acc.push(q ? { q: true, lines: [q[1]] } : { q: false, lines: [line] })
    return acc
  }, []).map((b) => (b.q ? `<blockquote>${b.lines.join('<br>')}</blockquote>` : b.lines[0])).join('<br>').replace(/<\/blockquote><br>/g, '</blockquote>')
  s = s.replace(/\u0000(\d+)\u0000/g, (_, i) => keep[+i])
  return s === esc(text).replace(/\n/g, '<br>') ? null : s
}

// "@Jo" being typed at the end of the text → "Jo" (for member suggestions), else null
export function mentionQuery(text, caret = text.length) {
  const m = /(^|\s)@([^\s@]{0,30})$/.exec(text.slice(0, caret))
  return m ? m[2] : null
}

// Words he corrected in a dictated message before sending: one word swapped for one similar
// word (a misheard name, a wrong ending) → [{ from, to }]. Rewording, added or dropped words
// teach nothing.
export function wordFixes(before, after) {
  const words = (t) => (t.match(/[\p{L}\p{N}][\p{L}\p{N}'’-]*/gu) || [])
  const a = words(before), b = words(after)
  // longest common subsequence (case-insensitive), then look at the gaps between matches
  const n = a.length, m = b.length
  const L = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0))
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) {
    L[i][j] = a[i] === b[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1])
  }
  const out = []
  let i = 0, j = 0, ga = [], gb = []
  const flush = () => {
    if (ga.length === 1 && gb.length === 1 && similar(ga[0], gb[0])) out.push({ from: ga[0], to: gb[0] })
    ga = []; gb = []
  }
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) { flush(); i++; j++ }
    else if (j < m && (i >= n || L[i][j + 1] >= L[i + 1][j])) gb.push(b[j++])
    else ga.push(a[i++])
  }
  flush()
  return out
}

// close enough to be the same word heard wrong (not a different word chosen)
function similar(x, y) {
  if (x === y || Math.min(x.length, y.length) < 3) return false
  x = x.toLowerCase(); y = y.toLowerCase()
  if (x === y) return true // only the capital letter: a name
  const d = Array.from({ length: x.length + 1 }, (_, i) => [i, ...new Array(y.length).fill(0)])
  for (let j = 1; j <= y.length; j++) d[0][j] = j
  for (let i = 1; i <= x.length; i++) for (let j = 1; j <= y.length; j++) {
    d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (x[i - 1] === y[j - 1] ? 0 : 1))
  }
  return d[x.length][y.length] / Math.max(x.length, y.length) <= 0.5
}
