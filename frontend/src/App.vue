<script setup>
import { computed, onUnmounted, ref } from 'vue'

const url = ref('')
const parsing = ref(false)
const info = ref(null)
const quality = ref('best')
const task = ref(null)
const errorMsg = ref('')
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
  summaryError.value = ''
  summary.value = null
  copied.value = false
  copyFailed.value = false
  try {
    const res = await fetch('/api/summarize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: url.value.trim(), title: info.value.title }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '创建总结任务失败')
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

onUnmounted(() => {
  stopPolling()
  stopSummaryPolling()
})
</script>

<template>
  <header class="header">
    <div class="brand">
      <span class="brand-logo">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 3v12" /><path d="m7 10 5 5 5-5" /><path d="M4 21h16" />
        </svg>
      </span>
      秒存视频
    </div>
    <button class="pro-pill" onclick="document.getElementById('pro').scrollIntoView({ behavior: 'smooth' })">
      Pro 会员
    </button>
  </header>

  <main class="main">
    <section class="hero">
      <h1>全网视频，<span class="accent">一键秒存</span></h1>
      <p>粘贴链接，自动识别 B站 / YouTube / 抖音 / 微博 / 推特 等 1000+ 平台，高清无水印保存到本地，手机浏览器也能用</p>
      <form class="parse-form" @submit.prevent="parse">
        <input v-model="url" placeholder="粘贴视频链接，如 https://www.bilibili.com/video/BV…" />
        <button class="btn btn-primary" type="submit" :disabled="parsing">
          {{ parsing ? '解析中…' : '解析下载' }}
        </button>
      </form>
      <div class="hero-tags">
        <span>#免安装</span><span>#无水印</span><span>#最高4K</span><span>#手机可用</span><span>#AI总结</span><span>#批量即将上线</span>
      </div>
      <div v-if="errorMsg" class="error-tip">{{ errorMsg }}</div>
    </section>

    <section v-if="info" class="card result">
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
          <button class="btn btn-ai" :disabled="summaryLoading" title="提取视频字幕，AI 生成摘要、要点、章节时间线与术语解释" @click="startSummarize">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 1.9 5.7 5.6 1.9-5.6 1.9L12 18.1l-1.9-5.6L4.5 10.6l5.6-1.9L12 3z" /><path d="m19 15.5.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9.9-2.1z" /></svg>
            {{ summaryLoading ? 'AI 总结中…' : 'AI 智能总结' }}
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
    </section>

    <section v-if="summaryTask || summaryError" class="card summary">
      <template v-if="summaryLoading">
        <div class="summary-head"><h2>AI 智能总结</h2></div>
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
        <template v-if="summary.summary && summary.summary.length">
          <div class="section-label">摘要</div>
          <p v-for="(p, i) in summary.summary" :key="'s' + i" class="summary-para">{{ p }}</p>
        </template>
        <template v-if="summary.highlights && summary.highlights.length">
          <div class="section-label">亮点</div>
          <ul class="summary-list">
            <li v-for="(h, i) in summary.highlights" :key="'h' + i">{{ h }}</li>
          </ul>
        </template>
        <div v-if="summary.tags && summary.tags.length" class="summary-tags">
          <span v-for="t in summary.tags" :key="t">#{{ t }}</span>
        </div>
        <template v-if="summary.chapters && summary.chapters.length">
          <div class="section-label">章节时间线</div>
          <div v-for="(c, i) in summary.chapters" :key="'c' + i" class="chapter">
            <span class="chapter-time">{{ c.start }}</span>
            <div class="chapter-body">
              <b>{{ c.title }}</b>
              <p>{{ c.summary }}</p>
            </div>
          </div>
        </template>
        <template v-if="summary.terms && summary.terms.length">
          <div class="section-label">术语解释</div>
          <div v-for="(t, i) in summary.terms" :key="'t' + i" class="term"><b>{{ t.term }}</b>：{{ t.definition }}</div>
        </template>
      </template>
    </section>

    <section id="pro" class="pro-banner">
      <h2>Pro 会员 · 把下载体验拉满</h2>
      <p>免费版已覆盖日常下载，Pro 为重度用户准备</p>
      <div class="pro-items">
        <span class="pro-item">4K 原画下载</span>
        <span class="pro-item">批量队列</span>
        <span class="pro-item">字幕翻译</span>
        <span class="pro-item live">AI 视频总结 · 已上线</span>
      </div>
      <span class="pro-note">即将上线 · 敬请期待</span>
    </section>

    <section class="features">
      <div class="card feature">
        <span class="feature-icon">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 3 14h7l-1 8 10-12h-7l1-8z" /></svg>
        </span>
        <h3>极速解析</h3>
        <p>内置 yt-dlp 下载内核，秒级解析出视频信息与全部可用清晰度</p>
      </div>
      <div class="card feature">
        <span class="feature-icon">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="3" /><path d="m10 9 5 3-5 3V9z" /></svg>
        </span>
        <h3>高清无水印</h3>
        <p>直取平台原始片源，最高 4K 原画，音视频自动合并为 MP4</p>
      </div>
      <div class="card feature">
        <span class="feature-icon">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="7" y="2" width="10" height="20" rx="2.5" /><path d="M11 18h2" /></svg>
        </span>
        <h3>随处可用</h3>
        <p>纯网页操作无需安装 App，手机、平板、电脑浏览器打开即用</p>
      </div>
    </section>

    <section class="steps">
      <div class="card step"><span class="step-num">1</span><h4>粘贴链接</h4><p>复制任意平台视频分享链接</p></div>
      <div class="card step"><span class="step-num">2</span><h4>选择清晰度</h4><p>从 360P 到 4K 自由挑选</p></div>
      <div class="card step"><span class="step-num">3</span><h4>保存到本地</h4><p>下载完成后一键存到设备</p></div>
    </section>

    <footer class="footer">
      基于开源项目 yt-dlp 构建 · 请仅下载您有权保存的内容，尊重创作者版权
    </footer>
  </main>
</template>
