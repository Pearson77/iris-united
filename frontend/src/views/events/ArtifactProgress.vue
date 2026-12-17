<script setup lang="ts">
import { computed } from 'vue'
import type { EventSummary } from '@/api/events'

// «2 из 4» плюс четыре точки. Цифра отвечает на вопрос «сколько осталось», а
// точки с подсказкой — на вопрос «чего именно», не занимая места в таблице.
const props = defineProps<{
  event: Pick<EventSummary, 'artifacts_present' | 'artifacts_required' | 'missing_artifacts' | 'status'>
}>()

const complete = computed(
  () => props.event.artifacts_present >= props.event.artifacts_required,
)

const missingTitles = computed(() =>
  props.event.missing_artifacts.map((item) => item.title).join(', '),
)

const title = computed(() =>
  complete.value ? 'Все документы на месте' : `Не хватает: ${missingTitles.value}`,
)

const dots = computed(() =>
  Array.from({ length: props.event.artifacts_required }, (_, index) => ({
    index,
    filled: index < props.event.artifacts_present,
  })),
)
</script>

<template>
  <div class="artifacts" :title="title">
    <span class="artifacts-count" :class="{ complete }">
      {{ event.artifacts_present }}/{{ event.artifacts_required }}
    </span>
    <span class="artifacts-dots" aria-hidden="true">
      <i v-for="dot in dots" :key="dot.index" :class="{ filled: dot.filled, complete }" />
    </span>
    <span class="sr-only">{{ title }}</span>
  </div>
</template>

<style scoped>
.artifacts {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.artifacts-count {
  font-size: 12.5px;
  color: var(--muted);
  white-space: nowrap;
}

.artifacts-count.complete {
  color: var(--success);
  font-weight: 600;
}

.artifacts-dots {
  display: flex;
  gap: 4px;
}

.artifacts-dots i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--border-strong);
}

.artifacts-dots i.filled {
  background: var(--warning);
}

.artifacts-dots i.filled.complete {
  background: var(--success);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
