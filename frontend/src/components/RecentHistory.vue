<script setup>
defineProps({
  items: { type: Array, default: () => [] },
  loggedIn: Boolean,
})

const emit = defineEmits(['select', 'remove'])
</script>

<template>
  <section v-if="items.length" class="history-strip">
    <div class="history-head">
      <span class="history-title">最近记录{{ loggedIn ? '（已云端同步）' : '（本机缓存）' }}</span>
    </div>
    <div class="history-list">
      <div v-for="item in items" :key="item.id || item.url" class="history-chip">
        <button type="button" class="history-pick" :title="item.url" @click="emit('select', item)">
          <span v-if="item.platform" class="history-platform">{{ item.platform }}</span>
          <span class="history-name">{{ item.title || item.url }}</span>
          <span v-if="item.summary_md" class="history-badge">含总结</span>
        </button>
        <button
          type="button"
          class="history-del"
          title="删除记录"
          aria-label="删除记录"
          @click.stop="emit('remove', item)"
        >×</button>
      </div>
    </div>
  </section>
</template>
