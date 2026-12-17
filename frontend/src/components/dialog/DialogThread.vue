<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue"
import { useCan } from "@/composables/useCan"
import { dialogChannel, dialogChannelLabel } from "@/utils/messengers"
import { roleLabel } from "@/utils/roleLabel"
import type { Dialog, DialogComposerPayload, DialogMessage, DialogSendResult } from "@/api/dialogs"
import DialogComposer from "./DialogComposer.vue"
import DialogMessageItem from "./DialogMessageItem.vue"
import Icon from "@/components/Icon.vue"

// Правая колонка: лента переписки и поле ответа. Сообщения приходят от старых к
// новым — прокрутка держится у низа, как в мессенджере.
const props = defineProps<{
  dialog: Dialog | null
  messages: DialogMessage[]
  focusMessageId?: number | null
  loading: boolean
  hasMore: boolean
  sending: boolean
  submitMessage: (payload: DialogComposerPayload) => Promise<DialogSendResult | undefined>
}>()

const emit = defineEmits<{
  loadOlder: []
  back: []
}>()

const can = useCan()
const scroller = ref<HTMLElement | null>(null)

// Куратор видит переписку со своими студентами, но справочник профилей ему не
// открыт -- ссылку на карточку показываем только тому, кто её действительно откроет.
const profileLink = computed(() => {
  const counterpart = props.dialog?.counterpart
  if (!counterpart?.profile_id || !can.canViewProfile()) return null
  const section = counterpart.kind === "employee" ? "employees" : "students"
  return `/structure/${section}/${counterpart.profile_id}`
})

// Канал треда: он же решает, куда уйдёт ответ. Пока он неизвестен, отвечать
// некуда — форму держим закрытой, а не отправляем наугад.
const channel = computed(() => (props.dialog ? dialogChannel(props.dialog) : null))
const lastMessageId = computed(() => props.messages.at(-1)?.id ?? null)

const composerDisabled = computed(() => !props.dialog?.can_write || channel.value === null)
const composerReason = computed(() => {
  if (!props.dialog) return ""
  if (channel.value === null) return "У собеседника не привязан мессенджер."
  if (!props.dialog.can_write) return "Отвечать в этой переписке вам недоступно."
  return ""
})

const counterpartNote = computed(() => {
  const dialog = props.dialog
  if (!dialog) return ""
  const parts: string[] = []
  const role = dialog.counterpart.role_name || roleLabel(dialog.counterpart.role)
  if (role) parts.push(role)
  if (dialog.counterpart.study_group_title) parts.push(dialog.counterpart.study_group_title)
  if (!dialog.counterpart.is_registered) parts.push("не зарегистрирован")
  parts.push(dialogChannelLabel(dialog))
  return parts.join(" · ")
})

async function scrollToBottom() {
  await nextTick()
  if (props.loading || (props.focusMessageId && focusedMessageId !== props.focusMessageId)) return
  const element = scroller.value
  if (element) element.scrollTop = element.scrollHeight
}

// Лента держится у низа и тогда, когда меняется её собственная высота: на
// телефоне экранная клавиатура сжимает вьюпорт, и без этого последние сообщения
// уезжали под поле ответа ровно в момент, когда на них отвечают. Если человек
// сам отлистал вверх читать историю, ленту не дёргаем.
let pinnedToBottom = true
let focusedMessageId: number | null = null

async function scrollToInitialMessage() {
  if (props.loading) return
  await nextTick()
  const element = scroller.value
  const targetId = props.focusMessageId
  const target = targetId && element?.querySelector<HTMLElement>(`[data-dialog-message-id="${targetId}"]`)
  if (element && target && focusedMessageId !== targetId) {
    pinnedToBottom = false
    element.scrollTop += target.getBoundingClientRect().top - element.getBoundingClientRect().top - 16
    focusedMessageId = targetId
  } else if (pinnedToBottom) {
    void scrollToBottom()
  }
}

function onFeedScroll() {
  const element = scroller.value
  if (!element) return
  pinnedToBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 48
}

const feedResize =
  typeof ResizeObserver === "undefined"
    ? null
    : new ResizeObserver(() => {
        const element = scroller.value
        if (element && pinnedToBottom) element.scrollTop = element.scrollHeight
      })

