<template>
  <span class="metric-delta" :data-tone="tone">
    <slot />
  </span>
</template>

<script setup lang="ts">
// Бейдж изменения показателя: рост / падение / без динамики.
//
// Цвета намеренно взяты из статусных токенов, а не из акцента: «вырос» должен
// читаться одинаково при любой цветовой схеме бренда (см. useScheme).
defineProps<{
  tone?: 'positive' | 'negative' | 'neutral'
}>()
</script>

<style scoped>
.metric-delta {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 0.88rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  color: var(--muted);
}
.metric-delta[data-tone='positive'] {
  color: var(--success);
}
.metric-delta[data-tone='negative'] {
  color: var(--danger);
}
/* Стрелку рисуем через ::before, чтобы вызывающий код передавал только число. */
.metric-delta[data-tone='positive']::before {
  content: "▲";
  font-size: 0.72em;
}
.metric-delta[data-tone='negative']::before {
  content: "▼";
  font-size: 0.72em;
}
</style>
