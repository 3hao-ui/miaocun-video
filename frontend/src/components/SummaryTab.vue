<script setup>
import { nextTick, onUnmounted, ref } from 'vue'
import { buildAuthHeaders, consumeSseStream } from '../api/client'

const props = defineProps({
  url: { type: String, required: true },
  info: { type: Object, required: true },
  authToken: { type: String, default: '' },
  loggedIn: Boolean,
  summaryLock: { type: String, default: null },
  freePerDay: { type: Number, default: 3 },
  paying: Boolean,
})

const emit = defineEmits([
  'open-auth',
  'clear-token',
  'refresh-me',
  'update-remaining',
  'buy-vip',
  'loading-change',
  'summary-done',
])

const streaming = ref(false)
const statusMessage = ref('')
const streamedMarkdown = ref('')
const finalMarkdown = ref('')
const summaryLang = ref('')
const summaryError = ref('')
const copied = ref(false)
const copyFailed = ref(false)

const mdViewerEl = ref(null)
let mdViewer = null
let streamAbort = null
let bytemdDepsPromise = null

function loadBytemd() {
  if (!bytemdDepsPromise) {
    bytemdDepsPromise = Promise.all([
      import('bytemd'),
      import('@bytemd/plugin-gfm'),
      import('bytemd/dist/index.css'),
    ]).then(([bytemdMod, gfmMod]) => ({
      Viewer: bytemdMod.Viewer,
      gfm: gfmMod.default,
    }))
  }
  return bytemdDepsPromise
}

function destroySummaryMarkdown() {
  if (mdViewer) {
    mdViewer.$destroy()
    mdViewer = null
  }
}

async function renderSummaryMarkdown() {
  if (!mdViewerEl.value || !finalMarkdown.value) return
  const { Viewer, gfm } = await loadBytemd()
  if (!mdViewerEl.value || !finalMarkdown.value) return
  destroySummaryMarkdown()
  mdViewer = new Viewer({
    target: mdViewerEl.value,
    props: { value: finalMarkdown.value, plugins: [gfm()] },
  })
}

async function showMarkdown(markdown, lang = '') {
  abortStream()
  streaming.value = false
  summaryError.value = ''
  streamedMarkdown.value = ''
  finalMarkdown.value = markdown || ''
  summaryLang.value = lang || ''
  emit('loading-change', false)
  if (finalMarkdown.value) {
    await nextTick()
    await renderSummaryMarkdown()
  }
}

function abortStream() {
  if (streamAbort) {
    streamAbort.abort()
    streamAbort = null
  }
}

function reset() {
  abortStream()
  streaming.value = false
  statusMessage.value = ''
  streamedMarkdown.value = ''
  finalMarkdown.value = ''
  summaryLang.value = ''
  summaryError.value = ''
  copied.value = false
  copyFailed.value = false
  destroySummaryMarkdown()
  emit('loading-change', false)
}