watch(scroller, (element, previous) => {
  if (previous) feedResize?.unobserve(previous)
  if (element) {
    pinnedToBottom = true
    feedResize?.observe(element)
  }
})

onBeforeUnmount(() => feedResize?.disconnect())

watch(() => props.dialog?.id, () => {
  pinnedToBottom = true
  focusedMessageId = null
  void scrollToInitialMessage()
})
watch([() => props.focusMessageId, () => props.loading], () => void scrollToInitialMessage())
// При догрузке истории последний id не меняется, поэтому чтение старых сообщений
// не сбрасывает позицию вниз. Новое сообщение прокручивает ленту только когда
// пользователь уже был у её конца.
watch(lastMessageId, (next, previous) => {
  if (next !== previous && pinnedToBottom) void scrollToBottom()
})
</script>

<template>
  <section class="dialog-thread">
    <p v-if="!dialog" class="dialog-thread-empty table-note">
      Выберите переписку слева.
    </p>

    <template v-else>
      <header class="dialog-thread-header">
        <button class="icon-btn dialog-thread-back" type="button" aria-label="Назад к списку диалогов" @click="emit('back')">
          <Icon name="arrow-left" :size="19" />
        </button>
        <div class="dialog-thread-person">
          <h2 class="dialog-thread-title">{{ dialog.counterpart.name || "Без имени" }}</h2>
          <p class="table-note dialog-thread-note">{{ counterpartNote }}</p>
        </div>
        <RouterLink v-if="profileLink" class="btn btn-secondary btn-sm" :to="profileLink">
          Профиль
        </RouterLink>
      </header>

      <div ref="scroller" class="dialog-thread-feed" @scroll.passive="onFeedScroll">
        <div v-if="hasMore" class="dialog-thread-more">
          <button class="btn btn-ghost btn-sm" type="button" :disabled="loading" @click="emit('loadOlder')">
            Показать более ранние
          </button>
        </div>
        <p v-if="loading && !messages.length" class="table-note">Загрузка…</p>
        <p v-else-if="!messages.length" class="table-note">Сообщений пока нет.</p>
        <DialogMessageItem v-for="message in messages" :key="message.id" :message="message" :data-dialog-message-id="message.id" />
      </div>

      <DialogComposer
        :key="dialog.id"
        :available-channels="dialog.send_channels ?? (channel ? [channel] : [])"
        :disabled="composerDisabled"
        :disabled-reason="composerReason"
        :sending="sending"
        :submit-message="submitMessage"
      />
    </template>
  </section>
</template>

<style scoped>
.dialog-thread {
  display: flex;
  flex-direction: column;
  min-height: 0;
  /* См. .dialog-sidebar: колонка grid обязана уметь быть уже содержимого. */
  min-width: 0;
}

/* Центрируем раскладкой, а не отступами: у `.panel p` из общей таблицы стилей
   margin: 0, и `margin: auto` до элемента просто не доходит. */
.dialog-thread-empty {
  flex: 1;
  display: grid;
  place-items: center;
  padding: 24px;
  text-align: center;
}

.dialog-thread-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
}

.dialog-thread-back { display: none; flex: none; }
.dialog-thread-person { min-width: 0; }

.dialog-thread-title {
  margin: 0;
  font-size: 16px;
  color: var(--heading);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dialog-thread-note {
  margin: 2px 0 0;
  font-size: 12px;
}

.dialog-thread-feed {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 16px;
  background: var(--surface-strong);
}

.dialog-thread-more {
  display: flex;
  justify-content: center;
  margin-bottom: 10px;
}

/* Высоту ленты на узком экране задаёт DialogsView: страница там ровно в экран,
   и лента забирает всё, что осталось между шапкой переписки и полем ответа. */
@media (max-width: 760px) {
  .dialog-thread-header {
    padding: 10px 12px;
  }

  .dialog-thread-feed {
    padding: 12px 10px;
  }
}

@media (min-width: 761px) and (max-width: 900px) {
  .dialog-thread-back { display: inline-flex; }
}
</style>
