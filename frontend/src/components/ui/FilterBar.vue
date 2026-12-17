<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/ui/BottomSheet.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'

// Панель фильтров: поиск с debounce + слот для дополнительных фильтров.
// Родитель синхронизирует значения с URL (query-параметрами).
//
// На телефоне фильтры не помещаются в строку рядом с поиском и раньше вставали
// столбиком на пол-экрана над списком. Там они уходят в лист «Фильтры», а в
// строке остаются поиск и кнопка со счётчиком применённых фильтров
// (`activeCount` — сколько из них не в значении по умолчанию, считает родитель).
const props = withDefaults(
  defineProps<{
    search?: string
    searchPlaceholder?: string
    debounce?: number
    activeCount?: number
  }>(),
  { search: '', searchPlaceholder: 'Поиск...', debounce: 300, activeCount: 0 },
)

const emit = defineEmits<{
  (e: 'update:search', value: string): void
}>()

const { isPhone } = useBreakpoint()
const local = ref(props.search)
const sheetOpen = ref(false)
let timer: number | undefined

onBeforeUnmount(() => window.clearTimeout(timer))

watch(
  () => props.search,
  (value) => {
    if (value !== local.value) local.value = value
  },
)

// Лист не должен пережить переход на широкий экран (поворот планшета).
watch(isPhone, (phone) => {
  if (!phone) sheetOpen.value = false
})

function onInput() {
  window.clearTimeout(timer)
  timer = window.setTimeout(() => emit('update:search', local.value), props.debounce)
}
</script>

<template>
  <section class="filter-bar" :class="{ 'filter-bar-phone': isPhone }">
    <label class="field filter-search">
      <span class="field-label sr-only">Поиск</span>
      <span class="filter-search-wrap">
        <Icon name="search" :size="16" class="filter-search-icon" />
        <input
          class="input"
          type="search"
          enterkeyhint="search"
          :value="local"
          :placeholder="searchPlaceholder"
          @input="(e) => { local = (e.target as HTMLInputElement).value; onInput() }"
        />
      </span>
    </label>

    <template v-if="$slots.default">
      <div v-if="!isPhone" class="filter-controls">
        <slot />
      </div>

      <template v-else>
        <button
          class="btn btn-secondary filter-toggle"
          type="button"
          aria-haspopup="dialog"
          :aria-expanded="sheetOpen"
          :aria-label="activeCount ? `Фильтры, применено: ${activeCount}` : 'Фильтры'"
          @click="sheetOpen = true"
        >
          <Icon name="filter" :size="16" />
          <span>Фильтры</span>
          <span v-if="activeCount" class="filter-toggle-count" aria-hidden="true">{{ activeCount }}</span>
        </button>

        <!-- Фильтры применяются сразу, как и в строке на широком экране, поэтому
             кнопка внизу листа только закрывает его. -->
        <BottomSheet :open="sheetOpen" title="Фильтры" @close="sheetOpen = false">
          <div class="filter-sheet-controls">
            <slot />
          </div>
          <template #footer>
            <button class="btn btn-primary" type="button" @click="sheetOpen = false">Готово</button>
          </template>
        </BottomSheet>
      </template>
    </template>
  </section>
</template>
