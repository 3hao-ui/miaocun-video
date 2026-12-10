const URL_RE = /https?:\/\/[A-Za-z0-9\-._~:/?#[\]@!$&'()*+,;=%]+/i

export function extractFirstUrl(text) {
  const raw = (text || '').trim()
  if (!raw) return { url: '', extracted: false }
  const match = raw.match(URL_RE)
  if (!match) return { url: raw, extracted: false }
  const cleaned = match[0].replace(/[.,;:!?，。；：！？]+$/, '')
  return { url: cleaned, extracted: cleaned !== raw }
}
