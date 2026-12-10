export const TOKEN_KEY = 'mcv_token'

export function getStoredToken() {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function setStoredToken(tok) {
  if (tok) localStorage.setItem(TOKEN_KEY, tok)
  else localStorage.removeItem(TOKEN_KEY)
}

export function buildAuthHeaders(token, json = true) {
  const h = {}
  if (json) h['Content-Type'] = 'application/json'
  if (token) h['Authorization'] = `Bearer ${token}`
  return h
}

/**
 * 消费 fetch 返回的 SSE (text/event-stream) 响应，按事件帧解析并回调。
 */
export async function consumeSseStream(response, onEvent) {
  if (!response.body) throw new Error('浏览器不支持流式响应')
  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  const dispatchFrame = (frame) => {
    if (!frame.trim()) return
    let eventName = 'message'
    const dataLines = []
    for (const rawLine of frame.split(/\r?\n/)) {
      if (!rawLine || rawLine.startsWith(':')) continue
      if (rawLine.startsWith('event:')) {
        eventName = rawLine.slice(6).trim()
      } else if (rawLine.startsWith('data:')) {
        dataLines.push(rawLine.slice(5).trimStart())
      }
    }
    if (!dataLines.length) return
    const rawData = dataLines.join('\n')
    let payload = rawData
    try {
      payload = JSON.parse(rawData)
    } catch {
      /* keep raw string if not JSON */
    }
    onEvent(eventName, payload)
  }

  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const parts = buffer.split(/\r?\n\r?\n/)
    buffer = parts.pop() || ''
    for (const part of parts) {
      dispatchFrame(part)
    }
  }
  buffer += decoder.decode()
  if (buffer.trim()) {
    dispatchFrame(buffer)
  }
}
