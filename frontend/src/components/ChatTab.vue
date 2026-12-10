<script setup>
import { nextTick, onUnmounted, ref } from 'vue'
import { buildAuthHeaders, consumeSseStream } from '../api/client'
import { renderSafeMarkdown } from '../utils/markdown'

const props = defineProps({
  url: { type: String, required: true },
  info: { type: Object, required: true },
  authToken: { type: String, default: '' },
  loggedIn: Boolean,
  isVip: Boolean,
  paying: Boolean,
})

const emit = defineEmits(['open-auth', 'clear-token', 'buy-vip'])

const quickPrompts = [
  '提炼 3 个核心结论',
  '列出可落地的操作步骤',
  '有哪些关键概念或避坑点？',
]

const chatMessages = ref([])
const chatInput = ref('')
const chatLoading = ref(false)
const chatError = ref('')
const copiedIndex = ref(-1)
const chatLogEl = ref(null)
let chatAbort = null

function abortChat() {
  if (chatAbort) {
    chatAbort.abort()
    chatAbort = null
  }
}

function reset() {
  abortChat()
  chatMessages.value = []
  chatInput.value = ''
  chatError.value = ''
  chatLoading.value = false
  copiedIndex.value = -1
}

function scrollToBottom() {
  nextTick(() => {
    if (chatLogEl.value) {
      chatLogEl.value.scrollTop = chatLogEl.value.scrollHeight
    }
  })
}

async function sendChat(presetText) {
  const q = (typeof presetText === 'string' ? presetText : chatInput.value).trim()
  if (!q || !props.info || chatLoading.value) return
  if (!props.isVip) {
    emit('open-auth', 'login')
    return
  }

  abortChat()
  chatAbort = new AbortController()
  if (typeof presetText !== 'string') chatInput.value = ''
  chatError.value = ''
  chatMessages.value.push({ role: 'user', content: q })
  const historyPayload = chatMessages.value.map((m) => ({ role: m.role, content: m.content }))
  chatMessages.value.push({ role: 'assistant', content: '' })
  const replyIdx = chatMessages.value.length - 1
  chatLoading.value = true
  scrollToBottom()

  try {
    const res = await fetch('/api/chat/stream', {
      method: 'POST',
      headers: buildAuthHeaders(props.authToken),
      body: JSON.stringify({
        url: props.url.trim(),
        title: props.info.title,
        messages: historyPayload,
      }),
      signal: chatAbort.signal,
    })

    if (!res.ok) {
      let detail = ''
      try {
        const data = await res.json()
        detail = data.detail || ''
      } catch {
        /* ignore */
      }
      if (res.status === 401) {
        emit('clear-token')
        emit('open-auth', 'login')
      }
      throw new Error(detail || '对话失败')
    }

    await consumeSseStream(res, (eventName, payload) => {
      if (eventName === 'delta' && payload?.text) {
        chatMessages.value[replyIdx].content += payload.text
        scrollToBottom()
      } else if (eventName === 'done' && payload?.reply) {
        chatMessages.value[replyIdx].content = payload.reply
      } else if (eventName === 'error') {
        throw new Error(payload?.message || '对话失败')
      }
    })
  } catch (err) {
    if (err?.name === 'AbortError') {
      if (!chatMessages.value[replyIdx]?.content) {
        chatMessages.value.pop()
      }
      return
    }
    if (!chatMessages.value[replyIdx]?.content) {
      chatMessages.value.pop()
    }
    chatError.value = err.message
  } finally {
    chatLoading.value = false
    chatAbort = null
  }
}

async function copyReply(content, idx) {
  try {
    await navigator.clipboard.writeText(content)
    copiedIndex.value = idx
    setTimeout(() => {
      if (copiedIndex.value === idx) copiedIndex.value = -1
    }, 1500)
  } catch {
    /* ignore */
  }
}

function clearChat() {
  abortChat()
  chatMessages.value = []
  chatError.value = ''
}

onUnmounted(() => {
  abortChat()
})

defineExpose({ reset })
</script>

<template>
  <div class="tab-pane">
    <div class="summary-head">
      <h2>AI 对话追问</h2>
      <span class="pro-item chat-pro-tag">VIP 权益</span>
      <button v-if="isVip && chatMessages.length" class="btn btn-ghost summary-copy" @click="clearChat">清空对话</button>
    </div>
    <template v-if="!isVip">
      <p class="chat-lock-tip">AI 对话追问为 VIP 权益：开通后可基于本视频的字幕与总结连续追问，深入任何细节。</p>
      <div class="redeem-row">
        <button v-if="!loggedIn" class="btn btn-primary" @click="emit('open-auth', 'login')">登录后开通 VIP</button>
        <button v-else class="btn btn-primary" :disabled="paying" @click="emit('buy-vip')">{{ paying ? '跳转中…' : '开通 VIP · ¥9.9/月' }}</button>
      </div>
    </template>
    <template v-else>
      <div v-if="!chatMessages.length" class="chat-quick-prompts">
        <span class="chat-quick-label">快捷追问：</span>
        <button v-for="p in quickPrompts" :key="p" type="button" class="chat-prompt-chip" @click="sendChat(p)">
          {{ p }}
        </button>
      </div>
      <div ref="chatLogEl" class="chat-log">
        <div v-for="(m, i) in chatMessages" :key="i" class="chat-msg" :class="m.role">
          <div v-if="m.role === 'user'" class="chat-bubble">{{ m.content }}</div>
          <div v-else class="chat-bubble chat-bubble-md">
            <div v-if="m.content" v-html="renderSafeMarkdown(m.content)"></div>
            <span v-else class="typing">思考中…</span>
            <span v-if="chatLoading && i === chatMessages.length - 1" class="streaming-cursor" aria-hidden="true"></span>
            <button
              v-if="m.content && (!chatLoading || i < chatMessages.length - 1)"
              type="button"
              class="chat-copy-btn"
              @click="copyReply(m.content, i)"
            >
              {{ copiedIndex === i ? '已复制' : '复制' }}
            </button>
          </div>
        </div>
      </div>
      <div v-if="chatError" class="error-tip summary-error">{{ chatError }}</div>
      <div class="chat-input-row">
        <input
          v-model="chatInput"
          class="redeem-input"
          placeholder="就这个视频继续追问，如：视频里如何解决过拟合？"
          @keyup.enter="sendChat()"
        />
        <button v-if="chatLoading" class="btn btn-ghost" @click="abortChat">停止</button>
        <button v-else class="btn btn-primary" :disabled="!chatInput.trim()" @click="sendChat()">发送</button>
      </div>
    </template>
  </div>
</template>
