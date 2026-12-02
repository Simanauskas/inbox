// Donna's "send my latest photo(s) to <person>": the gallery is only on the device, so the app attaches
// the photos itself (after he taps Send on her card, or says "taip" in voice mode) and sends them into
// that person's chat as an ordinary photo message. Uses the same native gallery access as the photo picker.
import React, { useEffect, useState } from 'react'
import { recentPhotos, exportPhotos } from './native.js'

async function latest(count) {
  const r = await recentPhotos(Math.max(12, count * 3))
  if (!r) throw new Error('Photos can only be sent from the iPhone or Mac app.')
  if (r.status === 'denied') throw new Error('Inbox may not see your photos: allow Photos for Inbox in Settings.')
  const items = r.items.filter((i) => !i.video).slice(0, count)
  if (!items.length) throw new Error('No photos found in your gallery.')
  return items
}

export async function sendLatestPhotos(client, { room, count = 1, caption = '' }) {
  if (!room) throw new Error('No chat to send the photo to.')
  const items = await latest(count)
  const files = await exportPhotos(items.map((i) => i.id))
  await client.sendFiles(room, files, caption)
}

// the photos that would go, small, on her card
export function LatestPhotos({ count = 1, className = '' }) {
  const [items, setItems] = useState(null)
  useEffect(() => {
    let on = true
    latest(count).then((x) => on && setItems(x)).catch(() => on && setItems([]))
    return () => { on = false }
  }, [count])
  if (!items?.length) return null
  return (
    <span className={`donna-photos ${className}`}>
      {items.map((i) => <img key={i.id} src={i.src} alt="" />)}
    </span>
  )
}
