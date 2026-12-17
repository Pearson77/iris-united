<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/ui/BottomSheet.vue'
import { tabBarLayout, type HeaderTab, type Section } from '@/config/navigation'

// Нижний таб-бар телефона — замена вкладкам хедера, которым на узком экране негде
// стоять. Какие вкладки видны, решает тот же visibleHeaderTabs, что и для хедера:
// таб-бар ничего не знает о правах сам.
const props = defineProps<{
  tabs: HeaderTab[]
  activeSection: Section
  dialogsAlert: boolean
}>()

const route = useRoute()
const layout = computed(() => tabBarLayout(props.tabs))
const moreOpen = ref(false)
const moreActive = computed(() => layout.value.overflow.some((tab) => tab.key === props.activeSection))

watch(
  () => route.fullPath,
  () => {
    moreOpen.value = false
  },
)
</script>

<template>
  <nav class="mobile-tabbar" aria-label="Разделы">
    <RouterLink
      to="/"
      class="mobile-tab"
      active-class=""
      exact-active-class=""
      :class="{ 'mobile-tab-active': activeSection === 'home' }"
      :aria-current="activeSection === 'home' ? 'page' : undefined"
    >
      <Icon name="home" :size="22" />
      <span class="mobile-tab-label">Главная</span>
    </RouterLink>

    <RouterLink
      v-for="tab in layout.primary"
      :key="tab.key"
      :to="tab.to"
      class="mobile-tab"
      active-class=""
      exact-active-class=""
      :class="{ 'mobile-tab-active': tab.key === activeSection }"
      :aria-current="tab.key === activeSection ? 'page' : undefined"
    >
      <Icon :name="tab.icon" :size="22" />
      <span class="mobile-tab-label">{{ tab.shortLabel }}</span>
      <span
        v-if="tab.key === 'dialogs' && dialogsAlert"
        class="mobile-tab-alert"
        role="img"
        aria-label="В переписке вызвали администратора"
      ></span>
    </RouterLink>

    <button
      v-if="layout.overflow.length"
      class="mobile-tab"
      :class="{ 'mobile-tab-active': moreActive }"
      type="button"
      aria-haspopup="dialog"
      :aria-expanded="moreOpen"
      :aria-label="moreActive ? 'Ещё, текущий раздел находится в меню' : 'Ещё'"
      @click="moreOpen = true"
    >
      <Icon name="menu" :size="22" />
      <span class="mobile-tab-label">Ещё</span>
    </button>
  </nav>

  <BottomSheet :open="moreOpen" title="Разделы" @close="moreOpen = false">
    <nav class="sheet-list" aria-label="Остальные разделы">
      <RouterLink
        v-for="tab in layout.overflow"
        :key="tab.key"
        :to="tab.to"
        class="sheet-option"
        :class="{ 'is-selected': tab.key === activeSection }"
      >
        <Icon :name="tab.icon" :size="20" />
        <span class="sheet-option-label">{{ tab.label }}</span>
      </RouterLink>
    </nav>
  </BottomSheet>
</template>
