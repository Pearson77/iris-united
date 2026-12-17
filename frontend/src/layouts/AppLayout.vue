<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch, watchEffect } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useDialogsStore } from '@/stores/dialogs'
import { useTheme } from '@/composables/useTheme'
import { useBreakpoint } from '@/composables/useBreakpoint'
import { useBackNavigation } from '@/composables/useBackNavigation'
import { usePlatform } from '@/composables/usePlatform'
import { breadcrumbTitleFor } from '@/composables/useBreadcrumbTitle'
import { roleLabel } from '@/utils/roleLabel'
import Icon from '@/components/Icon.vue'
import BrandMark from '@/components/BrandMark.vue'
import MobileTabBar from '@/components/ui/MobileTabBar.vue'
import HeaderNavigation from '@/components/ui/HeaderNavigation.vue'
import {
  activeMenuName,
  breadcrumbsFor,
  getNode,
  sectionForRoute,
  sectionHasSidebar,
  sectionInMiniApp,
  sectionLabel,
  sidebarSectionsFor,
  visibleHeaderTabs,
  visibleSections,
  type AccessKey,
  type NavItem,
} from '@/config/navigation'

const auth = useAuthStore()
const dialogs = useDialogsStore()
const route = useRoute()
const router = useRouter()
const { isDark, toggleTheme } = useTheme()
const { isPhone: isPhoneWidth, isCompact } = useBreakpoint()
const { target: backTarget, goBack } = useBackNavigation()
const { isMiniApp, bridge } = usePlatform()

// Мини-приложение всегда в телефонной раскладке: окно мессенджера бывает шире
// 760px (планшет, Telegram Desktop), а шапки с вкладками там нет — навигация
// держится только на таб-баре.
const isPhone = computed(() => isPhoneWidth.value || isMiniApp.value)

