<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import Icon from '@/components/Icon.vue'
import {
  activeMenuName,
  isServiceSection,
  serviceMenuFor,
  type AccessKey,
  type HeaderTab,
  type Section,
} from '@/config/navigation'

const props = defineProps<{
  tabs: HeaderTab[]
  can: (key: AccessKey) => boolean
  activeSection: Section
  dialogsAlert: boolean
}>()

const route = useRoute()
const structure = computed(() => props.tabs.find((tab) => tab.key === 'structure'))
const requests = computed(() => props.tabs.find((tab) => tab.key === 'requests'))
const columns = computed(() => serviceMenuFor(props.tabs, props.can))
const hasDialogs = computed(() => props.tabs.some((tab) => tab.key === 'dialogs'))
const servicesActive = computed(() => isServiceSection(props.activeSection))
const activeLink = computed(() => activeMenuName(route.name as string | undefined))
const open = ref(false)
const container = ref<HTMLElement | null>(null)
const trigger = ref<HTMLButtonElement | null>(null)
const panel = ref<HTMLElement | null>(null)

function onPointerEnter(event: PointerEvent) {
  if (event.pointerType === 'mouse') open.value = true
}

function onPointerLeave() {
  if (!container.value?.contains(document.activeElement)) open.value = false
}

function onFocusout(event: FocusEvent) {
  if (!container.value?.contains(event.relatedTarget as Node | null)) open.value = false
}

function onOutsidePointer(event: PointerEvent) {
  if (!container.value?.contains(event.target as Node)) open.value = false
}

async function focusFirstLink() {
  open.value = true
  await nextTick()
  panel.value?.querySelector<HTMLElement>('a[href]')?.focus()
}

defineExpose({ openServices: focusFirstLink })

function onEscape(event: KeyboardEvent) {
  if (!open.value) return
  event.preventDefault()
  event.stopPropagation()
  open.value = false
  trigger.value?.focus()
}

watch(() => route.fullPath, () => { open.value = false })
onMounted(() => document.addEventListener('pointerdown', onOutsidePointer))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onOutsidePointer))
</script>

<template>
  <nav class="app-tabs header-navigation" aria-label="Разделы">
    <RouterLink
      v-if="structure"
      :to="structure.to"
      class="app-tab"
      active-class=""
      exact-active-class=""
      :class="{ 'app-tab-active': activeSection === 'structure' }"
      :aria-current="activeSection === 'structure' ? 'page' : undefined"
    >{{ structure.label }}</RouterLink>

    <div
      ref="container"
      class="header-services"
      @pointerenter="onPointerEnter"
      @pointerleave="onPointerLeave"
      @focusout="onFocusout"
      @keydown.esc="onEscape"
    >
      <button
        ref="trigger"
        type="button"
        class="app-tab"
        :class="{ 'app-tab-active': servicesActive }"
        :aria-expanded="open"
        aria-controls="header-services"
        @click="open = !open"
        @keydown.down.prevent="focusFirstLink"
      >
        Сервисы
        <Icon name="chevron-down" :size="14" />
        <span
          v-if="dialogsAlert && hasDialogs"
          class="app-tab-alert"
          role="img"
          aria-label="В переписке вызвали администратора"
        ></span>
      </button>
      <div v-show="open" id="header-services" ref="panel" class="header-services-panel">
        <div
          class="header-services-grid"
          role="group"
          aria-label="Сервисы"
        >
          <div v-for="(column, index) in columns" :key="index" class="header-services-column">
            <section v-for="group in column" :key="group.key" class="header-services-group">
              <RouterLink
                :to="group.to"
                class="header-service-title"
                active-class=""
                exact-active-class=""
                :class="{ 'header-service-active': activeSection === group.key }"
                @click="open = false"
              >
                {{ group.label }}
                <span
                  v-if="group.key === 'dialogs' && dialogsAlert"
                  class="app-tab-alert"
                  role="img"
                  aria-label="В переписке вызвали администратора"
                ></span>
              </RouterLink>
              <ul v-if="group.links.length" class="header-services-links">
                <li v-for="link in group.links" :key="link.name">
                  <RouterLink
                    :to="link.to"
                    class="header-service-link"
                    active-class=""
                    exact-active-class=""
                    :class="{ 'header-service-active': activeLink === link.name }"
                    :aria-current="activeLink === link.name ? 'page' : undefined"
                    @click="open = false"
                  >{{ link.label }}</RouterLink>
                </li>
              </ul>
            </section>
          </div>
        </div>
      </div>
    </div>

    <RouterLink
      v-if="requests"
      :to="requests.to"
      class="app-tab"
      active-class=""
      exact-active-class=""
      :class="{ 'app-tab-active': activeSection === 'requests' }"
      :aria-current="activeSection === 'requests' ? 'page' : undefined"
    >{{ requests.label }}</RouterLink>

  </nav>
</template>

<style scoped>
.header-navigation { overflow: visible; flex-shrink: 0; }
.header-services { position: relative; display: flex; }
.header-services-panel {
  position: absolute;
  top: 100%;
  left: 50%;
  transform: translateX(-50%);
  width: max-content;
  max-width: calc(100vw - 32px);
  padding-top: 9px;
  z-index: 1;
}
.header-services-grid {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(150px, 210px);
  gap: 24px 16px;
  padding: 22px 28px 24px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface);
  max-height: calc(100dvh - var(--header-h) - 24px);
  overflow-y: auto;
}
.header-services-column { display: flex; flex-direction: column; gap: 18px; min-width: 0; }
/* Колонки разделены тонкой вертикальной чертой посередине промежутка. */
.header-services-column + .header-services-column { padding-left: 16px; border-left: 1px solid var(--border); }
.header-services-links {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 8px 0 0;
  padding: 0;
}
.header-service-title,
.header-service-link {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 4px 0;
  color: var(--heading);
  text-decoration: none;
  overflow-wrap: anywhere;
}
.header-service-title { display: block; font-weight: 700; }
.header-service-title .app-tab-alert { display: inline-block; margin-left: 6px; vertical-align: middle; }
.header-service-link { color: var(--text); font-weight: 400; }
.header-service-title:hover,
.header-service-link:hover { color: var(--accent-text); text-decoration: none; }
.header-service-title.header-service-active,
.header-service-link.header-service-active { color: var(--accent-text); }
@media (max-width: 1100px) {
  .header-services-grid { grid-auto-flow: row; grid-template-columns: repeat(3, minmax(150px, 210px)); }
  /* В сетке по три колонки у первой в ряду черты слева нет. */
  .header-services-column:nth-child(3n + 1) { padding-left: 0; border-left: 0; }
}
@media (max-width: 1100px) {
  .header-navigation { gap: 4px; }
  .header-navigation > .app-tab:first-child { white-space: normal; max-width: 150px; }
}
</style>
