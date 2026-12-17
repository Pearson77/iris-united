<script setup lang="ts">
import { useBreadcrumbTitle } from '@/composables/useBreadcrumbTitle'

// Единый заголовок страницы: название, необязательное описание и слот действий
// справа. Заменяет разрозненные <section class="page-header"> по экранам.
const props = defineProps<{
  title: string
  description?: string
}>()

useBreadcrumbTitle(() => props.title)
</script>

<template>
  <header class="page-header">
    <div class="page-header-copy">
      <div class="page-title-line">
        <h1 class="page-title">{{ title }}</h1>
        <slot name="title-tag" />
      </div>
      <p v-if="description" class="page-description table-note">{{ description }}</p>
      <slot name="description" />
    </div>
    <div v-if="$slots.actions" class="action-row page-header-actions">
      <slot name="actions" />
    </div>
  </header>
</template>

<style scoped>
/* Заголовок и тег (например, статус) в одну строку. */
.page-title-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
</style>