async function startSummarize() {
  if (!props.info) return
  if (!props.loggedIn) {
    emit('open-auth', 'login')
    return
  }
  if (props.summaryLock === 'quota') {
    emit('refresh-me')
    return
  }

  abortStream()
  streamAbort = new AbortController()

  summaryError.value = ''
  finalMarkdown.value = ''
  streamedMarkdown.value = ''
  summaryLang.value = ''
  statusMessage.value = '正在连接 AI 总结流…'
  copied.value = false
  copyFailed.value = false
  destroySummaryMarkdown()
  streaming.value = true
  emit('loading-change', true)

  try {
    const res = await fetch('/api/summarize/stream', {
      method: 'POST',
      headers: buildAuthHeaders(props.authToken),
      body: JSON.stringify({
        url: props.url.trim(),
        title: props.info.title,
        platform: props.info.platform || null,
        thumbnail: props.info.thumbnail || null,
        duration: props.info.duration || null,
      }),
      signal: streamAbort.signal,
    })

    if (!res.ok) {
      let detail = ''
      try {
        const errData = await res.json()
        detail = errData.detail || ''
      } catch {
        /* ignore */
      }
      if (res.status === 401) {
        emit('clear-token')
        emit('open-auth', 'login')
        throw new Error(detail || '请先登录')
      }
      if (res.status === 429) {
        emit('refresh-me')
        streaming.value = false
        emit('loading-change', false)
        return
      }
      throw new Error(detail || '创建总结流失败')
    }

    await consumeSseStream(res, (eventName, payload) => {
      if (eventName === 'status') {
        statusMessage.value = payload?.message || 'AI 处理中…'
      } else if (eventName === 'meta') {
        if (payload?.lang) summaryLang.value = payload.lang
        if (payload?.remaining !== undefined) emit('update-remaining', payload.remaining)
      } else if (eventName === 'delta') {
        if (payload?.text) streamedMarkdown.value += payload.text
      } else if (eventName === 'done') {
        finalMarkdown.value = payload?.markdown || streamedMarkdown.value
        if (payload?.lang) summaryLang.value = payload.lang
        if (payload?.remaining !== undefined) emit('update-remaining', payload.remaining)
      } else if (eventName === 'error') {
        throw new Error(payload?.message || '总结生成失败')
      }
    })

    if (!finalMarkdown.value && streamedMarkdown.value) {
      finalMarkdown.value = streamedMarkdown.value
    }
    if (finalMarkdown.value) {
      streaming.value = false
      await nextTick()
      await renderSummaryMarkdown()
      emit('summary-done', finalMarkdown.value)
    }
  } catch (err) {
    if (err?.name === 'AbortError') return
    summaryError.value = err.message || '总结生成失败'
  } finally {
    streaming.value = false
    emit('loading-change', false)
    streamAbort = null
  }
}

async function copySummary() {
  const text = finalMarkdown.value || streamedMarkdown.value
  let ok = false
  try {
    await navigator.clipboard.writeText(text)
    ok = true
  } catch {
    /* fallback below */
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
      /* ignore */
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
  abortStream()
  destroySummaryMarkdown()
})

defineExpose({
  startSummarize,
  showMarkdown,
  reset,
  hasResult: () => Boolean(finalMarkdown.value),
})
</script>

<template>
  <div class="tab-pane">
    <template v-if="streaming">
      <div class="summary-head">
        <h2>AI 智能总结</h2>
        <span v-if="summaryLang" class="summary-lang">#字幕语言 {{ summaryLang }}</span>
      </div>
      <div class="stream-status">
        <span class="spinner"></span>
        <span>{{ statusMessage || 'AI 正在生成总结…' }}</span>
      </div>
      <div v-if="streamedMarkdown" class="stream-preview">
        {{ streamedMarkdown }}<span class="streaming-cursor" aria-hidden="true"></span>
      </div>
      <div v-else class="summary-loading">
        <small>首次生成约 10~40 秒，长视频分段处理后实时输出；同一视频 1 小时内再次总结秒出</small>
      </div>
    </template>
    <div v-else-if="summaryError && !finalMarkdown" class="error-tip summary-error">{{ summaryError }}</div>
    <template v-else-if="finalMarkdown">
      <div class="summary-head">
        <h2>AI 智能总结</h2>
        <span v-if="summaryLang" class="summary-lang">#字幕语言 {{ summaryLang }}</span>
        <button class="btn btn-ghost summary-copy" @click="copySummary">{{ copied ? '已复制' : copyFailed ? '复制失败' : '复制 Markdown' }}</button>
      </div>
      <div ref="mdViewerEl" class="md-viewer"></div>
    </template>
    <div v-else-if="summaryLock" class="tab-empty summary-lock">
      <template v-if="summaryLock === 'login'">
        <p>AI 视频总结需登录后使用（免费用户每日 {{ freePerDay }} 次，VIP 无限次）</p>
        <button class="btn btn-primary" @click="emit('open-auth', 'login')">登录 / 注册</button>
      </template>
      <template v-else>
        <p>今日免费 AI 总结额度（{{ freePerDay }} 次）已用完</p>
        <button class="btn btn-primary" :disabled="paying" @click="emit('buy-vip')">{{ paying ? '跳转中…' : '开通 VIP · 无限次总结' }}</button>
      </template>
    </div>
    <div v-else class="tab-empty">
      <p v-if="info.has_subtitle">解析完成后已自动开始 AI 总结；如未开始请点击右上角「重新总结」</p>
      <p v-else>该视频未检测到字幕，暂无法生成 AI 总结</p>
    </div>
  </div>
</template>
