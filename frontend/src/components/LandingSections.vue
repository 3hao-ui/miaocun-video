<script setup>
defineProps({
  isVip: Boolean,
  paying: Boolean,
})

const emit = defineEmits(['buy-vip'])
</script>

<template>
  <section id="features" class="features">
    <h2>为什么选择 <span class="accent">秒存视频</span> 视频下载器</h2>
    <p>简单、快速、强大的在线视频下载体验，支持 AI 智能总结</p>
    <div class="feature-grid">
      <div class="feature-card">
        <span class="feature-icon ic-blue">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /><path d="M2 12h20" /><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" /></svg>
        </span>
        <h3>支持 1800+ 平台</h3>
        <p>YouTube、Bilibili、抖音、TikTok、Twitter、Instagram 等全球主流平台</p>
      </div>
      <div class="feature-card">
        <span class="feature-icon ic-yellow">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 3 14h7l-1 8 10-12h-7l1-8z" /></svg>
        </span>
        <h3>极速解析下载</h3>
        <p>智能解析视频链接，自动匹配最优下载方式，速度先人一步</p>
      </div>
      <div class="feature-card">
        <span class="feature-icon ic-green">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="7" y="2" width="10" height="20" rx="2.5" /><path d="M11 18h2" /></svg>
        </span>
        <h3>手机也能用</h3>
        <p>完美适配手机浏览器，随时随地，想下就下，无需安装任何 App</p>
      </div>
      <div class="feature-card">
        <span class="feature-icon ic-purple">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="3" /><path d="m10 9 5 3-5 3V9z" /></svg>
        </span>
        <h3>多种清晰度</h3>
        <p>支持从 360p 到 4K 多种清晰度选择，满足不同场景需求</p>
      </div>
      <div class="feature-card">
        <span class="feature-icon ic-pink">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="7" width="14" height="12" rx="2" /><path d="M12 7V4" /><circle cx="12" cy="3" r="1" /><path d="M9 12h.01" /><path d="M15 12h.01" /><path d="M9 16h6" /></svg>
        </span>
        <h3>AI 视频总结</h3>
        <p>AI 实时流式生成摘要与思维导图，支持三格式字幕导出与对话追问</p>
      </div>
    </div>
  </section>

  <section id="tutorial" class="tutorial">
    <h2>使用教程</h2>
    <p>三步完成视频下载，无需安装任何软件</p>
    <div class="tutorial-steps">
      <div class="tut-step">
        <span class="tut-num">1</span>
        <h4>粘贴链接</h4>
        <p>复制任意平台视频分享链接，粘贴到首页输入框</p>
      </div>
      <div class="tut-step">
        <span class="tut-num">2</span>
        <h4>选择清晰度</h4>
        <p>解析后从 360P 到 4K 自由挑选，也可仅音频 MP3</p>
      </div>
      <div class="tut-step">
        <span class="tut-num">3</span>
        <h4>保存到本地</h4>
        <p>点击立即下载，完成后一键存到你的设备</p>
      </div>
    </div>
  </section>

  <section id="pricing" class="pricing">
    <h2>选择适合你的视频下载方案</h2>
    <p>免费版满足日常视频下载需求，VIP 解锁无限 AI 视频总结等全部高级功能</p>
    <div class="pricing-cards">
      <div class="price-card free">
        <h3>免费版</h3>
        <p class="price-sub">满足基础下载需求</p>
        <div class="price"><span>¥0</span><small>/永久</small></div>
        <ul class="price-list">
          <li><i class="ck free-ck">✓</i>无限次视频下载</li>
          <li><i class="ck free-ck">✓</i>支持 1800+ 平台</li>
          <li><i class="ck free-ck">✓</i>字幕导出（SRT / VTT / TXT）</li>
          <li><i class="ck free-ck">✓</i>每日 5 次 AI 思维导图</li>
          <li><i class="ck free-ck">✓</i>每日 3 次 AI 视频总结</li>
        </ul>
        <button class="price-btn current" disabled>当前方案</button>
      </div>
      <div class="price-card vip">
        <span class="price-badge">🔥 推荐</span>
        <h3>VIP 高级版</h3>
        <p class="price-sub">解锁全部功能，无限制使用</p>
        <div class="price"><span>¥9.9</span><small>/月</small><em>限时优惠</em></div>
        <ul class="price-list">
          <li><i class="ck vip-ck">✓</i>无限次 AI 视频总结</li>
          <li><i class="ck vip-ck">✓</i>AI 视频问答（对话追问）</li>
          <li><i class="ck vip-ck">✓</i>含免费版全部功能</li>
          <li><i class="ck vip-ck">✓</i>字幕下载 / 思维导图不限量</li>
          <li><i class="ck vip-ck">✓</i>专属客服优先支持</li>
        </ul>
        <button class="price-btn buy" :disabled="paying" @click="emit('buy-vip')">{{ isVip ? '续费 VIP' : (paying ? '跳转中…' : '开通 VIP') }}</button>
      </div>
    </div>
  </section>
</template>
