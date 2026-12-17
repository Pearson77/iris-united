<script setup lang="ts">
import { ref } from 'vue'

// Вертикальные вкладки сбоку от содержимого — для страниц-настроек, где разделов
// немного, но каждый большой. В отличие от `TabNav` (горизонтальная лента с
// подчёркиванием) пункты здесь без фона и рамок: активный выделяется только
// акцентной вертикальной полосой слева и цветом текста.
defineProps<{
  tabs: Array<{ key: string; label: string }>
}>()
const active = defineModel<string>({ required: true })
const tabButtons = ref<HTMLButtonElement[]>([])

function setTabButton(element: unknown, index: number) {
  if (element instanceof HTMLButtonElement) tabButtons.value[index] = element
}

function moveFocus(index: number) {
  const next = tabsLoop(index, tabButtons.value.length)
  const button = tabButtons.value[next]
  if (!button) return
  active.value = button.dataset.tabKey ?? active.value
  button.focus()
}

function tabsLoop(index: number, length: number) {
  return ((index % length) + length) % length
}

function onTabKeydown(event: KeyboardEvent, index: number) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowRight') {
    event.preventDefault()
    moveFocus(index + 1)
  } else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') {
    event.preventDefault()
    moveFocus(index - 1)
  } else if (event.key === 'Home') {
    event.preventDefault()
    moveFocus(0)
  } else if (event.key === 'End') {
    event.preventDefault()
    moveFocus(tabButtons.value.length - 1)
  }
}
</script>

<template>
  <nav class="side-tabs" role="tablist" aria-orientation="vertical">
    <button
      v-for="(tab, index) in tabs"
      :key="tab.key"
      :ref="(element) => setTabButton(element, index)"
      type="button"
      role="tab"
      :data-tab-key="tab.key"
      class="side-tab"
      :class="{ 'side-tab-active': active === tab.key }"
      :aria-selected="active === tab.key"
      :tabindex="active === tab.key ? 0 : -1"
      @click="active = tab.key"
      @keydown="onTabKeydown($event, index)"
    >
      {{ tab.label }}
    </button>
  </nav>
</template>

<style scoped>
.side-tabs {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.side-tab {
  position: relative;
  min-height: 38px;
  padding: 7px 10px;
  border: none;
  background: none;
  border-radius: var(--radius-xs);
  text-align: left;
  cursor: pointer;
  color: var(--muted);
  font-size: 0.92rem;
  font-weight: 500;
  transition: color 0.15s ease, background 0.15s ease;
}
.side-tab:hover {
  color: var(--heading);
  background: var(--surface-muted);
}
/* Полоса рисуется псевдоэлементом, а не рамкой: рамка сдвигала бы текст при
   переключении вкладки. */
.side-tab::before {
  content: '';
  position: absolute;
  left: -8px;
  top: 4px;
  bottom: 4px;
  width: 2px;
  border-radius: 2px;
  background: transparent;
}
.side-tab-active {
  color: var(--heading);
  font-weight: 600;
}
.side-tab-active::before {
  background: var(--accent);
}

@media (max-width: 860px) {
  /* На узком экране колонка не помещается — вкладки становятся строкой, а полоса
     переезжает под активный пункт. */
  .side-tabs {
    flex-direction: row;
    gap: 4px;
    overflow-x: auto;
    scrollbar-width: none;
    border-bottom: 1px solid var(--border);
  }
  .side-tabs::-webkit-scrollbar {
    display: none;
  }
  .side-tab {
    min-height: 44px;
    white-space: nowrap;
    border-radius: 0;
  }
  .side-tab::before {
    left: 0;
    right: 0;
    top: auto;
    bottom: -1px;
    width: auto;
    height: 2px;
  }
}
</style>
