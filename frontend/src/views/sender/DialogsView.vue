<script setup lang="ts">
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch,
} from "vue"
import { useRoute, useRouter } from "vue-router"
import { useDialogsStore } from "@/stores/dialogs"
import { useCan } from "@/composables/useCan"
import { useAutoRefresh } from "@/composables/useAutoRefresh"
import PageHeader from "@/components/ui/PageHeader.vue"
import ErrorBanner from "@/components/ErrorBanner.vue"
import Icon from "@/components/Icon.vue"
import DialogList from "@/components/dialog/DialogList.vue"
import DialogFilters from "@/components/dialog/DialogFilters.vue"
import DialogThread from "@/components/dialog/DialogThread.vue"
import DialogRecipientPicker from "@/components/broadcast/DialogRecipientPicker.vue"
import type { DialogChannel, DialogComposerPayload } from "@/api/dialogs"
import { TELEGRAM_DIALOGS_ENABLED } from "@/config/channels"

// Переписка с ботом от лица бота: слева список собеседников, справа лента и поле
// ответа. Кого видно, решает бэкенд по собеседнику — куратор видит своих студентов,
// руководство кафедры — её людей.
const route = useRoute()
const router = useRouter()
const store = useDialogsStore()
const can = useCan()

// Поиск получателя идёт через ту же ручку, что и аудитория рассылки, и она закрыта
// правом `broadcasts.create.*`. Без него начать новую переписку не получится --
// кнопку в этом случае не показываем, чтобы не упереться в 403.
const canStartDialog = computed(() => can.canWriteDialogs() && can.canCreateBroadcast())

const error = ref("")
const search = ref("")
const onlyUnread = ref(false)
const onlyAdminHelp = ref(false)
const channel = ref<DialogChannel | null>(null)
// Раскладка: шире 900px слева колонка с заголовком и фильтрами, справа панель
// «список + переписка» до низа экрана. Уже — список и переписка становятся двумя
// экранами одного маршрута, а фильтры раскрываются полосой над списком по кнопке.
// Место фильтров в разметке разное, поэтому брейкпоинт нужен и скрипту; значение
// обязано совпадать с @media ниже.
const STACKED_QUERY = "(max-width: 900px)"
const stackedMedia = typeof window !== "undefined" && window.matchMedia ? window.matchMedia(STACKED_QUERY) : null
const stacked = ref(stackedMedia?.matches ?? false)
const onStackedChange = (event: MediaQueryListEvent) => {
  stacked.value = event.matches
}
stackedMedia?.addEventListener("change", onStackedChange)

const filtersOpen = ref(false)
const activeFilterCount = computed(
  () =>
    Number(onlyUnread.value || onlyAdminHelp.value) +
    Number(TELEGRAM_DIALOGS_ENABLED && channel.value !== null),
)
const newDialogOpen = ref(false)
const newRecipientId = ref<number | null>(null)

// Keep existing profile links compatible without filtering the conversation list.
const requestedChannel = computed<DialogChannel | undefined>(() =>
  route.query.channel === "max" || route.query.channel === "telegram" ? route.query.channel : undefined,
)

let searchTimer: number | undefined
let unsubscribe: (() => void) | null = null

// Экран лежит под <KeepAlive>: уходя на профиль собеседника, он не размонтируется,
// а его watch'и продолжают видеть глобальный route. Параметр пути у профиля тоже
// зовётся `id`, поэтому без проверки маршрута мы уходили грузить «диалог» с номером
// профиля и получали «Диалог не найден» — ошибка всплывала при возврате назад.
const DIALOG_ROUTES = new Set(["dialogs", "dialog-detail"])
const onDialogsRoute = computed(() => DIALOG_ROUTES.has(String(route.name)))

const activeId = computed(() => {
  if (!onDialogsRoute.value) return null
  const raw = route.params.id
  const id = Number(Array.isArray(raw) ? raw[0] : raw)
  return Number.isFinite(id) && id > 0 ? id : null
})

// Фоновый поллинг обновляет раздел целиком вместе с открытой лентой: без этого
// новое сообщение появилось бы только после перезагрузки, когда SSE недоступен.
async function loadList(silent = false, reset = false) {
  if (!silent) error.value = ""
  try {
    const params = {
      search: search.value || null,
      only_unread: onlyUnread.value,
      only_admin_help: onlyAdminHelp.value,
      // При выключенном Telegram его фильтр также остаётся выключателем выдачи:
      // пользователь видит только готовый канал, хотя селектор скрыт целиком.
      channel: TELEGRAM_DIALOGS_ENABLED ? channel.value : "max",
      offset: 0,
    } as const
    if (reset) await store.loadDialogs(params)
    else await store.refresh(params)
  } catch (e) {
    if (!silent) error.value = e instanceof Error ? e.message : "Не удалось загрузить переписки"
  }
}

