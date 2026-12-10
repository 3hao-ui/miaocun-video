export function safeFilename(title, fallback = 'subtitle') {
  return (title || fallback).replace(/[\\/:*?"<>|]/g, '_').slice(0, 60)
}

export function timestampToSeconds(ts) {
  if (!ts) return 0
  const clean = String(ts).trim().replace(',', '.').split('.')[0]
  const parts = clean.split(':').map((n) => parseInt(n, 10) || 0)
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2]
  if (parts.length === 2) return parts[0] * 60 + parts[1]
  return parts[0] || 0
}

export function buildJumpUrl(videoUrl, seconds) {
  if (!videoUrl || seconds == null || Number.isNaN(seconds)) return null
  const sec = Math.max(0, Math.floor(seconds))
  try {
    const u = new URL(videoUrl)
    const host = u.hostname.toLowerCase()
    if (host.includes('bilibili.com') && u.pathname.includes('/video/')) {
      u.searchParams.set('t', String(sec))
      return u.toString()
    }
    if (host.includes('youtube.com') || host === 'youtu.be') {
      u.searchParams.set('t', `${sec}s`)
      return u.toString()
    }
  } catch {
    return null
  }
  return null
}

export function parseSrtCues(content) {
  if (!content) return []
  const out = []
  for (const block of content.split(/\r?\n\s*\r?\n/)) {
    const lines = block.split(/\r?\n/).filter((l) => l.trim())
    const tsIdx = lines.findIndex((l) => l.includes('-->'))
    if (tsIdx < 0) continue
    const [rawStart, rawEnd = ''] = lines[tsIdx].split('-->')
    const start = rawStart.trim().replace(',', '.')
    const end = rawEnd.trim().replace(',', '.')
    out.push({
      start,
      end,
      seconds: timestampToSeconds(start),
      text: lines.slice(tsIdx + 1).join(' '),
    })
  }
  return out
}

export function cuesToVtt(cues) {
  const lines = ['WEBVTT', '']
  for (const c of cues) {
    lines.push(`${c.start} --> ${c.end || c.start}`)
    lines.push(c.text)
    lines.push('')
  }
  return lines.join('\n')
}

export function cuesToTxt(cues) {
  return cues.map((c) => `[${c.start.replace(/\.\d+$/, '')}] ${c.text}`).join('\n') + '\n'
}

export function downloadTextFile(content, filename, mime = 'text/plain;charset=utf-8') {
  const blob = new Blob([content], { type: mime })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}
