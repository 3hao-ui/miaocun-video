<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { Transformer } from 'markmap-lib'
import { Markmap, loadCSS, loadJS } from 'markmap-view'
import { toPng } from 'html-to-image'
import { Viewer } from 'bytemd'
import gfm from '@bytemd/plugin-gfm'
import 'bytemd/dist/index.css'

const url = ref('')
const parsing = ref(false)
const info = ref(null)
const quality = ref('best')
const task = ref(null)
const errorMsg = ref('')
const activeTab = ref('summary')
let pollTimer = null

const statusText = {
  queued: '排队中…',
  downloading: '下载中',
  merging: '合并转码中…',
  done: '完成',
  error: '失败',
}

const selectedDirect = computed(() => {
  if (!info.value) return null
  if (quality.value === 'best') return info.value.direct[0] || null
  if (quality.value === 'audio') return null
  return info.value.direct.find((d) => String(d.height) === quality.value) || null
})

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

async function parse() {
  const link = url.value.trim()
  if (!link) return
  parsing.value = true
  errorMsg.value = ''
  info.value = null
  task.value = null
  summary.value = null
  summaryTask.value = null
  summaryError.value = ''
  stopSummaryPolling()
  destroySummaryMarkdown()
  subtitle.value = null
  subtitleTask.value = null
  subtitleError.value = ''
  showSubtitleReader.value = false
  stopSubtitlePolling()
  mindmap.value = null
  mindmapTask.value = null
  mindmapError.value = ''
  mindmapFullscreen.value = false
  stopMindmapPolling()
  chatMessages.value = []
  chatInput.value = ''
  chatError.value = ''
  activeTab.value = 'summary'
  if (mm) {
    mm.destroy()
    mm = null
  }
  stopPolling()
  try {
    const res = await fetch('/api/parse', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: link }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '解析失败')
    info.value = data
    quality.value = data.qualities[0]?.key || 'best'
    if (data.has_subtitle && !summaryLock.value) startSummarize()
  } catch (err) {
    errorMsg.value = err.message
  } finally {
    parsing.value = false
  }
}

