<script setup>
defineProps({
  info: { type: Object, required: true },
  quality: { type: String, required: true },
  selectedDirect: { type: Object, default: null },
  task: { type: Object, default: null },
  statusText: { type: Object, required: true },
})

const emit = defineEmits(['update:quality', 'start-download', 'open-direct', 'save-file'])
</script>

<template>
  <aside class="card result">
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
          @click="emit('update:quality', q.key)"
        >
          {{ q.label }}<small v-if="q.size">{{ q.size }}</small>
        </button>
      </div>
      <div class="actions">
        <button class="btn btn-primary" :disabled="!!task && task.status !== 'done' && task.status !== 'error'" @click="emit('start-download')">
          下载到本地
        </button>
        <button
          class="btn btn-ghost"
          :disabled="!selectedDirect || selectedDirect.needs_headers"
          :title="!selectedDirect ? '该清晰度需服务端合并，仅支持代理下载' : (selectedDirect.needs_headers ? '该平台直链有防盗链校验，浏览器无法直接打开，请使用下载到本地' : '浏览器直接打开直链')"
          @click="emit('open-direct')"
        >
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
          <button class="btn btn-primary" @click="emit('save-file')">保存文件到设备</button>
        </div>
      </div>
    </div>
  </aside>
</template>
