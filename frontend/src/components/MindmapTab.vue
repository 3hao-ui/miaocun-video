<script setup>
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { buildAuthHeaders } from '../api/client'
import { downloadTextFile, safeFilename } from '../utils/subtitle'

const props = defineProps({
  url: { type: String, required: true },
  info: { type: Object, required: true },
  active: Boolean,
  authToken: { type: String, default: '' },
  loggedIn: Boolean,
})

const emit = defineEmits(['open-auth', 'clear-token', 'refresh-me', 'update-mindmap-remaining'])

const mindmapTask = ref(null)
const mindmap = ref(null)
const mindmapError = ref('')
const mindmapFullscreen = ref(false)
const exportingPng = ref(false)
const mindmapSvg = ref(null)

let mindmapTimer = null
let mm = null
let transformer = null
let markmapDepsPromise = null

function loadMarkmap() {
  if (!markmapDepsPromise) {
    markmapDepsPromise = Promise.all([
      import('markmap-lib'),
      import('markmap-view'),
    ]).then(([libMod, viewMod]) => ({
      Transformer: libMod.Transformer,
      Markmap: viewMod.Markmap,
      loadCSS: viewMod.loadCSS,
      loadJS: viewMod.loadJS,
    }))
  }
  return markmapDepsPromise
}

const mindmapLoading = computed(
  () => !!mindmapTask.value && mindmapTask.value.status !== 'done' && mindmapTask.value.status !== 'error'
)

function stopMindmapPolling() {
  if (mindmapTimer) {
    clearInterval(mindmapTimer)
    mindmapTimer = null
  }
}

function reset() {
  stopMindmapPolling()
  mindmapTask.value = null
  mindmap.value = null
  mindmapError.value = ''
  mindmapFullscreen.value = false
  if (mm) {
    mm.destroy()
    mm = null
  }
}

async function renderMindmap() {
  if (!mindmap.value || !mindmapSvg.value) return
  const { Transformer, Markmap, loadCSS, loadJS } = await loadMarkmap()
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

watch(
  () => props.active,
  (isActive) => {
    if (!isActive || !mindmap.value) return
    nextTick(() => {
      if (mm) mm.fit()
      else renderMindmap()
    })
  }
)

async function startMindmap() {
  if (!props.info) return
  if (!props.loggedIn) {
    emit('open-auth', 'login')
    return
  }
  mindmapError.value = ''
  mindmap.value = null
  try {
    const res = await fetch('/api/mindmap', {
      method: 'POST',
      headers: buildAuthHeaders(props.authToken),
      body: JSON.stringify({ url: props.url.trim(), title: props.info.title }),
    })
    const data = await res.json()
    if (res.status === 401) {
      emit('clear-token')
      emit('open-auth', 'login')
      throw new Error(data.detail || '请先登录')
    }
    if (res.status === 429) {
      emit('refresh-me')
      throw new Error(data.detail || '今日免费思维导图次数已用完，请开通 VIP 后继续使用')
    }
    if (!res.ok) throw new Error(data.detail || '创建思维导图任务失败')
    if (data.remaining !== undefined) emit('update-mindmap-remaining', data.remaining)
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
      if (props.active) {
        await nextTick()
        await renderMindmap()
      }
    } else if (data.status === 'error') {
      mindmapError.value = data.error
      stopMindmapPolling()
    }
  } catch {
    /* transient network hiccup, keep polling */
  }
}

function toggleMindmapFullscreen() {
  mindmapFullscreen.value = !mindmapFullscreen.value
  nextTick(() => {
    if (mm) mm.fit()
  })
}

function closeFullscreen() {
  if (!mindmapFullscreen.value) return false
  mindmapFullscreen.value = false
  nextTick(() => {
    if (mm) mm.fit()
  })
  return true
}

function exportMindmapMarkdown() {
  if (!mindmap.value?.markdown) return
  downloadTextFile(
    mindmap.value.markdown,
    `${safeFilename(props.info?.title, 'mindmap')}-思维导图.md`,
    'text/markdown;charset=utf-8'
  )
}

function exportTimeout(ms = 20000) {
  return new Promise((_, reject) => setTimeout(() => reject(new Error('导出超时，请点击重试')), ms))
}

async function exportMindmapPng() {
  if (!mindmapSvg.value) return
  exportingPng.value = true
  mindmapError.value = ''
  try {
    const { toPng } = await import('html-to-image')
    if (mm) mm.fit()
    await new Promise((r) => setTimeout(r, 350))
    const isDark = document.documentElement.dataset.theme === 'dark'
    const dataUrl = await Promise.race([
      toPng(mindmapSvg.value, {
        pixelRatio: 3,
        backgroundColor: isDark ? '#0c1322' : '#ffffff',
        skipFonts: true,
      }),
      exportTimeout(),
    ])
    const a = document.createElement('a')
    a.href = dataUrl
    a.download = `${safeFilename(props.info?.title, 'mindmap')}-思维导图.png`
    document.body.appendChild(a)
    a.click()
    a.remove()
  } catch (err) {
    mindmapError.value = `导出图片失败：${err?.message || err}`
  } finally {
    exportingPng.value = false
  }
}

onUnmounted(() => {
  stopMindmapPolling()
  if (mm) {
    mm.destroy()
    mm = null
  }
})

defineExpose({ reset, closeFullscreen })
</script>

<template>
  <div class="tab-pane">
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
            <button class="btn btn-ghost" @click="exportMindmapMarkdown">导出 .md</button>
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
        <p>AI 梳理视频知识结构生成思维导图，支持全屏展示与 PNG / Markdown 导出</p>
        <button class="btn btn-primary" :disabled="mindmapLoading" @click="startMindmap">生成思维导图</button>
      </div>
    </div>
  </div>
</template>
