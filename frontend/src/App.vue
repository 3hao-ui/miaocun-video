<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import Navbar from './components/Navbar.vue'
import BatchDownload from './components/BatchDownload.vue'
import VideoInfoCard from './components/VideoInfoCard.vue'
import SummaryTab from './components/SummaryTab.vue'
import SubtitleTab from './components/SubtitleTab.vue'
import MindmapTab from './components/MindmapTab.vue'
import ChatTab from './components/ChatTab.vue'
import RecentHistory from './components/RecentHistory.vue'
import LandingSections from './components/LandingSections.vue'
import AuthModal from './components/AuthModal.vue'
import CookiesModal from './components/CookiesModal.vue'
import { buildAuthHeaders, getStoredToken, setStoredToken } from './api/client'
import { extractFirstUrl } from './utils/url'

const LOCAL_HISTORY_KEY = 'mcv_history'
const THEME_KEY = 'mcv_theme'

const url = ref('')
const urlInputEl = ref(null)
const parsing = ref(false)
const info = ref(null)
const quality = ref('best')
const task = ref(null)
const errorMsg = ref('')
const activeTab = ref('summary')
const batchOpen = ref(false)
let pollTimer = null

const summaryTabRef = ref(null)
const subtitleTabRef = ref(null)
const mindmapTabRef = ref(null)
const chatTabRef = ref(null)
const summaryLoading = ref(false)
const hasSummaryResult = ref(false)

const theme = ref(localStorage.getItem(THEME_KEY) === 'dark' ? 'dark' : 'light')
const localHistory = ref(loadLocalHistory())
const remoteHistory = ref([])

const statusText = {
  queued: '排队中…',
  downloading: '下载中',
  merging: '合并转码中…',
  done: '完成',
  error: '失败',
}

function loadLocalHistory() {
  try {
    const raw = JSON.parse(localStorage.getItem(LOCAL_HISTORY_KEY) || '[]')
    return Array.isArray(raw) ? raw : []
  } catch {
    return []
  }
}

function saveLocalHistory(items) {
  localHistory.value = items.slice(0, 10)
  localStorage.setItem(LOCAL_HISTORY_KEY, JSON.stringify(localHistory.value))
}

function recordLocalHistory(entry) {
  const next = [entry, ...localHistory.value.filter((i) => i.url !== entry.url)].slice(0, 10)
  saveLocalHistory(next)
}

function applyTheme(next) {
  theme.value = next
  document.documentElement.dataset.theme = next
  localStorage.setItem(THEME_KEY, next)
}

