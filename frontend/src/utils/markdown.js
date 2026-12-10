function escapeHtml(str) {
  return String(str)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')
}

function formatInline(escaped) {
  return escaped
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
}

/**
 * 轻量安全 Markdown 渲染器（先全量 HTML 转义防 XSS，再支持列表/加粗/行内代码/段落）。
 */
export function renderSafeMarkdown(text) {
  const safe = escapeHtml(text || '')
  const lines = safe.split(/\r?\n/)
  const html = []
  let inUl = false
  let inOl = false

  const closeLists = () => {
    if (inUl) {
      html.push('</ul>')
      inUl = false
    }
    if (inOl) {
      html.push('</ol>')
      inOl = false
    }
  }

  for (const raw of lines) {
    const line = raw.trim()
    if (!line) {
      closeLists()
      continue
    }
    const ulMatch = line.match(/^[-*]\s+(.*)$/)
    if (ulMatch) {
      if (inOl) {
        html.push('</ol>')
        inOl = false
      }
      if (!inUl) {
        html.push('<ul>')
        inUl = true
      }
      html.push(`<li>${formatInline(ulMatch[1])}</li>`)
      continue
    }
    const olMatch = line.match(/^\d+\.\s+(.*)$/)
    if (olMatch) {
      if (inUl) {
        html.push('</ul>')
        inUl = false
      }
      if (!inOl) {
        html.push('<ol>')
        inOl = true
      }
      html.push(`<li>${formatInline(olMatch[1])}</li>`)
      continue
    }
    closeLists()
    const hMatch = line.match(/^#{1,3}\s+(.*)$/)
    if (hMatch) {
      html.push(`<p><strong>${formatInline(hMatch[1])}</strong></p>`)
    } else {
      html.push(`<p>${formatInline(line)}</p>`)
    }
  }
  closeLists()
  return html.join('')
}
