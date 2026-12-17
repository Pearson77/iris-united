<script setup lang="ts">
import { computed } from 'vue'
import type { EventSummary } from '@/api/events'

// Статус и приёмка в одной плашке. Раздельно они занимали бы в таблице две
// колонки и читались бы как два разных вопроса, хотя человека интересует один:
// «что с этим мероприятием прямо сейчас».
const props = defineProps<{ event: Pick<EventSummary, 'status' | 'status_title' | 'review_status' | 'review_title'> }>()

const badgeClass = computed(() => {
  if (props.event.review_status === 'rework') return 'badge-fail'
  if (props.event.review_status === 'accepted') return 'badge-pass'
  if (props.event.status === 'closed') return 'badge-pass'
  if (props.event.status === 'cancelled') return 'badge-inactive'
  if (props.event.status === 'held') return 'badge-scheduled'
  return 'badge-inactive'
})

// «Принято» и «На доработку» важнее статуса: они говорят о решении человека, а
// статус — о том, что собралось само.
const label = computed(() =>
  props.event.review_status === 'accepted' || props.event.review_status === 'rework'
    ? props.event.review_title
    : props.event.status_title,
)

const hint = computed(() =>
  props.event.review_status === 'pending' ? 'Ждёт приёмки' : '',
)
</script>

<template>
  <div class="status-cell">
    <span :class="badgeClass">{{ label }}</span>
    <span v-if="hint" class="status-hint">{{ hint }}</span>
  </div>
</template>

<style scoped>
.status-cell {
  /* inline: в мобильной карточке значение прижато вправо, как соседние. */
  display: inline-flex;
  flex-direction: column;
  gap: 3px;
  align-items: flex-start;
  min-width: 0;
}

.status-hint {
  font-size: 11.5px;
  color: var(--muted);
}
</style>
