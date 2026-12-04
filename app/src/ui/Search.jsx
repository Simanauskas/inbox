import React, { useState } from 'react'
import { go, back, jumpTo } from '../router.js'
import { stripReply } from '../people.js'
import { Avatar, NetBadge, TopBar, timeShort } from './common.jsx'

// scope: a person or group — search only their chats (from the 🔍 in a chat's header)
const lastSearch = new Map()

export default function Search({ ctx, scope }) {
  const { client, model } = ctx
  // the last search stays when you come back from a result, to try the next one
  const memo = lastSearch.get(scope?.key || '') || {}
  const [q, setQ] = useState(memo.q || '')
  const [results, setResultsState] = useState(memo.results || null)
  const setResults = (r) => { setResultsState(r); lastSearch.set(scope?.key || '', { q: q.trim(), results: r }) }
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)

  async function run(e) {
    e.preventDefault()
    if (!q.trim()) return
    setBusy(true)
    setErr(null)
    try { setResults(await client.search(q.trim(), scope ? scope.rooms : null)) } catch (er) { setErr(er.message) } finally { setBusy(false) }
  }

  const itemFor = (roomId) => model.items.find((i) => i.rooms.includes(roomId)) || model.connections.find((i) => i.rooms.includes(roomId))

  return (
    <div className="page search-page">
      <TopBar onBack={back} title={scope ? `Search in ${scope.name}` : 'Search messages'} />
      <form onSubmit={run} className="inbox-tools">
        <input className="search" autoFocus={!memo.results} placeholder={scope ? `Messages with ${scope.name.split(' ')[0]}` : 'Search all apps'} value={q} onChange={(e) => setQ(e.target.value)} enterKeyHint="search" />
      </form>
      <div className="scroll">
        {busy && <div className="empty"><div className="spinner" /></div>}
        {err && <p className="error">{err}</p>}
        {results && !busy && !results.length && <p className="empty">No messages found.</p>}
        <ul className="list">
          {(results || []).map(({ result: ev }) => {
            const item = itemFor(ev.room_id)
            if (!item) return null
            const net = model.info[ev.room_id]?.network
            return (
              <li key={ev.event_id}>
                <button className="row" onClick={() => { jumpTo({ key: item.key, roomId: ev.room_id, eventId: ev.event_id }); go('t', item.key) }}>
                  <Avatar client={client} mxc={item.avatarUrl} name={item.name} size={40} />
                  <div className="row-main">
                    <div className="row-top"><span className="row-name">{item.name}</span><span className="row-time">{timeShort(ev.origin_server_ts)}</span></div>
                    <div className="row-bottom"><NetBadge net={net} /><span className="row-preview">{ev.sender === client.userId ? 'You: ' : ''}{stripReply(ev.content?.body || '')}</span></div>
                  </div>
                </button>
              </li>
            )
          })}
        </ul>
      </div>
    </div>
  )
}
