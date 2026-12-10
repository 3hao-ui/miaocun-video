<script setup>
import { computed, onUnmounted, ref } from 'vue'
import {
  buildJumpUrl,
  cuesToTxt,
  cuesToVtt,
  downloadTextFile,
  parseSrtCues,
  safeFilename,
} from '../utils/subtitle'

const props = defineProps({
  url: { type: String, required: true },
  info: { type: Object, required: true },
})

const subtitleTask = ref(null)
const subtitle = ref(null)
const subtitleError = ref('')
const keyword = ref('')
let subtitleTimer = null

const subtitleLoading = computed(
  () => !!subtitleTask.value && subtitleTask.value.status !== 'done' && subtitleTask.value.status !== 'error'
)

const subtitleCues = computed(() =>
  parseSrtCues(subtitle.value?.content).map((c) => ({
    ...c,
    jumpUrl: buildJumpUrl(props.url.trim(), c.seconds),
  }))
)

const filteredCues = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  if (!q) return subtitleCues.value
  return subtitleCues.value.filter(
    (c) => c.text.toLowerCase().includes(q) || c.start.includes(q)
  )
})

function stopSubtitlePolling() {
  if (subtitleTimer) {
    clearInterval(subtitleTimer)
    subtitleTimer = null
  }
}

function reset() {
  stopSubtitlePolling()
  subtitleTask.value = null
  subtitle.value = null
  subtitleError.value = ''
  keyword.value = ''
}

async function startSubtitle() {
  if (!props.info) return
  subtitleError.value = ''
  subtitle.value = null
  try {
    const res = await fetch('/api/subtitle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: props.url.trim() }),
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
      stopSubtitlePolling()
    } else if (data.status === 'error') {
      subtitleError.value = data.error
      stopSubtitlePolling()
    }
  } catch {
    /* transient network hiccup, keep polling */
  }
}

function downloadFormat(ext) {
  if (!subtitle.value) return
  const base = safeFilename(props.info?.title, 'subtitle')
  if (ext === 'srt') {
    downloadTextFile(subtitle.value.content, `${base}.srt`)
  } else if (ext === 'vtt') {
    const vtt = subtitle.value.vtt || cuesToVtt(subtitleCues.value)
    downloadTextFile(vtt, `${base}.vtt`, 'text/vtt;charset=utf-8')
  } else if (ext === 'txt') {
    const txt = subtitle.value.txt || cuesToTxt(subtitleCues.value)
    downloadTextFile(txt, `${base}.txt`)
  }
}

onUnmounted(() => {
  stopSubtitlePolling()
})

defineExpose({ reset })
</script>

<template>
  <div class="tab-pane">
    <template v-if="subtitleLoading">
      <div class="summary-loading"><span class="spinner"></span>正在提取视频字幕…</div>
    </template>
    <div v-else-if="subtitleError && !subtitle" class="error-tip summary-error">{{ subtitleError }}</div>
    <template v-else-if="subtitle">
      <div class="summary-head">
        <h2>字幕全文</h2>
        <span class="summary-lang">#{{ subtitle.lang }} · {{ subtitle.lines }} 句</span>
        <div class="subtitle-exports">
          <button class="btn btn-primary" @click="downloadFormat('srt')">下载 .srt</button>
          <button class="btn btn-ghost" @click="downloadFormat('vtt')">下载 .vtt</button>
          <button class="btn btn-ghost" @click="downloadFormat('txt')">下载 .txt</button>
        </div>
      </div>
      <div class="subtitle-filter-row">
        <input v-model="keyword" class="subtitle-filter-input" placeholder="搜索字幕关键词或时间…" />
        <span v-if="keyword.trim()" class="subtitle-filter-count">{{ filteredCues.length }} / {{ subtitleCues.length }}</span>
      </div>
      <div class="subtitle-scroll">
        <div v-for="(c, i) in filteredCues" :key="i" class="subtitle-line">
          <a
            v-if="c.jumpUrl"
            class="subtitle-ts subtitle-ts-link"
            :href="c.jumpUrl"
            target="_blank"
            rel="noopener noreferrer"
            title="跳转到该时间点播放"
          >{{ c.start }}</a>
          <span v-else class="subtitle-ts">{{ c.start }}</span>
          <span class="subtitle-text">{{ c.text }}</span>
        </div>
      </div>
    </template>
    <div v-else class="tab-empty">
      <p>提取视频字幕文件：支持搜索定位、时间戳跳播与 .srt / .vtt / .txt 三格式导出</p>
      <button class="btn btn-primary" :disabled="subtitleLoading" @click="startSubtitle">提取字幕</button>
    </div>
  </div>
</template>