function toggleTheme() {
  applyTheme(theme.value === 'dark' ? 'light' : 'dark')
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

function handlePasteInput(e) {
  const pasted = e.clipboardData?.getData('text') || ''
  const { url: clean, extracted } = extractFirstUrl(pasted)
  if (extracted && clean) {
    e.preventDefault()
    url.value = clean
    showToast('已从分享文案自动提取视频链接')
  }
}

async function pasteFromClipboard() {
  try {
    const raw = await navigator.clipboard.readText()
    const { url: clean, extracted } = extractFirstUrl(raw)
    if (!clean) return showToast('剪贴板为空')
    url.value = clean
    showToast(extracted ? '已提取分享文案中的视频链接' : '已粘贴链接')
  } catch {
    showToast('无法读取剪贴板，请直接 Ctrl+V 粘贴')
  }
}

async function parse(presetSummaryMd = null) {
  const { url: clean, extracted } = extractFirstUrl(url.value)
  if (!clean) return
  if (extracted) {
    url.value = clean
    showToast('已自动提取视频链接')
  } else {
    url.value = clean
  }

  parsing.value = true
  errorMsg.value = ''
  info.value = null
  task.value = null
  hasSummaryResult.value = false
  activeTab.value = 'summary'
  summaryTabRef.value?.reset()
  subtitleTabRef.value?.reset()
  mindmapTabRef.value?.reset()
  chatTabRef.value?.reset()
  stopPolling()

  try {
    const res = await fetch('/api/parse', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: clean }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '解析失败')
    info.value = data
    quality.value = data.qualities[0]?.key || 'best'
    recordLocalHistory({
      url: clean,
      title: data.title,
      platform: data.platform,
    })

    await nextTick()
    if (typeof presetSummaryMd === 'string' && presetSummaryMd.trim()) {
      await summaryTabRef.value?.showMarkdown(presetSummaryMd)
      hasSummaryResult.value = true
    } else if (data.has_subtitle && !summaryLock.value) {
      summaryTabRef.value?.startSummarize()
    }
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

function onSummaryLoadingChange(val) {
  summaryLoading.value = val
  if (!val && summaryTabRef.value?.hasResult()) {
    hasSummaryResult.value = true
  }
}

function onSummaryDone(mdText) {
  hasSummaryResult.value = true
  if (loggedIn.value) {
    loadHistory()
  } else if (info.value) {
    recordLocalHistory({
      url: url.value.trim(),
      title: info.value.title,
      platform: info.value.platform,
      summary_md: mdText,
    })
  }
}

function triggerSummarize() {
  activeTab.value = 'summary'
  summaryTabRef.value?.startSummarize()
}

// ---- 历史记录 ----
const displayHistory = computed(() => (loggedIn.value ? remoteHistory.value : localHistory.value))

async function loadHistory() {
  if (!authToken.value) {
    remoteHistory.value = []
    return
  }
  try {
    const res = await fetch('/api/history', { headers: buildAuthHeaders(authToken.value, false) })
    if (!res.ok) return
    const data = await res.json()
    remoteHistory.value = data.items || []
  } catch {
    /* ignore */
  }
}

function selectHistoryItem(item) {
  url.value = item.url
  parse(item.summary_md || null)
}

async function removeHistoryItem(item) {
  if (loggedIn.value && item.id) {
    try {
      const res = await fetch(`/api/history/${item.id}`, {
        method: 'DELETE',
        headers: buildAuthHeaders(authToken.value, false),
      })
      if (res.ok) {
        remoteHistory.value = remoteHistory.value.filter((i) => i.id !== item.id)
      }
    } catch {
      /* ignore */
    }
    return
  }
  saveLocalHistory(localHistory.value.filter((i) => i.url !== item.url))
}

// ---- 运营者弹窗（仅 localhost 可见）----
const isLocalhost = ['localhost', '127.0.0.1', '::1', '[::1]'].includes(location.hostname)
const opsOpen = ref(false)

// ---- 账号 / VIP / 支付 ----
const authToken = ref(getStoredToken())
const me = ref(null)
const accountMenu = ref(false)
const authModal = ref(false)
const authMode = ref('login')
const paying = ref(false)
const showVipBanner = ref(false)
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
  setStoredToken(tok)
}

function clearAuthAndReset() {
  setToken('')
  me.value = null
  remoteHistory.value = []
}

async function loadMe() {
  if (!authToken.value) {
    me.value = null
    remoteHistory.value = []
    return
  }
  try {
    const res = await fetch('/api/me', { headers: buildAuthHeaders(authToken.value, false) })
    if (res.status === 401) {
      clearAuthAndReset()
      return
    }
    const data = await res.json()
    me.value = data.logged_in ? data : null
    if (!data.logged_in) {
      setToken('')
      remoteHistory.value = []
    } else {
      loadHistory()
    }
  } catch {
    /* 网络抖动，保持现状 */
  }
}

function openAuth(mode = 'login') {
  authMode.value = mode
  authModal.value = true
}

async function onAuthSuccess({ token, message }) {
  setToken(token)
  authModal.value = false
  showToast(message)
  await loadMe()
}

function logout() {
  clearAuthAndReset()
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
    const res = await fetch('/api/checkout', {
      method: 'POST',
      headers: buildAuthHeaders(authToken.value, false),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || '创建支付会话失败')
    window.location.href = data.url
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

function handleGlobalKeydown(e) {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    urlInputEl.value?.focus()
    urlInputEl.value?.select()
    return
  }
  if (e.key === 'Escape') {
    if (mindmapTabRef.value?.closeFullscreen()) return
    if (authModal.value) authModal.value = false
    if (opsOpen.value) opsOpen.value = false
    accountMenu.value = false
  }
}

function handleGlobalClick() {
  if (accountMenu.value) accountMenu.value = false
}

onMounted(async () => {
  applyTheme(theme.value)
  window.addEventListener('keydown', handleGlobalKeydown)
  window.addEventListener('click', handleGlobalClick)
  await loadMe()
  const params = new URLSearchParams(location.search)
  if (params.get('vip_success')) {
    for (let i = 0; i < 10 && !isVip.value; i++) {
      await loadMe()
      if (isVip.value) break
      await new Promise((r) => setTimeout(r, 1500))
    }
    showToast(isVip.value ? 'VIP 开通成功，已激活全部高级功能！' : '支付已完成，VIP 状态同步中，请稍后刷新页面')
    if (isVip.value) {
      showVipBanner.value = true
      setTimeout(() => (showVipBanner.value = false), 6000)
    }
    cleanPaymentQuery()
  } else if (params.get('vip_canceled')) {
    showToast('已取消支付')
    cleanPaymentQuery()
  }
})

onUnmounted(() => {
  stopPolling()
  window.removeEventListener('keydown', handleGlobalKeydown)
  window.removeEventListener('click', handleGlobalClick)
})
</script>

<template>
  <Navbar
    :is-localhost="isLocalhost"
    :logged-in="loggedIn"
    :is-vip="isVip"
    :account-email="accountEmail"
    :account-initial="accountInitial"
    :vip-until-text="vipUntilText"
    :summary-remaining="summaryRemaining"
    :account-menu="accountMenu"
    :theme="theme"
    @scroll="scrollTo"
    @open-ops="opsOpen = true"
    @open-auth="openAuth"
    @toggle-menu="accountMenu = !accountMenu"
    @buy-vip="buyVip"
    @logout="logout"
    @toggle-theme="toggleTheme"
  />

  <main class="main">
    <section class="hero">
      <div v-if="showVipBanner" class="vip-banner">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /><path d="m8.5 12.5 2.5 2.5 5-5.5" /></svg>
        VIP 开通成功！已为你激活全部高级功能
      </div>
      <div class="hero-platform"><span class="dot"></span>支持 1800+ 平台，永久免费使用</div>
      <h1>全网视频，<span class="accent">一键秒存</span></h1>
      <p>粘贴链接或分享口令，自动识别 B站 / YouTube / 抖音 / 微博 / 推特 等 1800+ 平台，高清无水印保存，还能 AI 实时流式总结</p>
      <form class="parse-form" @submit.prevent="parse()">
        <span class="parse-icon">
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7" /><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7" /></svg>
        </span>
        <input
          ref="urlInputEl"
          v-model="url"
          placeholder="粘贴视频链接或分享口令（Ctrl/⌘+K 聚焦）"
          @paste="handlePasteInput"
        />
        <button v-if="url" type="button" class="input-util-btn" title="清空" @click="url = ''">清空</button>
        <button v-else type="button" class="input-util-btn" title="从剪贴板粘贴" @click="pasteFromClipboard">粘贴</button>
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

    <RecentHistory
      :items="displayHistory"
      :logged-in="loggedIn"
      @select="selectHistoryItem"
      @remove="removeHistoryItem"
    />

    <BatchDownload v-if="batchOpen" :status-text="statusText" />

    <section v-if="info" class="workspace">
      <VideoInfoCard
        :info="info"
        :quality="quality"
        :selected-direct="selectedDirect"
        :task="task"
        :status-text="statusText"
        @update:quality="quality = $event"
        @start-download="startDownload"
        @open-direct="openDirect"
        @save-file="saveFile"
      />

      <div class="card panel">
        <div class="panel-head">
          <div class="panel-tabs">
            <button class="panel-tab" :class="{ active: activeTab === 'summary' }" @click="activeTab = 'summary'">AI 总结</button>
            <button class="panel-tab" :class="{ active: activeTab === 'subtitle' }" @click="activeTab = 'subtitle'">字幕转录</button>
            <button class="panel-tab" :class="{ active: activeTab === 'mindmap' }" @click="activeTab = 'mindmap'">思维导图</button>
            <button class="panel-tab" :class="{ active: activeTab === 'chat' }" @click="activeTab = 'chat'">AI 对话</button>
          </div>
          <button class="btn btn-ai panel-resummarize" :disabled="summaryLoading" title="提取视频字幕，AI 流式生成摘要、要点、章节时间线与术语解释" @click="triggerSummarize">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 1.9 5.7 5.6 1.9-5.6 1.9L12 18.1l-1.9-5.6L4.5 10.6l5.6-1.9L12 3z" /><path d="m19 15.5.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9.9-2.1z" /></svg>
            {{ summaryLoading ? '总结中…' : hasSummaryResult ? '重新总结' : 'AI 总结' }}
          </button>
        </div>
        <div class="panel-body">
          <SummaryTab
            v-show="activeTab === 'summary'"
            ref="summaryTabRef"
            :url="url"
            :info="info"
            :auth-token="authToken"
            :logged-in="loggedIn"
            :summary-lock="summaryLock"
            :free-per-day="freePerDay"
            :paying="paying"
            @open-auth="openAuth"
            @clear-token="clearAuthAndReset"
            @refresh-me="loadMe"
            @update-remaining="me && (me.summary_remaining = $event)"
            @buy-vip="buyVip"
            @loading-change="onSummaryLoadingChange"
            @summary-done="onSummaryDone"
          />
          <SubtitleTab v-show="activeTab === 'subtitle'" ref="subtitleTabRef" :url="url" :info="info" />
          <MindmapTab
            v-show="activeTab === 'mindmap'"
            ref="mindmapTabRef"
            :url="url"
            :info="info"
            :active="activeTab === 'mindmap'"
            :auth-token="authToken"
            :logged-in="loggedIn"
            @open-auth="openAuth"
            @clear-token="clearAuthAndReset"
            @refresh-me="loadMe"
            @update-mindmap-remaining="me && (me.mindmap_remaining = $event)"
          />
          <ChatTab
            v-show="activeTab === 'chat'"
            ref="chatTabRef"
            :url="url"
            :info="info"
            :auth-token="authToken"
            :logged-in="loggedIn"
            :is-vip="isVip"
            :paying="paying"
            @open-auth="openAuth"
            @clear-token="clearAuthAndReset"
            @buy-vip="buyVip"
          />
        </div>
      </div>
    </section>

    <LandingSections :is-vip="isVip" :paying="paying" @buy-vip="buyVip" />
  </main>

  <CookiesModal :open="opsOpen" @close="opsOpen = false" />
  <AuthModal v-model:mode="authMode" :open="authModal" @close="authModal = false" @success="onAuthSuccess" />

  <div v-if="toast" class="toast">{{ toast }}</div>
</template>
