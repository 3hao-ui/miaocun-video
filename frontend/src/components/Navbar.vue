<script setup>
defineProps({
  isLocalhost: Boolean,
  loggedIn: Boolean,
  isVip: Boolean,
  accountEmail: String,
  accountInitial: String,
  vipUntilText: String,
  summaryRemaining: { type: Number, default: null },
  accountMenu: Boolean,
  theme: { type: String, default: 'light' },
})

const emit = defineEmits([
  'scroll',
  'open-ops',
  'open-auth',
  'toggle-menu',
  'buy-vip',
  'logout',
  'toggle-theme',
])
</script>

<template>
  <header class="navbar">
    <div class="nav-left">
      <span class="nav-logo">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 3v12" /><path d="m7 10 5 5 5-5" /><path d="M4 21h16" />
        </svg>
      </span>
      <span class="nav-name">秒存视频</span>
      <span class="nav-tag">万能视频下载</span>
    </div>
    <nav class="nav-links">
      <a href="#features" @click.prevent="emit('scroll', 'features')">功能特性</a>
      <a href="#tutorial" @click.prevent="emit('scroll', 'tutorial')">使用教程</a>
      <a href="#pricing" @click.prevent="emit('scroll', 'pricing')">套餐价格</a>
    </nav>
    <div class="nav-right">
      <button
        class="theme-toggle"
        type="button"
        :title="theme === 'dark' ? '切换浅色模式' : '切换深色模式'"
        :aria-label="theme === 'dark' ? '切换浅色模式' : '切换深色模式'"
        @click="emit('toggle-theme')"
      >
        <svg v-if="theme === 'dark'" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2" /><path d="M12 20v2" /><path d="m4.93 4.93 1.41 1.41" /><path d="m17.66 17.66 1.41 1.41" /><path d="M2 12h2" /><path d="M20 12h2" /><path d="m6.34 17.66-1.41 1.41" /><path d="m19.07 4.93-1.41 1.41" />
        </svg>
        <svg v-else width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
        </svg>
      </button>
      <button v-if="isLocalhost" class="ops-gear" @click="emit('open-ops')" title="运营者工具（仅本机可见）" aria-label="运营者工具">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="3" />
          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
        </svg>
      </button>
      <button class="vip-pill" @click="emit('scroll', 'pricing')">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 2 2.9 6.3 6.9.8-5.1 4.7 1.4 6.8L12 17.2 5.9 20.6l1.4-6.8L2.2 9.1l6.9-.8z" /></svg>
        <span class="vip-text">开通 VIP</span>
      </button>
      <div class="account">
        <template v-if="!loggedIn">
          <button class="nav-login" @click="emit('open-auth', 'login')">登录</button>
          <button class="nav-register" @click="emit('open-auth', 'register')">免费注册</button>
        </template>
        <template v-else>
          <button class="avatar" @click.stop="emit('toggle-menu')">{{ accountInitial }}</button>
          <div v-if="accountMenu" class="account-menu" @click.stop>
            <div class="account-email">{{ accountEmail }}</div>
            <div v-if="isVip" class="account-vip">VIP 会员 · 到期 {{ vipUntilText }}</div>
            <div v-else class="account-vip">免费用户 · 今日 AI 总结剩余 {{ summaryRemaining }} 次</div>
            <button v-if="!isVip" class="account-upgrade" @click="emit('buy-vip')">开通 VIP · 无限 AI 总结</button>
            <button class="account-logout" @click="emit('logout')">退出登录</button>
          </div>
        </template>
      </div>
    </div>
  </header>
</template>
