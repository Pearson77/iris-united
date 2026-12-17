<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import { openExternal } from '@/platform'

// Экран, который внутри Telegram/MAX не открывается: таблицы оргструктуры,
// отчёты приёма и админка рассчитаны на большой экран. Предлагаем открыть тот же
// адрес в браузере, а не молча отказываем.
const route = useRoute()
const router = useRouter()

const target = computed(() => {
  const raw = route.query.from
  const from = Array.isArray(raw) ? raw[0] : raw
  // Только внутренний путь: параметр пришёл из адресной строки.
  return typeof from === 'string' && from.startsWith('/') && !from.startsWith('//') ? from : '/'
})

function openInBrowser() {
  openExternal(new URL(target.value, window.location.origin).toString())
}
</script>

<template>
  <div class="status-page">
    <div class="status-card">
      <span class="link-card-icon mini-app-unavailable-icon"><Icon name="monitor" :size="26" /></span>
      <h1 class="status-title">Этот раздел — в полной версии</h1>
      <p class="status-text">
        В мессенджере доступны диалоги и рассылки. Остальные разделы откройте в браузере —
        там они удобнее.
      </p>
      <div class="action-row">
        <button class="btn btn-primary" type="button" @click="openInBrowser">
          <Icon name="link" :size="18" />
          <span>Открыть в браузере</span>
        </button>
        <button class="btn btn-secondary" type="button" @click="router.push('/')">
          <Icon name="home" :size="18" />
          <span>На главную</span>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mini-app-unavailable-icon {
  width: 56px;
  height: 56px;
  margin-bottom: 4px;
}
</style>