async function openDialog(id: number) {
  if (store.activeId === id && store.activeDialog) return
  try {
    await store.openDialog(id)
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Не удалось открыть переписку"
  }
}

function selectDialog(id: number) {
  void router.push({ path: `/dialogs/${id}` })
}

function backToList() {
  void router.push({ path: "/dialogs" })
}

async function send(payload: DialogComposerPayload) {
  error.value = ""
  try {
    const result = await store.send(
      { text: payload.text, attachment_file: payload.file, all_linked: !payload.retryChannels, channels: payload.retryChannels },
    )
    if (result?.errors.length) error.value = result.errors.join("; ")
    return result
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Сообщение не отправлено"
  }
}

function closeNewDialog() {
  newDialogOpen.value = false
  newRecipientId.value = null
}

async function startDialog() {
  if (newRecipientId.value == null) return
  try {
    const dialog = await store.openByProfile(newRecipientId.value)
    closeNewDialog()
    selectDialog(dialog.id)
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Не удалось открыть переписку"
  }
}

watch([search, onlyUnread, onlyAdminHelp, channel], () => {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => void loadList(false, true), 300)
})

// Уход со страницы состояние не трогает: диалог должен остаться открытым, когда
// пользователь вернётся назад из профиля.
watch(
  [onDialogsRoute, activeId],
  ([onRoute, id]) => {
    if (!onRoute) return
    if (id === null) store.reset()
    else void openDialog(id)
  },
  { immediate: true },
)

// Точка входа «Написать через бота» из карточки человека.
watch(
  () => (onDialogsRoute.value ? route.query.profile_id : undefined),
  async (raw) => {
    const profileId = Number(Array.isArray(raw) ? raw[0] : raw)
    if (!Number.isFinite(profileId) || profileId <= 0) return
    try {
      const dialog = await store.openByProfile(profileId, requestedChannel.value)
      void router.replace({ path: `/dialogs/${dialog.id}` })
    } catch (e) {
      error.value = e instanceof Error ? e.message : "Не удалось открыть переписку"
    }
  },
  { immediate: true },
)

// Поток событий держим только пока страница видима: под <KeepAlive> она не
// размонтируется, и без onDeactivated соединение жило бы до перезагрузки вкладки.
function connect() {
  if (!unsubscribe) unsubscribe = store.subscribe()
}

function disconnect() {
  unsubscribe?.()
  unsubscribe = null
}

onMounted(() => {
  void loadList(false, true)
  connect()
})

onActivated(() => {
  connect()
  // Пока страница была скрыта, событий мы не получали — догоняем открытую ленту.
  if (store.activeId !== null) void store.refreshActiveMessages()
})
onDeactivated(() => {
  disconnect()
  // Модалка живёт в <body>: со скрытой страницей она бы осталась висеть на экране.
  closeNewDialog()
})

onBeforeUnmount(() => {
  window.clearTimeout(searchTimer)
  disconnect()
  stackedMedia?.removeEventListener("change", onStackedChange)
})

// Поллинг — запасной путь: он нужен, когда SSE недоступен (нет Redis, прокси режет
// поток). При живом соединении обновление всё равно безвредно и держит счётчики.
useAutoRefresh(() => loadList(true), { intervalMs: 30_000 })
</script>

