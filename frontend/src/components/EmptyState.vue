<script setup lang="ts">
defineProps<{ message?: string }>()
</script>

<template>
  <div class="empty-state panel" style="display: grid; place-items: center; color: var(--empty-text)">
    <slot>{{ message ?? 'Нет данных для отображения' }}</slot>
  </div>
</template>