// Метка на вкладке «Диалоги» должна гореть в любом разделе, а не только в самой
// переписке, поэтому шапка держит собственную подписку на поток событий. Поток
// у страницы один: store раздаёт одно соединение всем, кто его слушает.
let unsubscribeDialogs: (() => void) | null = null
watch(
  () => auth.canViewDialogs as boolean,
  (allowed) => {
    if (allowed && unsubscribeDialogs === null) {
      void dialogs.loadAdminHelpFlag()
      unsubscribeDialogs = dialogs.subscribe()
    } else if (!allowed && unsubscribeDialogs !== null) {
      unsubscribeDialogs()
      unsubscribeDialogs = null
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => {
  unsubscribeDialogs?.()
  unsubscribeDialogs = null
})

const can = (key: AccessKey) => auth[key] as boolean

const currentSection = computed(() => sectionForRoute(route.name as string | undefined))
// В мини-приложении — только разделы, доступные внутри мессенджера.
const tabs = computed(() =>
  visibleHeaderTabs(can).filter((tab) => !isMiniApp.value || sectionInMiniApp(tab.key)),
)
const userSectionTabs = computed(() => tabs.value.filter((tab) => tab.key === 'admin'))
const showSidebar = computed(() => sectionHasSidebar(currentSection.value))
const sidebarSections = computed(() =>
  showSidebar.value ? visibleSections(sidebarSectionsFor(currentSection.value), can) : [],
)
const activeItem = computed(() => activeMenuName(route.name as string | undefined))
const breadcrumbs = computed(() =>
  breadcrumbsFor(
    route.name as string | undefined,
    route.params,
    breadcrumbTitleFor(route.fullPath),
  ),
)

function isItemActive(item: NavItem): boolean {
  return item.name === activeItem.value
}

// --- Телефон ---
// Вместо вкладок хедера — нижний таб-бар, вместо сайдбара — лента подменю под
// шапкой, вместо хлебных крошек — стрелка «назад» к родительскому экрану.
const routeNode = computed(() => getNode(route.name as string | undefined))
const showTabBar = computed(() => isPhone.value && !routeNode.value?.immersive)
const headerLabel = computed(() => sectionLabel(route.name as string | undefined))
const sectionNavItems = computed(() => sidebarSections.value.flatMap((section) => section.items))
// На карточке ленты нет: там стрелка «назад», а соседние пункты раздела с
// карточкой не связаны.
const showSectionStrip = computed(
  () => isPhone.value && showSidebar.value && !backTarget.value && sectionNavItems.value.length > 1,
)

// Класс на <html>, а не на оболочке: уведомления и листы телепортируются в <body>,
// и отступ от таб-бара (--chrome-bottom) нужен и им.
watchEffect(() => {
  document.documentElement.classList.toggle('has-tabbar', showTabBar.value)
})
onBeforeUnmount(() => document.documentElement.classList.remove('has-tabbar'))

// Активный пункт ленты может оказаться за правым краем — докручиваем его в центр.
const sectionStrip = ref<HTMLElement | null>(null)
watch(
  [() => route.fullPath, showSectionStrip],
  async () => {
    if (!showSectionStrip.value) return
    await nextTick()
    sectionStrip.value
      ?.querySelector('.section-strip-link-active')
      ?.scrollIntoView({ block: 'nearest', inline: 'center' })
  },
  { immediate: true },
)

// --- Мини-приложение мессенджера ---
// Заголовок, кнопку закрытия и «Назад» рисует сам мессенджер, поэтому своей шапки
// нет: остаётся только лента подменю раздела, если она есть. «Назад» — системная
// кнопка мессенджера с той же целью, что у стрелки в шапке.
const showHeaderBar = computed(() => !isMiniApp.value)
const showHeader = computed(() => showHeaderBar.value || showSectionStrip.value)

watchEffect((onCleanup) => {
  const current = bridge.value
  if (!current) return
  if (!backTarget.value) {
    current.backButton.hide()
    return
  }
  current.backButton.show()
  onCleanup(current.backButton.onClick(goBack))
})

// Мессенджер закрывает мини-приложение свайпом вниз или крестиком. В редакторе
// рассылки или шаблона это стоило бы набранного текста — просим подтверждение.
watchEffect(() => {
  const node = routeNode.value
  bridge.value?.setClosingConfirmation(Boolean(node?.immersive && node.section === 'communications'))
})

onBeforeUnmount(() => {
  bridge.value?.backButton.hide()
  bridge.value?.setClosingConfirmation(false)
})

// Меню пользователя и drawer сайдбара (планшет).
const menuOpen = ref(false)
const mobileNavOpen = ref(false)
const userMenuTrigger = ref<HTMLButtonElement | null>(null)
const userMenu = ref<HTMLElement | null>(null)
const sidebarTrigger = ref<HTMLButtonElement | null>(null)
const sidebarPanel = ref<HTMLElement | null>(null)
const pageMain = ref<HTMLElement | null>(null)
const headerNavigation = ref<InstanceType<typeof HeaderNavigation> | null>(null)

async function toggleUserMenu() {
  menuOpen.value = !menuOpen.value
  if (!menuOpen.value) return
  await nextTick()
  userMenu.value?.querySelector<HTMLElement>('[role="menuitem"]')?.focus()
}

function closeUserMenu(restoreFocus = false) {
  if (!menuOpen.value) return
  menuOpen.value = false
  if (restoreFocus) void nextTick(() => userMenuTrigger.value?.focus())
}

async function toggleMobileNav() {
  mobileNavOpen.value = !mobileNavOpen.value
  if (!mobileNavOpen.value) return
  menuOpen.value = false
  await nextTick()
  const active = sidebarPanel.value?.querySelector<HTMLElement>('.router-link-active')
  const first = sidebarPanel.value?.querySelector<HTMLElement>('.sidebar-link')
  ;(active ?? first)?.focus()
}

function closeMobileNav(restoreFocus = false) {
  if (!mobileNavOpen.value) return
  mobileNavOpen.value = false
  if (restoreFocus) void nextTick(() => sidebarTrigger.value?.focus())
}

function onShellKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (menuOpen.value) {
      event.preventDefault()
      closeUserMenu(true)
    } else if (mobileNavOpen.value) {
      event.preventDefault()
      closeMobileNav(true)
    }
    return
  }

  if (event.key !== 'Tab' || !mobileNavOpen.value || !isCompact.value) return
  const focusable = Array.from(
    sidebarPanel.value?.querySelectorAll<HTMLElement>('a[href], button:not(:disabled), [tabindex]:not([tabindex="-1"])') ?? [],
  )
  if (!focusable.length) return
  const first = focusable[0]
  const last = focusable[focusable.length - 1]
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

function onUserMenuFocusout(event: FocusEvent) {
  const next = event.relatedTarget as Node | null
  const container = event.currentTarget as HTMLElement | null
  if (next && !container?.contains(next)) closeUserMenu()
}

watch(
  () => route.fullPath,
  () => {
    menuOpen.value = false
    mobileNavOpen.value = false
  },
)

// Query-параметры здесь хранят поиск и фильтры, а список и открытый диалог
// используют разные маршруты с одним и тем же экраном. Переносим фокус только
// когда RouterView действительно меняет компонент страницы.
watch(
  () => routeNode.value?.component,
  async () => {
    await nextTick()
    pageMain.value?.focus({ preventScroll: true })
  },
)

watch(isCompact, (compact) => {
  if (!compact) mobileNavOpen.value = false
})

async function handleLogout() {
  menuOpen.value = false
  await auth.logout()
  router.push({ name: 'login' })
}
</script>

<template>
  <div
    class="app-shell"
    :class="{ 'app-shell-phone': isPhone, 'app-shell-bare': !showHeaderBar, 'app-shell-headless': !showHeader }"
    @keydown="onShellKeydown"
  >
    <a class="skip-link" href="#main-content">К основному содержимому</a>
    <header v-if="showHeader" class="app-header">
      <div v-if="showHeaderBar" class="app-header-inner">
        <div class="app-header-side app-header-left">
          <template v-if="isPhone">
            <button
              v-if="backTarget"
              class="app-back"
              type="button"
              :aria-label="`Назад: ${backTarget.label}`"
              @click="goBack"
            >
              <Icon name="arrow-left" :size="20" />
              <span class="app-back-label">{{ backTarget.label }}</span>
            </button>
            <RouterLink v-else to="/" class="app-logo" aria-label="На главную">
              <BrandMark class="app-logo-mark" :size="32" />
              <span class="app-header-title">{{ headerLabel }}</span>
            </RouterLink>
          </template>

          <template v-else>
            <RouterLink to="/" class="app-logo" aria-label="На главную">
              <BrandMark class="app-logo-mark" :size="34" />
              <span class="app-logo-text">ИРИС</span>
            </RouterLink>

            <button
              v-if="showSidebar"
              ref="sidebarTrigger"
              class="icon-btn app-header-burger"
              type="button"
              aria-label="Меню раздела"
              aria-controls="section-sidebar"
              :aria-expanded="mobileNavOpen"
              @click="toggleMobileNav"
            >
              <Icon name="menu" :size="19" />
            </button>
          </template>
        </div>

        <HeaderNavigation
          v-if="!isPhone"
          ref="headerNavigation"
          :tabs="tabs"
          :can="can"
          :active-section="currentSection"
          :dialogs-alert="dialogs.adminHelpPending"
        />

        <div class="app-header-actions app-header-side app-header-right">
          <button
            v-if="!isPhone"
            class="icon-btn"
            type="button"
            aria-label="Переключить тему"
            @click="toggleTheme"
          >
            <Icon :name="isDark ? 'sun' : 'moon'" :size="18" />
          </button>

          <div class="app-user" @focusout="onUserMenuFocusout">
            <button
              ref="userMenuTrigger"
              type="button"
              class="app-user-trigger"
              :aria-expanded="menuOpen"
              aria-controls="user-menu"
              aria-haspopup="menu"
              aria-label="Меню пользователя"
              @click="toggleUserMenu"
            >
              <span class="app-user-avatar">
                <img v-if="auth.avatarUrl" :src="auth.avatarUrl" alt="" />
                <template v-else>{{ auth.avatarInitials }}</template>
              </span>
              <span class="app-user-copy">
                <span class="app-user-name">{{ auth.displayName }}</span>
                <span v-if="auth.highestRole" class="app-user-role">{{ auth.highestRoleName || roleLabel(auth.highestRole) }}</span>
              </span>
              <Icon name="chevron-down" :size="16" class="app-user-caret" />
            </button>

            <template v-if="menuOpen">
              <div class="app-user-backdrop" aria-hidden="true" @click="closeUserMenu(true)"></div>
              <div id="user-menu" ref="userMenu" class="user-menu" role="menu">
                <div v-if="isPhone" class="user-menu-identity">
                  <span class="app-user-name">{{ auth.displayName }}</span>
                  <span v-if="auth.highestRole" class="app-user-role">{{ auth.highestRoleName || roleLabel(auth.highestRole) }}</span>
                </div>
                <RouterLink to="/me" class="user-menu-item" role="menuitem">
                  <Icon name="user-shield" :size="16" /><span>Профиль</span>
                </RouterLink>
                <RouterLink to="/settings" class="user-menu-item" role="menuitem">
                  <Icon name="settings" :size="16" /><span>Настройки</span>
                </RouterLink>
                <!-- На телефоне кнопке темы нет места в шапке — она живёт здесь. -->
                <button
                  v-if="isPhone"
                  type="button"
                  class="user-menu-item"
                  role="menuitem"
                  @click="toggleTheme"
                >
                  <Icon :name="isDark ? 'sun' : 'moon'" :size="16" />
                  <span>{{ isDark ? 'Светлая тема' : 'Тёмная тема' }}</span>
                </button>
                <RouterLink
                  v-for="tab in userSectionTabs"
                  :key="tab.key"
                  :to="tab.to"
                  class="user-menu-item"
                  role="menuitem"
                  @click="closeUserMenu()"
                >
                  <Icon :name="tab.icon" :size="16" /><span>{{ tab.label }}</span>
                </RouterLink>
                <div class="user-menu-sep"></div>
                <button type="button" class="user-menu-item user-menu-danger" role="menuitem" @click="handleLogout">
                  <Icon name="log-out" :size="16" /><span>Выйти</span>
                </button>
              </div>
            </template>
          </div>
        </div>
      </div>

      <nav
        v-if="showSectionStrip"
        ref="sectionStrip"
        class="section-strip"
        aria-label="Навигация раздела"
      >
        <RouterLink
          v-for="item in sectionNavItems"
          :key="item.to"
          :to="item.to"
          class="section-strip-link"
          active-class=""
          exact-active-class=""
          :class="{ 'section-strip-link-active': isItemActive(item) }"
          :aria-current="isItemActive(item) ? 'page' : undefined"
        >
          {{ item.label }}
        </RouterLink>
      </nav>
    </header>

    <div class="app-body" :class="{ 'app-body-plain': !showSidebar || isPhone }">
      <template v-if="showSidebar && !isPhone">
        <div v-if="mobileNavOpen" class="sidebar-overlay" aria-hidden="true" @click="closeMobileNav(true)"></div>
        <aside
          id="section-sidebar"
          ref="sidebarPanel"
          class="sidebar"
          :class="{ 'sidebar-open': mobileNavOpen }"
          :aria-hidden="isCompact && !mobileNavOpen ? 'true' : undefined"
          :inert="isCompact && !mobileNavOpen ? true : undefined"
        >
          <nav class="sidebar-nav" aria-label="Навигация раздела" @click="closeMobileNav()">
            <template v-for="(section, i) in sidebarSections" :key="section.title ?? `top-${i}`">
              <div v-if="section.title" class="sidebar-section-title">{{ section.title }}</div>
              <RouterLink
                v-for="item in section.items"
                :key="item.to"
                :to="item.to"
                class="sidebar-link"
                active-class=""
                exact-active-class=""
                :class="{ 'router-link-active': isItemActive(item) }"
              >
                <Icon :name="item.icon || 'list'" :size="18" />
                <span>{{ item.label }}</span>
              </RouterLink>
            </template>
          </nav>
        </aside>
      </template>

      <main
        id="main-content"
        ref="pageMain"
        class="page-shell"
        :class="{ 'page-shell-fill': routeNode?.fullHeight }"
        tabindex="-1"
      >
        <nav v-if="!isPhone && breadcrumbs.length > 1" class="breadcrumb" aria-label="Хлебные крошки">
          <template v-for="(crumb, index) in breadcrumbs" :key="`${crumb.label}-${index}`">
            <Icon v-if="index > 0" name="chevron-right" :size="14" class="breadcrumb-separator" />
            <button
              v-if="crumb.action === 'services'"
              type="button"
              class="breadcrumb-link breadcrumb-action"
              aria-controls="header-services"
              @click="headerNavigation?.openServices()"
            >{{ crumb.label }}</button>
            <RouterLink v-else-if="crumb.to" :to="crumb.to" class="breadcrumb-link">
              {{ crumb.label }}
            </RouterLink>
            <strong v-else aria-current="page">{{ crumb.label }}</strong>
          </template>
        </nav>

        <RouterView v-slot="{ Component }">
          <KeepAlive :max="12">
            <component :is="Component" />
          </KeepAlive>
        </RouterView>
      </main>
    </div>

    <MobileTabBar
      v-if="showTabBar"
      :tabs="tabs"
      :active-section="currentSection"
      :dialogs-alert="dialogs.adminHelpPending"
    />
  </div>
</template>
