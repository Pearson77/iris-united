<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'

// Единая вёрстка страниц статус-кодов (403 / 404 / 502): крупная цифра акцентным
// цветом, русская подпись и одно действие. Все три страницы отличаются только
// пропсами, поэтому разметка живёт здесь, а не копируется по вьюхам.
const props = defineProps<{
  code: number | string
  title: string
  description?: string
  /**
   * `back` — «Назад» к предыдущей странице (403/404). Кнопка появляется только если
   * переход действительно был; иначе показываем «На главную».
   * `reload` — «Обновить» (502): полная перезагрузка с главной, то есть повторная
   * попытка достучаться до сервера.
   */
  action: 'back' | 'reload'
}>()

const router = useRouter()

// Была ли предыдущая запись в истории этой вкладки. vue-router кладёт в
// history.state.back путь, с которого пришли; на прямом заходе по ссылке его нет.
const canGoBack = computed(() => {
  const state = window.history.state as { back?: string | null } | null
  return typeof state?.back === 'string' && state.back.length > 0
})

const showBack = computed(() => props.action === 'back' && canGoBack.value)

function goHome() {
  router.push('/')
}

// Именно перезагрузка страницы, а не router.push: смысл кнопки на 502 — сходить на
// сервер заново. Если он поднялся, приложение стартует с главной как обычно.
function reloadToHome() {
  window.location.href = '/'
}
</script>

<template>
  <div class="status-page">
    <div class="status-card">
      <div class="status-code">{{ code }}</div>
      <h1 class="status-title">{{ title }}</h1>
      <p v-if="description" class="status-text">{{ description }}</p>
      <div class="action-row">
        <button v-if="showBack" class="btn btn-primary" type="button" @click="router.back()">
          <Icon name="arrow-left" :size="18" />
          <span>Назад</span>
        </button>
        <button v-else-if="action === 'reload'" class="btn btn-primary" type="button" @click="reloadToHome">
          <Icon name="refresh" :size="18" />
          <span>Обновить</span>
        </button>
        <button v-else class="btn btn-primary" type="button" @click="goHome">
          <Icon name="home" :size="18" />
          <span>На главную</span>
        </button>
      </div>
    </div>
  </div>
</template>
