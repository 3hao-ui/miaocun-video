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

onUnmounted(stopPolling)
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
        <span>#免安装</span><span>#无水印</span><span>#最高4K</span><span>#手机可用</span><span>#批量即将上线</span>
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

    <section id="pro" class="pro-banner">
      <h2>Pro 会员 · 把下载体验拉满</h2>
      <p>免费版已覆盖日常下载，Pro 为重度用户准备</p>
      <div class="pro-items">
        <span class="pro-item">4K 原画下载</span>
        <span class="pro-item">批量队列</span>
        <span class="pro-item">字幕翻译</span>
        <span class="pro-item">AI 视频总结</span>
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