<template>
  <div
    class="page dialogs-page"
    :class="{ 'dialogs-page-thread': activeId !== null, 'dialogs-page-stacked': stacked }"
  >
    <!-- Колонка слева — вне рамки области диалогов, как вкладки на странице
         настроек: заголовок раздела, главное действие и фильтры. На узком экране
         она растворяется, и остаётся обычная шапка страницы. -->
    <div class="dialogs-rail">
      <PageHeader
        class="dialogs-page-header"
        title="Диалоги"
        description="Переписка людей с ботом. Ответ уходит от лица бота."
      >
        <template #actions>
          <button
            v-if="canStartDialog"
            class="btn btn-primary dialogs-create"
            type="button"
            @click="newDialogOpen = true"
          >
            <Icon name="plus" :size="18" />
            Написать человеку
          </button>
        </template>
      </PageHeader>

      <DialogFilters
        v-if="!stacked"
        class="dialogs-rail-filters"
        v-model:only-unread="onlyUnread"
        v-model:only-admin-help="onlyAdminHelp"
        v-model:channel="channel"
        :telegram-enabled="TELEGRAM_DIALOGS_ENABLED"
        :admin-help-pending="store.adminHelpPending"
        layout="rail"
      />
    </div>

    <Teleport to="body">
      <div v-if="newDialogOpen" class="modal-overlay" @click.self="closeNewDialog">
        <section
          class="modal-panel dialog-new"
          role="dialog"
          aria-modal="true"
          aria-label="Новая переписка"
        >
          <header class="dialog-new-head">
            <div>
              <h3 class="modal-title dialog-new-title">Написать человеку</h3>
              <p class="table-note dialog-new-lead">
                Сообщения отправляются во все мессенджеры, привязанные к профилю.
              </p>
            </div>
            <button
              class="icon-btn dialog-new-close"
              type="button"
              aria-label="Закрыть"
              @click="closeNewDialog"
            >
              <Icon name="x" :size="18" />
            </button>
          </header>

          <DialogRecipientPicker
            v-model:profile-id="newRecipientId"
          />

          <div class="action-row dialog-new-actions">
            <button class="btn btn-ghost" type="button" @click="closeNewDialog">Отмена</button>
            <button
              class="btn btn-primary"
              type="button"
              :disabled="newRecipientId == null"
              @click="startDialog"
            >
              Открыть переписку
            </button>
          </div>
        </section>
      </div>
    </Teleport>

    <div class="dialogs-main">
      <ErrorBanner v-if="error" :message="error" @retry="loadList" />

      <div class="dialog-layout panel" :class="{ 'dialog-layout-filters': stacked && filtersOpen }">
        <DialogFilters
          v-if="stacked"
          v-show="filtersOpen"
          id="dialog-filter-panel"
          class="dialog-filters"
          v-model:only-unread="onlyUnread"
          v-model:only-admin-help="onlyAdminHelp"
          v-model:channel="channel"
          :telegram-enabled="TELEGRAM_DIALOGS_ENABLED"
          :admin-help-pending="store.adminHelpPending"
          layout="strip"
        />

        <aside class="dialog-sidebar">
          <h1 class="dialog-list-title">Диалоги</h1>
          <DialogList
            v-model:search="search"
            :dialogs="store.dialogs"
            :only-unread="onlyUnread"
            :active-id="store.activeId"
            :loading="store.listLoading"
            :has-more="store.hasMoreDialogs"
            :active-filter-count="activeFilterCount"
            :filters-open="filtersOpen"
            :can-start-dialog="canStartDialog"
            @create="newDialogOpen = true"
            @select="selectDialog"
            @toggle-filters="filtersOpen = !filtersOpen"
            @load-more="store.loadMoreDialogs"
          />
        </aside>

        <DialogThread
          :dialog="store.activeDialog"
          :messages="store.messages"
          :focus-message-id="store.focusMessageId"
          :loading="store.messagesLoading"
          :has-more="store.hasMoreMessages"
          :sending="store.sending"
          :submit-message="send"
          @back="backToList"
          @load-older="store.loadOlderMessages"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.dialog-new {
  display: grid;
  gap: 18px;
  align-content: start;
  /* Одно поле поиска — панель во всю ширину модалки смотрелась бы пустой. */
  max-width: 520px;
  /* Подсказки поиска выпадают за нижний край панели — обрезать их нечем. */
  overflow: visible;
}

.dialog-new-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border);
}

.dialog-new-title {
  margin: 0;
  font-size: 1.15rem;
}

.dialog-new-lead {
  margin: 4px 0 0;
}

.dialog-new-close {
  margin: -4px -4px 0 0;
}

.dialog-new-close:hover {
  border-color: var(--control-border-hover);
  background: var(--surface-muted);
}

/* Подтверждение справа, отказ слева — как в остальных диалогах подтверждения. */
.dialog-new-actions {
  justify-content: flex-end;
}

.dialogs-main {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  min-height: 0;
}

.dialog-layout {
  display: grid;
  grid-template-columns: minmax(260px, 340px) minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  flex: 1 1 auto;
  min-height: 0;
  padding: 0;
  overflow: hidden;
}

.dialog-sidebar {
  display: flex;
  flex-direction: column;
  min-height: 0;
  /* Колонка grid по умолчанию не уже своего содержимого: без этого длинное имя
     собеседника раздвигает список шире дорожки и уводит время под обрез. */
  min-width: 0;
  border-right: 1px solid var(--border);
}

.dialog-list-title { display: none; }

/* Компьютер: страница забирает всю высоту под крошками (оболочка отдаёт её по
   флагу `fullHeight` узла навигации), и прокручиваются только список и лента.
   Раньше здесь была панель фиксированной высоты под заголовком раздела: на
   ноутбуке она упиралась в минимум, и переписка ютилась в узкой полосе.
   Слева — колонка вне рамки панели: заголовок, «Написать человеку» и фильтры,
   оформленные как вкладки на странице настроек. */
