<script setup lang="ts">
defineProps<{ message?: string }>()
defineEmits<{ retry: [] }>()
</script>

<template>
  <div class="error-banner panel" role="alert">
    <slot>
      <span>{{ message }}</span>
      <button class="btn btn-danger btn-sm" type="button" @click="$emit('retry')">Повторить</button>
    </slot>
  </div>
</template>

<style scoped>
.error-banner {
  border-color: var(--error-border) !important;
  background: var(--error-bg) !important;
}
</style>
