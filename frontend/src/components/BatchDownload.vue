<script setup>
import { onUnmounted, ref } from 'vue'

defineProps({
  statusText: { type: Object, required: true },
})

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
        id: data.task_id,
        url: link,
        quality: batchQuality.value,
        status: 'queued',
        percent: 0,
        speed: null,
        eta: null,
        filename: null,
        size: null,
        error: null,
      })
    } catch (err) {
      batchItems.value.push({
        id: null,
        url: link,
        quality: batchQuality.value,
        status: 'error',
        percent: 0,
        error: err.message,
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
          status: t.status,
          percent: t.percent,
          speed: t.speed,
          eta: t.eta,
          filename: t.filename,
          size: t.size,
          error: t.error,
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

onUnmounted(() => {
  stopBatchPolling()
})
</script>

<template>
  <section class="card batch">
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
</template>
