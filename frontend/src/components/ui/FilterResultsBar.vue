<script setup lang="ts">
import { computed } from 'vue'
import Icon from '@/components/Icon.vue'

const props = defineProps<{
  count: number
}>()

defineEmits<{
  (e: 'reset'): void
}>()

const resultWord = computed(() => {
  const mod100 = props.count % 100
  const mod10 = props.count % 10
  if (mod100 >= 11 && mod100 <= 14) return 'результатов'
  if (mod10 === 1) return 'результат'
  if (mod10 >= 2 && mod10 <= 4) return 'результата'
  return 'результатов'
})
</script>

<template>
  <div class="filter-results-bar">
    <p class="filter-results-text" role="status" aria-live="polite">
      Показано <strong>{{ count }}</strong> {{ resultWord }} с применёнными фильтрами
    </p>
    <button
      class="btn btn-ghost btn-sm filter-results-reset"
      type="button"
      aria-label="Сбросить фильтры"
      @click="$emit('reset')"
    >
      <Icon name="x" :size="16" />
      <span>Сбросить фильтры</span>
    </button>
  </div>
</template>
