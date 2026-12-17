<script lang="ts">
// RowAction вынесен в обычный <script> (в <script setup> export запрещён).
export interface RowAction {
  label: string
  onSelect: () => void
  danger?: boolean
  disabled?: boolean
}
</script>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onDeactivated, onMounted, ref, useId, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/ui/BottomSheet.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'

// Стандартное меню действий «⋯». Заменяет набор кнопок в ячейке таблицы, а с
// `icon="more-vertical"` — и кнопки в шапке профиля. На телефоне меню открывается
// листом снизу: пункты в нём крупные, и лист не упирается в край экрана.
const props = withDefaults(
  defineProps<{ actions: RowAction[]; icon?: string; title?: string; label?: string; disabled?: boolean }>(),
  { icon: 'list', title: 'Действия', disabled: false },
)

const { isPhone } = useBreakpoint()
const open = ref(false)
const root = ref<HTMLElement | null>(null)
const trigger = ref<HTMLButtonElement | null>(null)
const menu = ref<HTMLElement | null>(null)
const menuId = useId()
const menuStyle = ref<Record<string, string>>({})

function updatePosition() {
  const element = trigger.value
  if (!element || isPhone.value) return

  const rect = element.getBoundingClientRect()
  const gap = 4
  const estimatedHeight = Math.min(props.actions.length * 40 + 10, 260)
  const spaceBelow = window.innerHeight - rect.bottom
  const spaceAbove = rect.top
  const openUp = spaceBelow < estimatedHeight && spaceAbove > spaceBelow

  menuStyle.value = {
    right: `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`,
    maxWidth: `${Math.max(0, window.innerWidth - 16)}px`,
    maxHeight: `${Math.max(0, Math.round((openUp ? spaceAbove : spaceBelow) - gap - 8))}px`,
    overflowY: 'auto',
    ...(openUp
      ? { bottom: `${Math.round(window.innerHeight - rect.top + gap)}px` }
      : { top: `${Math.round(rect.bottom + gap)}px` }),
  }
}

async function openMenu(last = false) {
  if (props.disabled) return
  open.value = true
  updatePosition()
  window.addEventListener('scroll', updatePosition, true)
  window.addEventListener('resize', updatePosition)
  await nextTick()
  updatePosition()
  if (!isPhone.value) {
    const items = menu.value?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')
    const item = last ? items?.[items.length - 1] : items?.[0]
    item?.focus({ preventScroll: true })
  }
}

function closeMenu(refocus = false) {
  if (!open.value) return
  open.value = false
  window.removeEventListener('scroll', updatePosition, true)
  window.removeEventListener('resize', updatePosition)
  if (refocus) trigger.value?.focus({ preventScroll: true })
}

function toggle() {
  if (open.value) closeMenu()
  else openMenu()
}

function select(action: RowAction) {
  if (action.disabled) return
  closeMenu(true)
  action.onSelect()
}

function onTriggerKeydown(event: KeyboardEvent) {
  if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return
  event.preventDefault()
  void openMenu(event.key === 'ArrowUp')
}

function onMenuKeydown(event: KeyboardEvent) {
  if (event.key === 'Tab') {
    closeMenu(true)
    return
  }
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const items = [...(menu.value?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])]
  if (!items.length) return
  const index = items.indexOf(document.activeElement as HTMLButtonElement)
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
    : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
  items[next]?.focus()
}

function onEscape(event: KeyboardEvent) {
  if (event.key !== 'Escape' || !open.value || isPhone.value) return
  event.preventDefault()
  closeMenu(true)
}

function onDocClick(e: MouseEvent) {
  // Лист закрывается сам — по фону и крестику; тап по его заголовку не должен
  // считаться «кликом мимо меню».
  if (isPhone.value) return
  if (root.value && !root.value.contains(e.target as Node) && !menu.value?.contains(e.target as Node)) closeMenu()
}

watch(isPhone, () => closeMenu(true))
watch(() => props.disabled, (disabled) => { if (disabled) closeMenu() })
onDeactivated(() => closeMenu())
onMounted(() => {
  document.addEventListener('click', onDocClick)
  document.addEventListener('keydown', onEscape)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('keydown', onEscape)
  window.removeEventListener('scroll', updatePosition, true)
  window.removeEventListener('resize', updatePosition)
})
</script>

<template>
  <div ref="root" class="row-actions">
    <button
      ref="trigger"
      class="row-actions-trigger"
      :class="label ? 'btn btn-secondary btn-sm' : 'icon-btn'"
      type="button"
      :disabled="disabled"
      :aria-label="title"
      aria-haspopup="menu"
      :aria-expanded="open"
      :aria-controls="open ? menuId : undefined"
      @click.stop="toggle"
      @keydown="onTriggerKeydown"
    >
      <span v-if="label">{{ label }}</span>
      <Icon v-else :name="icon" :size="18" />
    </button>
    <BottomSheet v-if="isPhone" :open="open" :title="title" @close="closeMenu">
      <div :id="menuId" class="sheet-list" role="menu" :aria-label="title">
        <button
          v-for="action in actions"
          :key="action.label"
          class="sheet-option"
          :class="{ 'sheet-option-danger': action.danger }"
          type="button"
          role="menuitem"
          :disabled="action.disabled"
          @click.stop="select(action)"
        >
          <span class="sheet-option-label">{{ action.label }}</span>
        </button>
      </div>
    </BottomSheet>
    <Teleport v-else to="body">
      <div v-if="open" :id="menuId" ref="menu" class="row-actions-menu" role="menu" :aria-label="title" :style="menuStyle" @keydown="onMenuKeydown">
        <button
          v-for="action in actions"
          :key="action.label"
          class="row-actions-item"
          :class="{ 'row-actions-danger': action.danger }"
          type="button"
          role="menuitem"
          :disabled="action.disabled"
          @click.stop="select(action)"
        >
          {{ action.label }}
        </button>
      </div>
    </Teleport>
  </div>
</template>