async function startDownload() {
  if (!info.value) return
  errorMsg.value = ''
  try {
    const res = await fetch('/api/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: url.value.trim(), quality: quality.value }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '创建任务失败')
    task.value = { id: data.task_id, status: 'queued', percent: 0 }
    stopPolling()
    pollTimer = setInterval(pollTask, 800)
  } catch (err) {
    errorMsg.value = err.message
  }
}

async function pollTask() {
  if (!task.value) return stopPolling()
  try {
    const res = await fetch(`/api/tasks/${task.value.id}`)
    if (!res.ok) return stopPolling()
    task.value = await res.json()
    if (task.value.status === 'done' || task.value.status === 'error') stopPolling()
  } catch {
    /* transient network hiccup, keep polling */
  }
}

function saveFile() {
  if (!task.value) return
  window.location.href = `/api/file/${task.value.id}`
}

function openDirect() {
  if (selectedDirect.value) window.open(selectedDirect.value.url, '_blank')
}

// ---- AI 智能总结 ----
const summaryTask = ref(null)
const summary = ref(null)
const summaryError = ref('')
const copied = ref(false)
const copyFailed = ref(false)
let summaryTimer = null

const summaryStatusText = {
  queued: '排队中…',
  summarizing: 'AI 正在阅读字幕并生成总结…',
}

const summaryLoading = computed(
  () => !!summaryTask.value && summaryTask.value.status !== 'done' && summaryTask.value.status !== 'error'
)

function stopSummaryPolling() {
  if (summaryTimer) {
    clearInterval(summaryTimer)
    summaryTimer = null
  }
}

async function startSummarize() {
  if (!info.value) return
  if (!loggedIn.value) {
    openAuth('login')
    return
  }
  if (summaryLock.value === 'quota') {
    await loadMe()
    return
  }
  summaryError.value = ''
  summary.value = null
  destroySummaryMarkdown()
  copied.value = false
  copyFailed.value = false
  try {
    const res = await fetch('/api/summarize', {
      method: 'POST',
      headers: authHeaders(),
      body: JSON.stringify({ url: url.value.trim(), title: info.value.title }),
    })
    const data = await res.json()
    if (res.status === 401) {
      setToken('')
      me.value = null
      openAuth('login')
      throw new Error(data.detail || '请先登录')
    }
    if (res.status === 429) {
      await loadMe() // 刷新额度 → summaryLock 变为 'quota'，面板显示开通 VIP 引导
      return
    }
    if (!res.ok) throw new Error(data.detail || '创建总结任务失败')
    if (data.remaining !== undefined && me.value) me.value.summary_remaining = data.remaining
    summaryTask.value = { id: data.task_id, status: 'queued' }
    stopSummaryPolling()
    summaryTimer = setInterval(pollSummaryTask, 800)
  } catch (err) {
    summaryTask.value = null
    summaryError.value = err.message
  }
}

async function pollSummaryTask() {
  if (!summaryTask.value) return stopSummaryPolling()
  try {
    const res = await fetch(`/api/tasks/${summaryTask.value.id}`)
    if (!res.ok) return stopSummaryPolling()
    const data = await res.json()
    summaryTask.value = data
    if (data.status === 'done') {
      summary.value = data.summary
      stopSummaryPolling()
      await nextTick()
      renderSummaryMarkdown()
    } else if (data.status === 'error') {
      summaryError.value = data.error
      stopSummaryPolling()
    }
  } catch {
    /* transient network hiccup, keep polling */
  }
}

const summaryMarkdown = computed(() => {
  const s = summary.value
  if (!s) return ''
  let md = `# ${info.value?.title || '视频总结'}\n\n## 摘要\n${(s.summary || []).join('\n\n')}`
  if (s.highlights?.length) md += `\n\n## 亮点\n${s.highlights.map((h) => `- ${h}`).join('\n')}`
  if (s.tags?.length) md += `\n\n${s.tags.map((t) => `#${t}`).join(' ')}`
  if (s.chapters?.length)
    md += `\n\n## 章节时间线\n${s.chapters.map((c) => `- [${c.start}] ${c.title}：${c.summary}`).join('\n')}`
  if (s.terms?.length) md += `\n\n## 术语解释\n${s.terms.map((t) => `- ${t.term}：${t.definition}`).join('\n')}`
  return md
})

const mdViewerEl = ref(null)
let mdViewer = null

function renderSummaryMarkdown() {
  if (!mdViewerEl.value) return
  if (mdViewer) mdViewer.$destroy()
  mdViewer = new Viewer({
    target: mdViewerEl.value,
    props: { value: summaryMarkdown.value, plugins: [gfm()] },
  })
}

function destroySummaryMarkdown() {
  if (mdViewer) {
    mdViewer.$destroy()
    mdViewer = null
  }
}

async function copySummary() {
  const text = summaryMarkdown.value
  let ok = false
  try {
    await navigator.clipboard.writeText(text)
    ok = true
  } catch {
    /* 权限不可用时走兜底 */
  }
  if (!ok) {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    try {
      ok = document.execCommand('copy')
    } catch {
      /* 复制失败，静默 */
    }
    ta.remove()
  }
  if (ok) {
    copied.value = true
    setTimeout(() => (copied.value = false), 1500)
  } else {
    copyFailed.value = true
    setTimeout(() => (copyFailed.value = false), 1500)
  }
}

// ---- 字幕下载 + 在线阅读（第一批 A）----
const subtitleTask = ref(null)
const subtitle = ref(null)
const subtitleError = ref('')
const showSubtitleReader = ref(false)
let subtitleTimer = null

const subtitleLoading = computed(
  () => !!subtitleTask.value && subtitleTask.value.status !== 'done' && subtitleTask.value.status !== 'error'
)

function stopSubtitlePolling() {
  if (subtitleTimer) {
    clearInterval(subtitleTimer)
    subtitleTimer = null
  }
}

async function startSubtitle() {
  if (!info.value) return
  subtitleError.value = ''
  subtitle.value = null
  showSubtitleReader.value = false
  try {
    const res = await fetch('/api/subtitle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: url.value.trim() }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '创建字幕任务失败')
    subtitleTask.value = { id: data.task_id, status: 'queued' }
    stopSubtitlePolling()
    subtitleTimer = setInterval(pollSubtitleTask, 800)
  } catch (err) {
    subtitleTask.value = null
    subtitleError.value = err.message
  }
}

async function pollSubtitleTask() {
  if (!subtitleTask.value) return stopSubtitlePolling()
  try {
    const res = await fetch(`/api/tasks/${subtitleTask.value.id}`)
    if (!res.ok) return stopSubtitlePolling()
    const data = await res.json()
    subtitleTask.value = data
    if (data.status === 'done') {
      subtitle.value = data.subtitle
      showSubtitleReader.value = true
      stopSubtitlePolling()
    } else if (data.status === 'error') {
      subtitleError.value = data.error
      stopSubtitlePolling()
    }
  } catch {
    /* transient network hiccup, keep polling */
  }
}

const subtitleCues = computed(() => {
  const content = subtitle.value?.content
  if (!content) return []
  const out = []
  for (const block of content.split(/\n\s*\n/)) {
    const lines = block.split('\n').filter((l) => l.trim())
    const tsIdx = lines.findIndex((l) => l.includes('-->'))
    if (tsIdx < 0) continue
    const start = lines[tsIdx].split('-->')[0].trim().replace(',', '.')
    out.push({ start, text: lines.slice(tsIdx + 1).join(' ') })
  }
  return out
})

function safeName(fallback) {
  return (info.value?.title || fallback).replace(/[\\/:*?"<>|]/g, '_').slice(0, 60)
}

function downloadSubtitle() {
  if (!subtitle.value) return
  const blob = new Blob([subtitle.value.content], { type: 'text/plain;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `${safeName('subtitle')}.srt`
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}

// ---- 思维导图（第一批 C）----
const mindmapTask = ref(null)
const mindmap = ref(null)
const mindmapError = ref('')
const mindmapFullscreen = ref(false)
const exportingPng = ref(false)
const mindmapSvg = ref(null)
let mindmapTimer = null
let mm = null
let transformer = null

const mindmapLoading = computed(
  () => !!mindmapTask.value && mindmapTask.value.status !== 'done' && mindmapTask.value.status !== 'error'
)

function stopMindmapPolling() {
  if (mindmapTimer) {
    clearInterval(mindmapTimer)
    mindmapTimer = null
  }
}

async function startMindmap() {
  if (!info.value) return
  mindmapError.value = ''
  mindmap.value = null
  try {
    const res = await fetch('/api/mindmap', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: url.value.trim(), title: info.value.title }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '创建思维导图任务失败')
    mindmapTask.value = { id: data.task_id, status: 'queued' }
    stopMindmapPolling()
    mindmapTimer = setInterval(pollMindmapTask, 800)
  } catch (err) {
    mindmapTask.value = null
    mindmapError.value = err.message
  }
}

async function pollMindmapTask() {
  if (!mindmapTask.value) return stopMindmapPolling()
  try {
    const res = await fetch(`/api/tasks/${mindmapTask.value.id}`)
    if (!res.ok) return stopMindmapPolling()
    const data = await res.json()
    mindmapTask.value = data
    if (data.status === 'done') {
      mindmap.value = data.mindmap
      stopMindmapPolling()
      if (activeTab.value === 'mindmap') {
        await nextTick()
        renderMindmap()
      }
    } else if (data.status === 'error') {
      mindmapError.value = data.error
      stopMindmapPolling()
    }
  } catch {
    /* transient network hiccup, keep polling */
  }
}

function renderMindmap() {
  if (!mindmap.value || !mindmapSvg.value) return
  if (!transformer) transformer = new Transformer()
  const { root, features } = transformer.transform(mindmap.value.markdown)
  const { styles, scripts } = transformer.getUsedAssets(features)
  if (styles) loadCSS(styles)
  if (!mm) {
    mm = Markmap.create(
      mindmapSvg.value,
      { autoFit: true, duration: 0, maxWidth: 300, initialExpandLevel: -1, spacingVertical: 8, paddingX: 12 },
      root
    )
  } else {
    mm.setData(root)
    mm.fit()
  }
  if (scripts) loadJS(scripts, { getMarkmap: () => ({ Transformer, Markmap, loadCSS, loadJS }) })
}

function toggleMindmapFullscreen() {
  mindmapFullscreen.value = !mindmapFullscreen.value
  nextTick(() => {
    if (mm) mm.fit()
  })
}

function switchTab(key) {
  activeTab.value = key
  if (key !== 'mindmap') return
  nextTick(() => {
    if (!mindmap.value) return
    if (mm) mm.fit()
    else renderMindmap()
  })
}

function exportTimeout(ms = 20000) {
  return new Promise((_, reject) => setTimeout(() => reject(new Error('导出超时，请点击重试')), ms))
}

async function exportMindmapPng() {
  if (!mindmapSvg.value) return
  exportingPng.value = true
  mindmapError.value = ''
  try {
    // 先 fit 复位到"整图适配"并等过渡结束，避免只截到用户缩放/平移后的局部
    if (mm) mm.fit()
    await new Promise((r) => setTimeout(r, 350))
    const dataUrl = await Promise.race([
      toPng(mindmapSvg.value, { pixelRatio: 3, backgroundColor: '#ffffff', skipFonts: true }),
      exportTimeout(),
    ])
    const a = document.createElement('a')
    a.href = dataUrl
    a.download = `${safeName('mindmap')}-思维导图.png`
    document.body.appendChild(a)
    a.click()
    a.remove()
  } catch (err) {
    mindmapError.value = `导出图片失败：${err?.message || err}`
  } finally {
    exportingPng.value = false
  }
}

// ---- 批量下载队列（第一批 B：纯前端复用既有 /api/download 与 /api/tasks）----
const batchOpen = ref(false)
const batchText = ref('')
const batchQuality = ref('best')
const batchItems = ref([])
let batchTimer = null

function stopBatchPolling() {
  if (batchTimer) {
    clearInterval(batchTimer)
    batchTimer = null
  }
}

async function addBatch() {
  const links = batchText.value.split('\n').map((s) => s.trim()).filter(Boolean)
  if (!links.length) return
  for (const link of links) {
    try {
      const res = await fetch('/api/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: link, quality: batchQuality.value }),
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail || '创建任务失败')
      batchItems.value.push({
        id: data.task_id, url: link, quality: batchQuality.value,
        status: 'queued', percent: 0, speed: null, eta: null, filename: null, size: null, error: null,
      })
    } catch (err) {
      batchItems.value.push({
        id: null, url: link, quality: batchQuality.value,
        status: 'error', percent: 0, error: err.message,
      })
    }
  }
  batchText.value = ''
  if (!batchTimer) batchTimer = setInterval(pollBatch, 1000)
}

async function pollBatch() {
  const active = batchItems.value.filter((it) => it.id && it.status !== 'done' && it.status !== 'error')
  if (!active.length) return stopBatchPolling()
  await Promise.all(
    active.map(async (it) => {
      try {
        const res = await fetch(`/api/tasks/${it.id}`)
        if (!res.ok) return
        const t = await res.json()
        Object.assign(it, {
          status: t.status, percent: t.percent, speed: t.speed, eta: t.eta,
          filename: t.filename, size: t.size, error: t.error,
        })
      } catch {
        /* keep polling */
      }
    })
  )
}

function saveBatchFile(item) {
  if (item?.id) window.location.href = `/api/file/${item.id}`
}

function clearBatchDone() {
  batchItems.value = batchItems.value.filter((it) => it.status !== 'done' && it.status !== 'error')
}

// ---- AI 对话追问（迭代六：VIP 权益，账号门控；兑换码已下线）----
const chatMessages = ref([])
const chatInput = ref('')
const chatLoading = ref(false)
const chatError = ref('')

async function sendChat() {
  const q = chatInput.value.trim()
  if (!q || !info.value || chatLoading.value) return
  if (!isVip.value) {
    openAuth('login')
    return
  }
  chatInput.value = ''
  chatError.value = ''
  chatMessages.value.push({ role: 'user', content: q })
  chatLoading.value = true
  try {
    const res = await fetch('/api/chat', {
      method: 'POST',
      headers: authHeaders(),
      body: JSON.stringify({
        url: url.value.trim(),
        title: info.value.title,
        messages: chatMessages.value.map((m) => ({ role: m.role, content: m.content })),
      }),
    })
    const data = await res.json()
    if (!res.ok) {
      if (res.status === 401) {
        setToken('')
        me.value = null
        openAuth('login')
      }
      throw new Error(data.detail || '对话失败')
    }
    chatMessages.value.push({ role: 'assistant', content: data.reply })
  } catch (err) {
    chatError.value = err.message
  } finally {
    chatLoading.value = false
  }
}

function clearChat() {
  chatMessages.value = []
  chatError.value = ''
}

// ---- 迭代四：运营者 Cookies 上传页（仅 localhost 可见）----
const isLocalhost = ['localhost', '127.0.0.1', '::1', '[::1]'].includes(location.hostname)
const opsOpen = ref(false)
const cookieStatus = ref(null)
const cookieStatusLoading = ref(false)
const cookiePaste = ref('')
const cookieBusy = ref(false)
const cookieMsg = ref('')
const cookieError = ref('')
const cookieFileInput = ref(null)
const verifyUrl = ref('https://www.bilibili.com/video/BV1mAAmzqEfP')
const verifyBusy = ref(false)
const verifyResult = ref(null)
const verifyError = ref('')

async function loadCookieStatus() {
  cookieStatusLoading.value = true
  try {
    const res = await fetch('/api/cookies/status')
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '读取状态失败')
    cookieStatus.value = data
  } catch (err) {
    cookieError.value = err.message
  } finally {
    cookieStatusLoading.value = false
  }
}

function openOps() {
  opsOpen.value = true
  cookieMsg.value = ''
  cookieError.value = ''
  verifyResult.value = null
  verifyError.value = ''
  loadCookieStatus()
}

function closeOps() {
  opsOpen.value = false
}

function onCookieFilePick(e) {
  const file = e.target.files && e.target.files[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    cookiePaste.value = String(reader.result || '')
    cookieMsg.value = ''
    cookieError.value = ''
  }
  reader.onerror = () => {
    cookieError.value = '读取文件失败'
  }
  reader.readAsText(file)
}

async function uploadCookies() {
  const content = cookiePaste.value
  if (!content.trim()) {
    cookieError.value = '请先选择 cookies.txt 文件或粘贴内容'
    return
  }
  cookieBusy.value = true
  cookieMsg.value = ''
  cookieError.value = ''
  try {
    const res = await fetch('/api/cookies/upload', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '上传失败')
    cookieStatus.value = data
    cookieMsg.value = `已保存 ${data.count} 条 cookie（域名：${data.domains.join('、') || '无'}）`
    cookiePaste.value = ''
    if (cookieFileInput.value) cookieFileInput.value.value = ''
  } catch (err) {
    cookieError.value = err.message
  } finally {
    cookieBusy.value = false
  }
}

async function clearCookies() {
  if (!confirm('确定清除当前 cookies.txt？清除后 B站 AI 字幕将无法解锁，直到重新上传。')) return
  cookieBusy.value = true
  cookieMsg.value = ''
  cookieError.value = ''
  try {
    const res = await fetch('/api/cookies/clear', { method: 'POST' })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '清除失败')
    cookieStatus.value = data
    cookieMsg.value = '已清除 cookies.txt'
    cookiePaste.value = ''
    if (cookieFileInput.value) cookieFileInput.value.value = ''
  } catch (err) {
    cookieError.value = err.message
  } finally {
    cookieBusy.value = false
  }
}

async function verifyCookies() {
  const u = verifyUrl.value.trim()
  if (!u) {
    verifyError.value = '请输入要验证的视频链接'
    return
  }
  verifyBusy.value = true
  verifyResult.value = null
  verifyError.value = ''
  try {
    const res = await fetch('/api/cookies/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: u }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '验证失败')
    verifyResult.value = data
  } catch (err) {
    verifyError.value = err.message
  } finally {
    verifyBusy.value = false
  }
}

// ---- 账号 / VIP / 支付（迭代六：真实 JWT 账号 + Stripe 一次性支付）----
const TOKEN_KEY = 'mcv_token'
const authToken = ref(localStorage.getItem(TOKEN_KEY) || '')
const me = ref(null) // {logged_in, user, vip, summary_remaining, free_summary_per_day}
const accountMenu = ref(false)
const authModal = ref(false)
const authMode = ref('login') // 'login' | 'register'
const authEmail = ref('')
const authPassword = ref('')
const authError = ref('')
const authBusy = ref(false)
const paying = ref(false)
const showVipBanner = ref(false) // 仅支付回跳后短暂展示，非常驻
const toast = ref('')
let toastTimer = null

const trySamples = [
  { label: 'Bilibili', url: 'https://www.bilibili.com/video/BV1mAAmzqEfP' },
  { label: '通用 MP4', url: 'https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4' },
]

const loggedIn = computed(() => !!me.value && me.value.logged_in)
const isVip = computed(() => !!me.value && me.value.vip)
const accountEmail = computed(() => (me.value && me.value.user && me.value.user.email) || '')
const accountInitial = computed(() => (accountEmail.value[0] || 'U').toUpperCase())
const summaryRemaining = computed(() => (me.value ? me.value.summary_remaining : null))
const freePerDay = computed(() => (me.value ? me.value.free_summary_per_day : 3))
const vipUntilText = computed(() => {
  const exp = me.value && me.value.user && me.value.user.vip_expires_at
  if (!exp) return ''
  const d = new Date(exp * 1000)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
})
// AI 总结锁定原因：null=可用，'login'=未登录，'quota'=今日免费额度用尽
const summaryLock = computed(() => {
  if (!loggedIn.value) return 'login'
  if (!isVip.value && summaryRemaining.value === 0) return 'quota'
  return null
})

function showToast(msg) {
  toast.value = msg
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    toast.value = ''
  }, 2600)
}

function scrollTo(id) {
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' })
}

function setToken(tok) {
  authToken.value = tok || ''
  if (tok) localStorage.setItem(TOKEN_KEY, tok)
  else localStorage.removeItem(TOKEN_KEY)
}

function authHeaders(json = true) {
  const h = {}
  if (json) h['Content-Type'] = 'application/json'
  if (authToken.value) h['Authorization'] = `Bearer ${authToken.value}`
  return h
}

async function loadMe() {
  if (!authToken.value) {
    me.value = null
    return
  }
  try {
    const res = await fetch('/api/me', { headers: authHeaders(false) })
    if (res.status === 401) {
      setToken('')
      me.value = null
      return
    }
    const data = await res.json()
    me.value = data.logged_in ? data : null
    if (!data.logged_in) setToken('')
  } catch {
    /* 网络抖动，保持现状 */
  }
}

function openAuth(mode = 'login') {
  authMode.value = mode
  authError.value = ''
  authPassword.value = ''
  authModal.value = true
}

function closeAuth() {
  authModal.value = false
}

function switchAuthMode(mode) {
  authMode.value = mode
  authError.value = ''
}

async function submitAuth() {
  const email = authEmail.value.trim()
  const password = authPassword.value
  if (!email || !password) {
    authError.value = '请输入邮箱和密码'
    return
  }
  authBusy.value = true
  authError.value = ''
  try {
    const res = await fetch(authMode.value === 'register' ? '/api/register' : '/api/login', {
      method: 'POST',
      headers: authHeaders(),
      body: JSON.stringify({ email, password }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || (authMode.value === 'register' ? '注册失败' : '登录失败'))
    setToken(data.token)
    authModal.value = false
    authPassword.value = ''
    showToast(authMode.value === 'register' ? '注册成功，已自动登录' : '登录成功')
    await loadMe()
  } catch (err) {
    authError.value = err.message
  } finally {
    authBusy.value = false
  }
}

function logout() {
  setToken('')
  me.value = null
  accountMenu.value = false
  showToast('已退出登录')
}

async function buyVip() {
  accountMenu.value = false
  if (!loggedIn.value) {
    openAuth('login')
    showToast('请先登录后再开通 VIP')
    return
  }
  paying.value = true
  try {
    const res = await fetch('/api/checkout', { method: 'POST', headers: authHeaders(false) })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '创建支付会话失败')
    window.location.href = data.url // 跳转 Stripe 托管支付页
  } catch (err) {
    showToast(err.message)
    paying.value = false
  }
}

function cleanPaymentQuery() {
  const u = new URL(location.href)
  u.searchParams.delete('vip_success')
  u.searchParams.delete('vip_canceled')
  history.replaceState({}, '', u)
}

onMounted(async () => {
  await loadMe()
  const params = new URLSearchParams(location.search)
  if (params.get('vip_success')) {
    // webhook 可能略延迟，轮询 /api/me 直到 VIP 生效（最多 ~15s）
    for (let i = 0; i < 10 && !isVip.value; i++) {
      await loadMe()
      if (isVip.value) break
      await new Promise((r) => setTimeout(r, 1500))
    }
    showToast(isVip.value ? 'VIP 开通成功，已激活全部高级功能！' : '支付已完成，VIP 状态同步中，请稍后刷新页面')
    if (isVip.value) {
      showVipBanner.value = true
      setTimeout(() => (showVipBanner.value = false), 6000) // 短暂祝贺后自动收起，避免常驻遮挡
    }
    cleanPaymentQuery()
  } else if (params.get('vip_canceled')) {
    showToast('已取消支付')
    cleanPaymentQuery()
  }
})

onUnmounted(() => {
  stopPolling()
  stopSummaryPolling()
  destroySummaryMarkdown()
  stopSubtitlePolling()
  stopMindmapPolling()
  stopBatchPolling()
  if (mm) {
    mm.destroy()
    mm = null
  }
})
</script>

<template>
  <header class="navbar">
    <div class="nav-left">
      <span class="nav-logo">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 3v12" /><path d="m7 10 5 5 5-5" /><path d="M4 21h16" />
        </svg>
      </span>
      <span class="nav-name">秒存视频</span>
      <span class="nav-tag">万能视频下载</span>
    </div>
    <nav class="nav-links">
      <a href="#features" @click.prevent="scrollTo('features')">功能特性</a>
      <a href="#tutorial" @click.prevent="scrollTo('tutorial')">使用教程</a>
      <a href="#pricing" @click.prevent="scrollTo('pricing')">套餐价格</a>
    </nav>
    <div class="nav-right">
      <button v-if="isLocalhost" class="ops-gear" @click="openOps" title="运营者工具（仅本机可见）" aria-label="运营者工具">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="3" />
          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
        </svg>
      </button>
      <button class="vip-pill" @click="scrollTo('pricing')">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 2 2.9 6.3 6.9.8-5.1 4.7 1.4 6.8L12 17.2 5.9 20.6l1.4-6.8L2.2 9.1l6.9-.8z" /></svg>
        <span class="vip-text">开通 VIP</span>
      </button>
      <div class="account">
        <template v-if="!loggedIn">
          <button class="nav-login" @click="openAuth('login')">登录</button>
          <button class="nav-register" @click="openAuth('register')">免费注册</button>
        </template>
        <template v-else>
          <button class="avatar" @click="accountMenu = !accountMenu">{{ accountInitial }}</button>
          <div v-if="accountMenu" class="account-menu">
            <div class="account-email">{{ accountEmail }}</div>
            <div v-if="isVip" class="account-vip">VIP 会员 · 到期 {{ vipUntilText }}</div>
            <div v-else class="account-vip">免费用户 · 今日 AI 总结剩余 {{ summaryRemaining }} 次</div>
            <button v-if="!isVip" class="account-upgrade" @click="buyVip">开通 VIP · 无限 AI 总结</button>
            <button class="account-logout" @click="logout">退出登录</button>
          </div>
        </template>
      </div>
    </div>
  </header>

  <main class="main">
    <section class="hero">
      <div v-if="showVipBanner" class="vip-banner">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /><path d="m8.5 12.5 2.5 2.5 5-5.5" /></svg>
        VIP 开通成功！已为你激活全部高级功能
      </div>
      <div class="hero-platform"><span class="dot"></span>支持 1800+ 平台，永久免费使用</div>
      <h1>全网视频，<span class="accent">一键秒存</span></h1>
      <p>粘贴链接，自动识别 B站 / YouTube / 抖音 / 微博 / 推特 等 1000+ 平台，高清无水印保存到本地，还能 AI 总结视频内容</p>
      <form class="parse-form" @submit.prevent="parse">
        <span class="parse-icon">
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7" /><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7" /></svg>
        </span>
        <input v-model="url" placeholder="https://www.bilibili.com/video/BV… 粘贴视频链接" />
        <button class="parse-btn" type="submit" :disabled="parsing">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7" /><path d="m21 21-4.3-4.3" /></svg>
          {{ parsing ? '解析中…' : '解析视频' }}
        </button>
      </form>
      <div class="hero-try">
        <span>试试：</span>
        <button v-for="s in trySamples" :key="s.label" type="button" @click="url = s.url">{{ s.label }}</button>
      </div>
      <div v-if="errorMsg" class="error-tip">{{ errorMsg }}</div>
      <div class="hero-batch">
        <button class="btn btn-ghost" type="button" @click="batchOpen = !batchOpen">
          {{ batchOpen ? '收起批量下载' : '批量下载多个视频' }}
        </button>
      </div>
    </section>

    <section v-if="batchOpen" class="card batch">
      <div class="section-label">批量下载 · 每行一个视频链接</div>
      <textarea
        v-model="batchText"
        class="batch-input"
        rows="5"
        placeholder="https://www.bilibili.com/video/BV…&#10;https://www.bilibili.com/video/BV…&#10;（每行一个，抖音暂不支持批量）"
      ></textarea>
      <div class="batch-controls">
        <select v-model="batchQuality" class="batch-select">
          <option value="best">最高画质</option>
          <option value="1080">1080P</option>
          <option value="720">720P</option>
          <option value="audio">仅音频 MP3</option>
        </select>
        <button class="btn btn-primary" :disabled="!batchText.trim()" @click="addBatch">加入下载队列</button>
        <button v-if="batchItems.length" class="btn btn-ghost" @click="clearBatchDone">清除已完成</button>
      </div>
      <div v-if="batchItems.length" class="batch-list">
        <div v-for="(it, i) in batchItems" :key="i" class="batch-item">
          <div class="batch-item-top">
            <span class="batch-url" :title="it.url">{{ it.filename || it.url }}</span>
            <span class="batch-status" :class="{ ok: it.status === 'done', fail: it.status === 'error' }">
              {{ statusText[it.status] || it.status }}
            </span>
          </div>
          <div class="progress-bar">
            <div class="progress-fill" :style="{ width: (it.status === 'done' ? 100 : it.percent || 0) + '%' }"></div>
          </div>
          <div class="batch-item-bottom">
            <span v-if="it.status === 'downloading'">{{ it.percent }}% · {{ it.speed || '' }} · 剩余 {{ it.eta || '…' }}</span>
            <span v-else-if="it.status === 'error'" class="fail">{{ it.error }}</span>
            <span v-else-if="it.status === 'done'">文件大小 {{ it.size }}</span>
            <span v-else>{{ statusText[it.status] || it.status }}</span>
            <button v-if="it.status === 'done'" class="btn btn-primary batch-save" @click="saveBatchFile(it)">保存文件</button>
          </div>
        </div>
      </div>
    </section>

    <section v-if="info" class="workspace">
      <aside class="card result">
        <img v-if="info.thumbnail" referrerpolicy="no-referrer" class="result-thumb" :src="info.thumbnail" alt="封面" />
        <div class="result-body">
          <h2 class="result-title">{{ info.title }}</h2>
          <div class="result-meta">
            <span v-if="info.uploader">#{{ info.uploader }}</span>
            <span v-if="info.duration">#{{ info.duration }}</span>
            <span v-if="info.platform">#{{ info.platform }}</span>
          </div>
          <div class="section-label">选择清晰度</div>
          <div class="chips">
            <button
              v-for="q in info.qualities"
              :key="q.key"
              class="chip"
              :class="{ active: quality === q.key }"
              @click="quality = q.key"
            >
              {{ q.label }}<small v-if="q.size">{{ q.size }}</small>
            </button>
          </div>
          <div class="actions">
            <button class="btn btn-primary" :disabled="!!task && task.status !== 'done' && task.status !== 'error'" @click="startDownload">
              下载到本地
            </button>
            <button class="btn btn-ghost" :disabled="!selectedDirect || selectedDirect.needs_headers" :title="!selectedDirect ? '该清晰度需服务端合并，仅支持代理下载' : (selectedDirect.needs_headers ? '该平台直链有防盗链校验，浏览器无法直接打开，请使用下载到本地' : '浏览器直接打开直链')" @click="openDirect">
              直链打开
            </button>
          </div>
          <div v-if="task" class="progress-wrap">
            <div class="progress-bar">
              <div class="progress-fill" :style="{ width: (task.status === 'done' ? 100 : task.percent || 0) + '%' }"></div>
            </div>
            <div class="progress-text">
              <span :class="{ ok: task.status === 'done', fail: task.status === 'error' }">
                {{ task.status === 'error' ? task.error : statusText[task.status] || task.status }}
              </span>
              <span v-if="task.status === 'downloading'">{{ task.percent }}% · {{ task.speed || '' }} · 剩余 {{ task.eta || '…' }}</span>
              <span v-else-if="task.status === 'done'">文件大小 {{ task.size }}</span>
            </div>
            <div v-if="task.status === 'done'" class="actions">
              <button class="btn btn-primary" @click="saveFile">保存文件到设备</button>
            </div>
          </div>
        </div>
      </aside>

      <div class="card panel">
        <div class="panel-head">
          <div class="panel-tabs">
            <button class="panel-tab" :class="{ active: activeTab === 'summary' }" @click="switchTab('summary')">AI 总结</button>
            <button class="panel-tab" :class="{ active: activeTab === 'subtitle' }" @click="switchTab('subtitle')">字幕转录</button>
            <button class="panel-tab" :class="{ active: activeTab === 'mindmap' }" @click="switchTab('mindmap')">思维导图</button>
            <button class="panel-tab" :class="{ active: activeTab === 'chat' }" @click="switchTab('chat')">AI 对话</button>
          </div>
          <button class="btn btn-ai panel-resummarize" :disabled="summaryLoading" title="提取视频字幕，AI 生成摘要、要点、章节时间线与术语解释" @click="startSummarize">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 1.9 5.7 5.6 1.9-5.6 1.9L12 18.1l-1.9-5.6L4.5 10.6l5.6-1.9L12 3z" /><path d="m19 15.5.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9.9-2.1z" /></svg>
            {{ summaryLoading ? '总结中…' : summary || summaryTask ? '重新总结' : 'AI 总结' }}
          </button>
        </div>
        <div class="panel-body">
          <div v-show="activeTab === 'summary'" class="tab-pane">
            <template v-if="summaryLoading">
              <div class="summary-loading">
                <span class="spinner"></span>
                {{ summaryStatusText[summaryTask.status] || summaryTask.status }}
                <small>首次生成约 10~60 秒，长视频会久一些；同一视频 1 小时内再次总结秒出</small>
              </div>
            </template>
            <div v-else-if="summaryError && !summary" class="error-tip summary-error">{{ summaryError }}</div>
            <template v-else-if="summary">
              <div class="summary-head">
                <h2>AI 智能总结</h2>
                <span v-if="summary.lang" class="summary-lang">#字幕语言 {{ summary.lang }}</span>
                <button class="btn btn-ghost summary-copy" @click="copySummary">{{ copied ? '已复制' : copyFailed ? '复制失败' : '复制 Markdown' }}</button>
              </div>
              <div ref="mdViewerEl" class="md-viewer"></div>
            </template>
            <div v-else-if="summaryLock" class="tab-empty summary-lock">
              <template v-if="summaryLock === 'login'">
                <p>AI 视频总结需登录后使用（免费用户每日 {{ freePerDay }} 次，VIP 无限次）</p>
                <button class="btn btn-primary" @click="openAuth('login')">登录 / 注册</button>
              </template>
              <template v-else>
                <p>今日免费 AI 总结额度（{{ freePerDay }} 次）已用完</p>
                <button class="btn btn-primary" :disabled="paying" @click="buyVip">{{ paying ? '跳转中…' : '开通 VIP · 无限次总结' }}</button>
              </template>
            </div>
            <div v-else class="tab-empty">
              <p v-if="info.has_subtitle">解析完成后已自动开始 AI 总结；如未开始请点击右上角「重新总结」</p>
              <p v-else>该视频未检测到字幕，暂无法生成 AI 总结</p>
            </div>
          </div>

          <div v-show="activeTab === 'subtitle'" class="tab-pane">
            <template v-if="subtitleLoading">
              <div class="summary-loading"><span class="spinner"></span>正在提取视频字幕…</div>
            </template>
            <div v-else-if="subtitleError && !subtitle" class="error-tip summary-error">{{ subtitleError }}</div>
            <template v-else-if="subtitle">
              <div class="summary-head">
                <h2>字幕全文</h2>
                <span class="summary-lang">#{{ subtitle.lang }} · {{ subtitle.lines }} 句</span>
                <button class="btn btn-primary summary-copy" @click="downloadSubtitle">下载 .srt</button>
              </div>
              <div class="subtitle-scroll">
                <div v-for="(c, i) in subtitleCues" :key="i" class="subtitle-line">
                  <span class="subtitle-ts">{{ c.start }}</span>
                  <span class="subtitle-text">{{ c.text }}</span>
                </div>
              </div>
            </template>
            <div v-else class="tab-empty">
              <p>提取视频字幕文件：在线阅读全文，并下载 .srt 字幕文件</p>
              <button class="btn btn-primary" :disabled="subtitleLoading" @click="startSubtitle">提取字幕</button>
            </div>
          </div>

          <div v-show="activeTab === 'mindmap'" class="tab-pane">
            <div class="mindmap-card" :class="{ fullscreen: mindmapFullscreen }">
              <template v-if="mindmapLoading">
                <div class="summary-loading">
                  <span class="spinner"></span>AI 正在梳理视频知识结构…
                  <small>首次生成约 10~40 秒；同一视频 1 小时内再次生成秒出</small>
                </div>
              </template>
              <div v-else-if="mindmapError && !mindmap" class="error-tip summary-error">{{ mindmapError }}</div>
              <template v-else-if="mindmap">
                <div class="summary-head">
                  <h2>知识思维导图</h2>
                  <span v-if="mindmap.lang" class="summary-lang">#字幕语言 {{ mindmap.lang }}</span>
                  <div class="mindmap-actions">
                    <button class="btn btn-ghost" :disabled="exportingPng" @click="exportMindmapPng">{{ exportingPng ? '导出中…' : '下载高清 PNG' }}</button>
                    <button class="btn btn-ghost" @click="toggleMindmapFullscreen">{{ mindmapFullscreen ? '退出全屏' : '全屏展示' }}</button>
                  </div>
                </div>
                <div v-if="mindmapError" class="error-tip summary-error">{{ mindmapError }}</div>
                <div class="mindmap-view">
                  <svg ref="mindmapSvg"></svg>
                </div>
              </template>
              <div v-else class="tab-empty">
                <p>AI 梳理视频知识结构生成思维导图，支持全屏展示与高清 PNG 下载</p>
                <button class="btn btn-primary" :disabled="mindmapLoading" @click="startMindmap">生成思维导图</button>
              </div>
            </div>
          </div>

          <div v-show="activeTab === 'chat'" class="tab-pane">
            <div class="summary-head">
              <h2>AI 对话追问</h2>
              <span class="pro-item chat-pro-tag">VIP 权益</span>
              <button v-if="isVip && chatMessages.length" class="btn btn-ghost summary-copy" @click="clearChat">清空对话</button>
            </div>
            <template v-if="!isVip">
              <p class="chat-lock-tip">AI 对话追问为 VIP 权益：开通后可基于本视频的字幕与总结连续追问，深入任何细节。</p>
              <div class="redeem-row">
                <button v-if="!loggedIn" class="btn btn-primary" @click="openAuth('login')">登录后开通 VIP</button>
                <button v-else class="btn btn-primary" :disabled="paying" @click="buyVip">{{ paying ? '跳转中…' : '开通 VIP · ¥9.9/月' }}</button>
              </div>
            </template>
            <template v-else>
              <div class="chat-log">
                <div v-for="(m, i) in chatMessages" :key="i" class="chat-msg" :class="m.role">
                  <div class="chat-bubble">{{ m.content }}</div>
                </div>
                <div v-if="chatLoading" class="chat-msg assistant">
                  <div class="chat-bubble typing">思考中…</div>
                </div>
              </div>
              <div v-if="chatError" class="error-tip summary-error">{{ chatError }}</div>
              <div class="chat-input-row">
                <input
                  v-model="chatInput"
                  class="redeem-input"
                  placeholder="就这个视频继续追问，如：视频里如何解决过拟合？"
                  @keyup.enter="sendChat"
                />
                <button class="btn btn-primary" :disabled="chatLoading || !chatInput.trim()" @click="sendChat">发送</button>
              </div>
            </template>
          </div>
        </div>
      </div>
    </section>

    <section id="features" class="features">
      <h2>为什么选择 <span class="accent">秒存视频</span> 视频下载器</h2>
      <p>简单、快速、强大的在线视频下载体验，支持 AI 智能总结</p>
      <div class="feature-grid">
        <div class="feature-card">
          <span class="feature-icon ic-blue">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /><path d="M2 12h20" /><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" /></svg>
          </span>
          <h3>支持 1800+ 平台</h3>
          <p>YouTube、Bilibili、抖音、TikTok、Twitter、Instagram 等全球主流平台</p>
        </div>
        <div class="feature-card">
          <span class="feature-icon ic-yellow">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 3 14h7l-1 8 10-12h-7l1-8z" /></svg>
          </span>
          <h3>极速解析下载</h3>
          <p>智能解析视频链接，自动匹配最优下载方式，速度先人一步</p>
        </div>
        <div class="feature-card">
          <span class="feature-icon ic-green">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="7" y="2" width="10" height="20" rx="2.5" /><path d="M11 18h2" /></svg>
          </span>
          <h3>手机也能用</h3>
          <p>完美适配手机浏览器，随时随地，想下就下，无需安装任何 App</p>
        </div>
        <div class="feature-card">
          <span class="feature-icon ic-purple">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="3" /><path d="m10 9 5 3-5 3V9z" /></svg>
          </span>
          <h3>多种清晰度</h3>
          <p>支持从 360p 到 4K 多种清晰度选择，满足不同场景需求</p>
        </div>
        <div class="feature-card">
          <span class="feature-icon ic-pink">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="7" width="14" height="12" rx="2" /><path d="M12 7V4" /><circle cx="12" cy="3" r="1" /><path d="M9 12h.01" /><path d="M15 12h.01" /><path d="M9 16h6" /></svg>
          </span>
          <h3>AI 视频总结</h3>
          <p>AI 智能分析视频内容，一键生成摘要、思维导图，还能针对视频提问</p>
        </div>
      </div>
    </section>

    <section id="tutorial" class="tutorial">
      <h2>使用教程</h2>
      <p>三步完成视频下载，无需安装任何软件</p>
      <div class="tutorial-steps">
        <div class="tut-step">
          <span class="tut-num">1</span>
          <h4>粘贴链接</h4>
          <p>复制任意平台视频分享链接，粘贴到首页输入框</p>
        </div>
        <div class="tut-step">
          <span class="tut-num">2</span>
          <h4>选择清晰度</h4>
          <p>解析后从 360P 到 4K 自由挑选，也可仅音频 MP3</p>
        </div>
        <div class="tut-step">
          <span class="tut-num">3</span>
          <h4>保存到本地</h4>
          <p>点击立即下载，完成后一键存到你的设备</p>
        </div>
      </div>
    </section>

    <section id="pricing" class="pricing">
      <h2>选择适合你的视频下载方案</h2>
      <p>免费版满足日常视频下载需求，VIP 解锁无限 AI 视频总结等全部高级功能</p>
      <div class="pricing-cards">
        <div class="price-card free">
          <h3>免费版</h3>
          <p class="price-sub">满足基础下载需求</p>
          <div class="price"><span>¥0</span><small>/永久</small></div>
          <ul class="price-list">
            <li><i class="ck free-ck">✓</i>无限次视频下载</li>
            <li><i class="ck free-ck">✓</i>支持 1800+ 平台</li>
            <li><i class="ck free-ck">✓</i>字幕下载与导出</li>
            <li><i class="ck free-ck">✓</i>AI 思维导图生成</li>
            <li><i class="ck free-ck">✓</i>每日 3 次 AI 视频总结</li>
          </ul>
          <button class="price-btn current" disabled>当前方案</button>
        </div>
        <div class="price-card vip">
          <span class="price-badge">🔥 推荐</span>
          <h3>VIP 高级版</h3>
          <p class="price-sub">解锁全部功能，无限制使用</p>
          <div class="price"><span>¥9.9</span><small>/月</small><em>限时优惠</em></div>
          <ul class="price-list">
            <li><i class="ck vip-ck">✓</i>无限次 AI 视频总结</li>
            <li><i class="ck vip-ck">✓</i>AI 视频问答（对话追问）</li>
            <li><i class="ck vip-ck">✓</i>含免费版全部功能</li>
            <li><i class="ck vip-ck">✓</i>字幕下载 / 思维导图不限量</li>
            <li><i class="ck vip-ck">✓</i>专属客服优先支持</li>
          </ul>
          <button class="price-btn buy" :disabled="paying" @click="buyVip">{{ isVip ? '续费 VIP' : (paying ? '跳转中…' : '开通 VIP') }}</button>
        </div>
      </div>
    </section>
  </main>

  <div v-if="opsOpen" class="ops-overlay" @click.self="closeOps">
    <div class="ops-modal card">
      <div class="ops-head">
        <h3>运营者工具 · Cookies 管理</h3>
        <button class="ops-close" @click="closeOps" aria-label="关闭">×</button>
      </div>
      <p class="ops-desc">
        仅本机可见。上传浏览器扩展「Get cookies.txt LOCALLY」导出的 Netscape 格式 cookies.txt，
        用于解锁 B站 AI 字幕（自动读取浏览器 cookies 失败时的手动兜底）。
      </p>

      <div class="ops-status">
        <span class="ops-label">当前状态</span>
        <span v-if="cookieStatusLoading" class="ops-muted">读取中…</span>
        <template v-else-if="cookieStatus">
          <span v-if="cookieStatus.exists" class="ops-ok">
            已生效 · {{ cookieStatus.count }} 条 cookie · 域名 {{ cookieStatus.domains.join('、') || '无' }} · 更新于 {{ cookieStatus.mtime }}
          </span>
          <span v-else class="ops-warn">未配置 cookies.txt（B站 AI 总结将取不到字幕）</span>
        </template>
      </div>

      <div class="ops-field">
        <label class="ops-label">选择 cookies.txt 文件</label>
        <input ref="cookieFileInput" type="file" accept=".txt,text/plain" @change="onCookieFilePick" />
      </div>

      <div class="ops-field">
        <label class="ops-label">或直接粘贴内容</label>
        <textarea
          v-model="cookiePaste"
          class="ops-textarea"
          rows="5"
          placeholder="# Netscape HTTP Cookie File（每行 7 个制表符分隔字段：域名、子域、路径、安全、过期、名称、值）"
        ></textarea>
      </div>

      <div class="ops-actions">
        <button class="btn btn-primary" :disabled="cookieBusy || !cookiePaste.trim()" @click="uploadCookies">
          {{ cookieBusy ? '处理中…' : '保存 cookies' }}
        </button>
        <button class="btn btn-ghost" :disabled="cookieBusy || !cookieStatus || !cookieStatus.exists" @click="clearCookies">
          清除
        </button>
      </div>

      <div class="ops-verify">
        <label class="ops-label">验证 cookies 是否生效（实测字幕解锁，约 5–15s）</label>
        <div class="ops-verify-row">
          <input v-model="verifyUrl" class="ops-input" placeholder="https://www.bilibili.com/video/BV…" @keyup.enter="verifyCookies" />
          <button class="btn btn-primary" :disabled="verifyBusy || !verifyUrl.trim()" @click="verifyCookies">
            {{ verifyBusy ? '验证中…' : '验证' }}
          </button>
        </div>
        <div v-if="verifyResult" class="ops-verify-result">
          <div class="ops-verify-title">{{ verifyResult.title }}</div>
          <div v-if="verifyResult.has_subtitle" class="ops-ok">
            ✓ 检测到字幕轨：{{ verifyResult.subtitle_langs.join('、') }}
            <span v-if="verifyResult.matched_lang"> · 总结将使用「{{ verifyResult.matched_lang }}」</span>
          </div>
          <div v-else class="ops-warn">✗ 未检测到字幕（cookies 可能无效，或该视频本身无字幕）</div>
          <div class="ops-muted">cookies.txt {{ verifyResult.cookies_active ? '已加载' : '未加载' }}</div>
        </div>
      </div>

      <div v-if="cookieMsg" class="ops-msg">{{ cookieMsg }}</div>
      <div v-if="cookieError || verifyError" class="error-tip summary-error">{{ cookieError || verifyError }}</div>
    </div>
  </div>

  <div v-if="authModal" class="ops-overlay" @click.self="closeAuth">
    <div class="ops-modal card auth-modal">
      <div class="ops-head">
        <h3>{{ authMode === 'register' ? '注册账号' : '登录账号' }}</h3>
        <button class="ops-close" @click="closeAuth" aria-label="关闭">×</button>
      </div>
      <div class="auth-tabs">
        <button type="button" :class="{ active: authMode === 'login' }" @click="switchAuthMode('login')">登录</button>
        <button type="button" :class="{ active: authMode === 'register' }" @click="switchAuthMode('register')">注册</button>
      </div>
      <div class="ops-field">
        <label class="ops-label">邮箱</label>
        <input v-model="authEmail" class="auth-input" type="email" autocomplete="email" placeholder="you@example.com" @keyup.enter="submitAuth" />
      </div>
      <div class="ops-field">
        <label class="ops-label">密码</label>
        <input v-model="authPassword" class="auth-input" type="password" :autocomplete="authMode === 'register' ? 'new-password' : 'current-password'" placeholder="至少 6 位" @keyup.enter="submitAuth" />
      </div>
      <div v-if="authError" class="error-tip summary-error">{{ authError }}</div>
      <div class="ops-actions">
        <button class="btn btn-primary auth-submit" :disabled="authBusy" @click="submitAuth">
          {{ authBusy ? '处理中…' : (authMode === 'register' ? '注册并登录' : '登录') }}
        </button>
      </div>
      <p class="auth-note">
        <template v-if="authMode === 'register'">注册即表示同意服务条款与隐私政策。</template>
        <template v-else>还没有账号？<a href="#" @click.prevent="switchAuthMode('register')">免费注册</a></template>
      </p>
    </div>
  </div>

  <div v-if="toast" class="toast">{{ toast }}</div>
</template>
