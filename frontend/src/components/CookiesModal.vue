<script setup>
import { ref, watch } from 'vue'

const props = defineProps({
  open: Boolean,
})

const emit = defineEmits(['close'])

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

watch(
  () => props.open,
  (val) => {
    if (val) {
      cookieMsg.value = ''
      cookieError.value = ''
      verifyResult.value = null
      verifyError.value = ''
      loadCookieStatus()
    }
  }
)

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
</script>

<template>
  <div v-if="open" class="ops-overlay" @click.self="emit('close')">
    <div class="ops-modal card">
      <div class="ops-head">
        <h3>运营者工具 · Cookies 管理</h3>
        <button class="ops-close" @click="emit('close')" aria-label="关闭">×</button>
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
</template>
