<script setup lang="ts">
defineProps<{ message?: string }>()
</script>

<template>
  <div class="loading-spinner">
    <svg class="spinner-icon" viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">
      <circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" stroke-width="3" stroke-dasharray="31.4 31.4" stroke-linecap="round" />
    </svg>
    <slot>{{ message ?? 'Загрузка...' }}</slot>
  </div>
</template>

<style scoped>
.loading-spinner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 22px;
  color: var(--muted);
}
.spinner-icon {
  animation: spin 0.8s linear infinite;
  color: var(--accent);
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
