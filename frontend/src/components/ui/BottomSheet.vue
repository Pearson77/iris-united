<script lang="ts">
// Листы открываются друг поверх друга (выбор статуса внутри листа фильтров), а
// Escape слушают все сразу. Стек открытых листов общий на модуль, чтобы Escape
// закрывал только верхний.
const openSheets: symbol[] = []
</script>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import { lockScroll, unlockScroll } from '@/utils/scrollLock'

// Лист снизу — телефонная замена всплывающим панелям: выпадающему списку,
// календарю, меню действий, фильтрам, «Ещё» в таб-баре. Всплывающая панель у
// поля на узком экране упирается в края и в экранную клавиатуру, а лист всегда
// во всю ширину, у большого пальца и не зависит от того, где стоит поле.
const props = withDefaults(
  defineProps<{
    open: boolean
    title?: string
    ariaLabel?: string
  }>(),
  { title: '', ariaLabel: '' },
)

const emit = defineEmits<{ close: [] }>()

const panel = ref<HTMLElement | null>(null)
const sheetId = Symbol('sheet')
let locked = false
let returnFocus: HTMLElement | null = null

function onKeydown(event: KeyboardEvent) {
  if (openSheets.at(-1) !== sheetId) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopImmediatePropagation()
    emit('close')
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const controls = [...panel.value.querySelectorAll<HTMLElement>(
    'button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])',
  )].filter((element) => element.getClientRects().length && !element.closest('[inert]'))
  const first = controls[0]
  const last = controls.at(-1)
  const active = document.activeElement
  if (!first || !last) {
    event.preventDefault()
    panel.value.focus()
  } else if (event.shiftKey && (active === first || active === panel.value || !panel.value.contains(active))) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (active === last || !panel.value.contains(active))) {
    event.preventDefault()
    first.focus()
  }
}

function activate() {
  returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  if (!locked) {
    lockScroll()
    locked = true
  }
  if (!openSheets.includes(sheetId)) openSheets.push(sheetId)
  window.addEventListener('keydown', onKeydown)
  // Фокус внутрь листа: иначе Escape и скринридер остаются на странице под ним.
  void nextTick(() => {
    if (props.open && openSheets.at(-1) === sheetId) panel.value?.focus({ preventScroll: true })
  })
}

function deactivate() {
  const wasTop = openSheets.at(-1) === sheetId
  if (locked) {
    unlockScroll()
    locked = false
  }
  const index = openSheets.indexOf(sheetId)
  if (index >= 0) openSheets.splice(index, 1)
  window.removeEventListener('keydown', onKeydown)
  if (wasTop && returnFocus?.isConnected) {
    const target = returnFocus
    const closingPanel = panel.value
    void nextTick(() => {
      const active = document.activeElement
      if (target.isConnected && !target.closest('[inert]') &&
        (active === document.body || active === target || closingPanel?.contains(active))) {
        target.focus({ preventScroll: true })
      }
    })
  }
  returnFocus = null
}

watch(
  () => props.open,
  (open) => (open ? activate() : deactivate()),
  { immediate: true },
)

onBeforeUnmount(deactivate)
</script>

<template>
  <Teleport to="body">
    <Transition name="sheet">
      <div v-if="open" class="sheet-overlay" @click.self="emit('close')">
        <section
          ref="panel"
          class="sheet-panel"
          role="dialog"
          aria-modal="true"
          :aria-label="ariaLabel || title || undefined"
          tabindex="-1"
        >
          <div class="sheet-handle" aria-hidden="true"></div>
          <header v-if="title || $slots.header" class="sheet-head">
            <slot name="header">
              <h2 class="sheet-title">{{ title }}</h2>
            </slot>
            <button class="icon-btn sheet-close" type="button" aria-label="Закрыть" @click="emit('close')">
              <Icon name="x" :size="18" />
            </button>
          </header>
          <div class="sheet-body">
            <slot />
          </div>
          <footer v-if="$slots.footer" class="sheet-foot">
            <slot name="footer" />
          </footer>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>