@media (min-width: 901px) {
  .dialogs-page {
    grid-template-columns: 208px minmax(0, 1fr);
    gap: 28px;
    min-height: 0;
  }

  /* Отрицательное поле ставит заголовок на одну линию с крошками, а в
     освободившиеся 8px слева встаёт акцентная полоса выбранного фильтра — как у
     вкладок настроек. */
  .dialogs-rail {
    display: flex;
    flex-direction: column;
    gap: 24px;
    min-height: 0;
    margin-left: -8px;
    padding: 0 4px 4px 8px;
    overflow-y: auto;
    scrollbar-width: thin;
  }

  .dialogs-page-header {
    flex-direction: column;
    align-items: stretch;
    flex-wrap: nowrap;
    gap: 16px;
  }

  .dialogs-page-header :deep(.page-description) {
    font-size: 0.84rem;
    line-height: 1.45;
  }

  .dialogs-create {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    width: 100%;
  }
}

@media (min-width: 901px) and (max-width: 1180px) {
  .dialogs-page {
    grid-template-columns: 184px minmax(0, 1fr);
    gap: 20px;
  }

  .dialog-layout {
    grid-template-columns: minmax(240px, 300px) minmax(0, 1fr);
  }
}

/* Узкий экран: список и переписка — два экрана одного маршрута, как в
   мессенджере. /dialogs показывает только список, /dialogs/:id — только ленту, а
   к списку возвращает стрелка «назад» в шапке (телефон) или крошка (планшет).
   Раньше колонки вставали друг под друга — список на 320px и лента на 60vh, — и
   до поля ответа приходилось долистывать мимо всего списка.
   Страница занимает ровно видимую высоту, чтобы лента прокручивалась внутри себя,
   а поле ответа стояло внизу экрана. 90px — отступы .page-shell и строка крошек
   на планшете. */
@media (max-width: 900px) {
  .dialogs-page {
    display: flex;
    flex-direction: column;
    height: calc(100vh - var(--header-h) - 90px);
    height: calc(var(--app-height) - var(--header-h) - 90px);
    min-height: 420px;
  }

  /* Колонки слева нет: её шапка встаёт обычным заголовком страницы, а фильтры
     переезжают полосой в панель над списком. */
  .dialogs-rail {
    display: contents;
  }

  .dialogs-main {
    flex: 1 1 auto;
  }

  .dialog-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  /* Строки задаются на самой раскладке, а не скрытием элемента: у закрытых
     фильтров пустая строка `auto` всё равно осталась бы в сетке и отжимала список. */
  .dialog-layout-filters {
    grid-template-rows: auto minmax(0, 1fr);
  }

  .dialog-layout > .dialog-filters {
    max-height: min(260px, 45dvh);
    overflow-y: auto;
    border-bottom: 1px solid var(--border);
    background: var(--surface-muted);
  }

  /* В открытой переписке список и фильтры скрыты — строка под них не нужна. */
  .dialogs-page-thread .dialog-layout {
    grid-template-rows: minmax(0, 1fr);
  }

  .dialogs-page-thread .dialog-layout > .dialog-filters {
    display: none;
  }

  .dialog-sidebar {
    border-right: none;
  }

  .dialogs-page-thread .dialog-sidebar,
  .dialogs-page-thread .dialogs-page-header,
  .dialogs-page:not(.dialogs-page-thread) .dialog-thread {
    display: none;
  }
}

/* Телефон: 34px — вертикальные отступы .page-shell (14 сверху, 20 снизу);
   крошек нет. Панель — во всю ширину экрана: её рамка и скругление по краям
   съедали место у пузырей сообщений. */
@media (max-width: 760px) {
  .dialog-list-title {
    display: block;
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
  :global(.app-shell-bare) .dialog-list-title {
    position: static;
    width: auto;
    height: auto;
    clip-path: none;
    margin: 0;
    padding: 10px 12px 0;
    font-size: 1.1rem;
  }
  .dialogs-page {
    height: calc(var(--app-height) - var(--header-h) - var(--safe-top) - var(--chrome-bottom) - 34px);
    min-height: 0;
  }

  /* Открытая переписка — от шапки до низа экрана, как в мессенджере: отступы
     .page-shell сверху (14px) и снизу (20px) здесь только оставляли полосы фона
     над лентой и под полем ответа. Отступ от полосы жестов остаётся в
     --chrome-bottom. */
  .dialogs-page-thread {
    height: calc(var(--app-height) - var(--header-h) - var(--safe-top) - var(--chrome-bottom));
    margin: -14px 0 -20px;
  }

  .dialogs-page-thread .dialog-layout {
    border-top: none;
    border-bottom: none;
  }

  .dialogs-page-header :deep(.page-description) {
    display: none;
  }

  .dialogs-page:not(.dialogs-page-thread) .dialogs-page-header {
    display: none;
  }

  .dialog-layout {
    margin: 0 calc(-12px - var(--safe-right)) 0 calc(-12px - var(--safe-left));
    border-left: none;
    border-right: none;
    border-radius: 0;
  }
}
</style>
