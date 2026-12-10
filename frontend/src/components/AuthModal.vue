<script setup>
import { ref, watch } from 'vue'

const props = defineProps({
  open: Boolean,
  mode: { type: String, default: 'login' },
})

const emit = defineEmits(['close', 'update:mode', 'success'])

const email = ref('')
const password = ref('')
const errorMsg = ref('')
const busy = ref(false)

watch(
  () => props.open,
  (val) => {
    if (val) {
      errorMsg.value = ''
      password.value = ''
    }
  }
)

function switchMode(next) {
  emit('update:mode', next)
  errorMsg.value = ''
}

async function submitAuth() {
  const e = email.value.trim()
  const p = password.value
  if (!e || !p) {
    errorMsg.value = '请输入邮箱和密码'
    return
  }
  busy.value = true
  errorMsg.value = ''
  try {
    const res = await fetch(props.mode === 'register' ? '/api/register' : '/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: e, password: p }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data.detail || (props.mode === 'register' ? '注册失败' : '登录失败'))
    password.value = ''
    emit('success', {
      token: data.token,
      message: props.mode === 'register' ? '注册成功，已自动登录' : '登录成功',
    })
  } catch (err) {
    errorMsg.value = err.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div v-if="open" class="ops-overlay" @click.self="emit('close')">
    <div class="ops-modal card auth-modal">
      <div class="ops-head">
        <h3>{{ mode === 'register' ? '注册账号' : '登录账号' }}</h3>
        <button class="ops-close" @click="emit('close')" aria-label="关闭">×</button>
      </div>
      <div class="auth-tabs">
        <button type="button" :class="{ active: mode === 'login' }" @click="switchMode('login')">登录</button>
        <button type="button" :class="{ active: mode === 'register' }" @click="switchMode('register')">注册</button>
      </div>
      <div class="ops-field">
        <label class="ops-label">邮箱</label>
        <input v-model="email" class="auth-input" type="email" autocomplete="email" placeholder="you@example.com" @keyup.enter="submitAuth" />
      </div>
      <div class="ops-field">
        <label class="ops-label">密码</label>
        <input v-model="password" class="auth-input" type="password" :autocomplete="mode === 'register' ? 'new-password' : 'current-password'" placeholder="至少 6 位" @keyup.enter="submitAuth" />
      </div>
      <div v-if="errorMsg" class="error-tip summary-error">{{ errorMsg }}</div>
      <div class="ops-actions">
        <button class="btn btn-primary auth-submit" :disabled="busy" @click="submitAuth">
          {{ busy ? '处理中…' : (mode === 'register' ? '注册并登录' : '登录') }}
        </button>
      </div>
      <p class="auth-note">
        <template v-if="mode === 'register'">注册即表示同意服务条款与隐私政策。</template>
        <template v-else>还没有账号？<a href="#" @click.prevent="switchMode('register')">免费注册</a></template>
      </p>
    </div>
  </div>
</template>
