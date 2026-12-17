<script setup lang="ts">
// Горизонтальные вкладки в стиле репозиториев GitHub: подчёркивание активной
// вкладки снизу. Состояние контролируется родителем (v-model по ключу вкладки).
defineProps<{
  tabs: Array<{ key: string; label: string }>
}>()
const active = defineModel<string>({ required: true })
</script>

<template>
  <nav class="tab-nav" role="tablist">
    <button
      v-for="tab in tabs"
      :key="tab.key"
      type="button"
      role="tab"
      class="tab-nav-item"
      :class="{ 'tab-nav-item-active': active === tab.key }"
      :aria-selected="active === tab.key"
      @click="active = tab.key"
    >
      {{ tab.label }}
    </button>
  </nav>
</template>
