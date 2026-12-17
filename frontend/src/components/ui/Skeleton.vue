<script setup lang="ts">
// Skeleton-состояния для списков и профилей. variant задаёт форму.
withDefaults(
  defineProps<{
    variant?: 'line' | 'block' | 'table' | 'profile'
    rows?: number
  }>(),
  { variant: 'line', rows: 6 },
)
</script>

<template>
  <div class="skeleton-wrap" aria-hidden="true">
    <template v-if="variant === 'table'">
      <div v-for="n in rows" :key="n" class="skeleton skeleton-row"></div>
    </template>
    <template v-else-if="variant === 'profile'">
      <div class="skeleton-profile">
        <div class="skeleton skeleton-avatar"></div>
        <div class="skeleton-profile-copy">
          <div class="skeleton skeleton-line" style="width: 40%"></div>
          <div class="skeleton skeleton-line" style="width: 25%"></div>
          <div class="skeleton skeleton-line" style="width: 55%"></div>
        </div>
      </div>
    </template>
    <template v-else-if="variant === 'block'">
      <div class="skeleton skeleton-block"></div>
    </template>
    <template v-else>
      <div v-for="n in rows" :key="n" class="skeleton skeleton-line"></div>
    </template>
  </div>
</template>
