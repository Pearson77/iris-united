<script setup lang="ts">
import { computed, ref } from "vue"
import { useRoute, useRouter } from "vue-router"
import type {
  AudienceTargetItem,
  BroadcastAttachmentKind,
  BroadcastTargetType,
  CustomPlaceholderColumn,
  RecipientVariablesItem,
} from "@/types"
import { useBroadcastsStore } from "@/stores/broadcasts"
import { fromMoscowDateTimeInputValue } from "@/utils/datetime"
import {
  buttonsError,
  serializeBroadcastButtons,
  serializeSurveyPoints,
  surveyPointsError,
  type EditableButton,
} from "@/utils/broadcastButtons"
import ErrorBanner from "@/components/ErrorBanner.vue"
import MessageEditor from "@/components/MessageEditor.vue"
import AudiencePicker from "@/components/AudiencePicker.vue"
import PlaceholderHints from "@/components/broadcast/PlaceholderHints.vue"
import PageHeader from "@/components/ui/PageHeader.vue"
import BroadcastAttachmentField from "@/components/broadcast/BroadcastAttachmentField.vue"
import BroadcastButtonsEditor from "@/components/broadcast/BroadcastButtonsEditor.vue"
import BroadcastSurveyPoints from "@/components/broadcast/BroadcastSurveyPoints.vue"
import { useAuthStore } from "@/stores/auth"
import BroadcastSendMode, { type BroadcastSendModeValue } from "@/components/broadcast/BroadcastSendMode.vue"
import { fetchMyProfile } from "@/api/profiles"
import { fetchEmailCapability } from "@/api/broadcasts"

const route = useRoute()
const router = useRouter()
const broadcastsStore = useBroadcastsStore()
const auth = useAuthStore()
const emailAvailable = ref(false)
const emailEnabled = ref(false)
fetchEmailCapability().then(({ data }) => { emailAvailable.value = data.available })
  .catch(() => { emailAvailable.value = false })

// Конструктор можно открыть с предвыбранной аудиторией:
// `/communications/broadcasts/new?target_type=study_group&target_ids=12,34`.
// Так работает кнопка «Рассылка по группе» на карточке учебной группы.
// AudiencePicker сам догрузит справочники под тип и мягко переключит тип, если у
// пользователя нет прав на него (ensureAllowedType), так что валидировать здесь нечего.
function queryParam(name: string): string {
  const value = route.query[name]
  return typeof value === "string" ? value : ""
}
function parseIdList(raw: string): number[] {
  return raw
    .split(",")
    .map((part) => Number(part.trim()))
    .filter((n) => Number.isInteger(n) && n > 0)
}

const editor = ref<InstanceType<typeof MessageEditor> | null>(null)
const title = ref("")
const content = ref("")
const targetType = ref<BroadcastTargetType | string>(queryParam("target_type") || "all_students")
const targetIds = ref<number[]>(parseIdList(queryParam("target_ids")))
const targets = ref<AudienceTargetItem[]>([])
const recipientVariables = ref<RecipientVariablesItem[]>([])
const customPlaceholders = ref<CustomPlaceholderColumn[]>([])
const sendToGroupChats = ref(false)
const groupChatPersonalMessages = ref(false)
const scheduledAt = ref("")
const sendMode = ref<BroadcastSendModeValue>("now")
const attachmentFile = ref<File | null>(null)
const attachmentType = ref<BroadcastAttachmentKind>("image")

const buttons = ref<EditableButton[]>([])
const buttonsPerRow = ref(1)
// Опрос за баллы назначает тот, кто и так начисляет баллы вручную (sender-service
// проверяет то же право).
const surveyEnabled = ref(false)
const surveyPoints = ref("5")

const loading = ref(false)
const submitStage = ref<"saving" | "queueing">("saving")
const error = ref("")
const testSending = ref(false)
const testMessage = ref("")

// Тест доступен через подключённый мессенджер или общую почту института.
const hasTestMessenger = ref(false)
const canTestSend = computed(() => hasTestMessenger.value || emailAvailable.value)
fetchMyProfile()
  .then((profile) => {
    hasTestMessenger.value = profile.max_user_id != null || profile.telegram_user_id != null
  })
  .catch(() => {
    hasTestMessenger.value = false
  })

// Рассылка, уже созданная на этой странице тестовой отправкой: тест умеет отправлять
// только сохранённую версию, поэтому первый тест создаёт черновик, а дальше и тест, и
// кнопка внизу правят его же — иначе на каждый тест плодилась бы новая рассылка.
const draftId = ref<number | null>(null)

const submitLabel = computed(() => {
  if (loading.value) return submitStage.value === "queueing" ? "Постановка в очередь…" : "Сохранение…"
  if (sendMode.value === "now") return "Отправить сейчас"
  if (sendMode.value === "schedule") return "Запланировать"
  return "Сохранить черновик"
})

// Общие для сохранения и тестовой отправки проверки; текст ошибки или "" если всё в порядке.
function validate(withSchedule: boolean): string {
  if (!content.value.trim()) return "Заполните текст сообщения"
  if (withSchedule && sendMode.value === "schedule" && !scheduledAt.value) return "Укажите дату и время отправки"
  const buttonsProblem = buttonsError(buttons.value)
  if (buttonsProblem) return buttonsProblem
  const surveyProblem = surveyPointsError(surveyEnabled.value, surveyPoints.value, buttons.value)
  if (surveyProblem) return surveyProblem
  if (["search", "import"].includes(targetType.value) && targets.value.length === 0) return "Выберите получателей рассылки"
  if (targetType.value === "conversation" && targetIds.value.length === 0 && targets.value.length === 0) return "Выберите чаты рассылки"
  return ""
}

// `withSchedule: false` — сохранить без даты (черновик под тестовую отправку): дата
// назначается только тогда, когда пользователь действительно сохраняет рассылку.
// Многотиповая аудитория («Поиск») уходит списком `targets` — он на бэкенде главнее.
function buildPayload(withSchedule: boolean) {
  const usesTargets = targets.value.length > 0 || ["search", "import"].includes(targetType.value)
  return {
    title: title.value,
    content: content.value,
    target_type: targetType.value,
    target_ids: targetIds.value,
    ...(usesTargets ? { targets: targets.value } : {}),
    recipient_variables: recipientVariables.value,
    send_to_group_chats: sendToGroupChats.value,
    group_chat_personal_messages: groupChatPersonalMessages.value && (targetType.value === "conversation" || sendToGroupChats.value),
    ...(emailAvailable.value ? { email_enabled: emailEnabled.value } : {}),
    scheduled_at:
      withSchedule && sendMode.value === "schedule" ? fromMoscowDateTimeInputValue(scheduledAt.value) : null,
    buttons: serializeBroadcastButtons(buttons.value, buttonsPerRow.value),
    survey_points: serializeSurveyPoints(surveyEnabled.value, surveyPoints.value),
    ...(attachmentFile.value
      ? { attachment_file: attachmentFile.value, attachment_type: attachmentType.value }
      : {}),
  }
}

// Создать рассылку или обновить уже созданную на этой странице.
async function persist(withSchedule: boolean): Promise<number> {
  const id = await broadcastsStore.saveBroadcast(
    draftId.value ? "edit" : "create",
    draftId.value,
    buildPayload(withSchedule),
  )
  draftId.value = id
  return id
}

async function handleCreate() {
  if (loading.value || testSending.value) return
  const invalid = validate(true)
  if (invalid) {
    error.value = invalid
    return
  }
  loading.value = true
  submitStage.value = "saving"
  error.value = ""
  try {
    const id = await persist(true)
    if (sendMode.value === "now") {
      submitStage.value = "queueing"
      await broadcastsStore.dispatchBroadcast(id)
    }
    router.push("/communications/broadcasts/" + id)
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Не удалось создать рассылку"
  } finally {
    loading.value = false
  }
}

async function handleTestSend() {
  if (testSending.value || loading.value) return
  const invalid = validate(false)
  if (invalid) {
    error.value = invalid
    return
  }
  testSending.value = true
  error.value = ""
  testMessage.value = ""
  try {
    // Тест отправляет сохранённую версию, поэтому сначала сохраняем черновик (без даты
    // отправки — рассылка не должна уехать получателям из-за предпросмотра).
    const result = await broadcastsStore.sendTestBroadcast(await persist(false))
    testMessage.value = (result.deliveries?.length ? "Сообщение отправлено вам в доступные мессенджеры. " : "") +
      (result.email_status === "queued" ? "Письмо поставлено в почтовую очередь. " : "") + "Рассылка сохранена черновиком."
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Не удалось выполнить тестовую отправку"
  } finally {
    testSending.value = false
  }
}
</script>

<template>
  <div class="page">
    <PageHeader title="Новая рассылка" description="Составьте сообщение, выберите получателей и при необходимости запланируйте отправку." />

    <ErrorBanner v-if="error" :message="error" @retry="handleCreate" />
    <p v-if="error && draftId" class="table-note">
      Рассылка №{{ draftId }} сохранена.
      <button class="btn btn-ghost" type="button" @click="router.push('/communications/broadcasts/' + draftId)">Проверить статус рассылки</button>
    </p>

    <!-- 1. Сообщение -->
    <section class="panel">
      <h2 class="section-title">1. Сообщение</h2>
      <div class="field-grid">
        <label class="field field-span-full">
          <span class="field-label">Заголовок</span>
          <input class="input" v-model="title" placeholder="Например: Важное объявление" />
        </label>

        <div class="field field-span-full">
          <span class="field-label">Текст</span>
          <MessageEditor email-exclusion ref="editor" v-model="content" :rows="8" placeholder="Текст уведомления..." />
          <PlaceholderHints :columns="customPlaceholders" :text="content" @insert="editor?.insertAtCursor($event)" />
        </div>

        <div class="field field-span-full">
          <span class="field-label">Вложение</span>
          <BroadcastAttachmentField v-model:file="attachmentFile" v-model:type="attachmentType" />
        </div>
      </div>
    </section>

    <!-- 2. Получатели -->
    <section class="panel">
      <h2 class="section-title">2. Получатели</h2>
      <AudiencePicker
        v-model:target-type="targetType"
        v-model:target-ids="targetIds"
        v-model:targets="targets"
        v-model:send-to-group-chats="sendToGroupChats"
        v-model:group-chat-personal-messages="groupChatPersonalMessages"
        v-model:recipient-variables="recipientVariables"
        v-model:custom-placeholders="customPlaceholders"
      />
    </section>

    <!-- 3. Кнопки -->
    <section class="panel">
      <h2 class="section-title">3. Кнопки (необязательно)</h2>
      <BroadcastButtonsEditor v-model:buttons="buttons" v-model:per-row="buttonsPerRow" />
      <BroadcastSurveyPoints
        v-if="auth.canReviewAchievements"
        v-model:enabled="surveyEnabled"
        v-model:points="surveyPoints"
      />
    </section>

    <!-- 4. Отправка -->
    <section class="panel">
      <h2 class="section-title">4. Отправка</h2>
      <BroadcastSendMode v-model:mode="sendMode" v-model:scheduled-at="scheduledAt" />
      <label v-if="emailAvailable" class="field">
        <span class="check-inline"><input type="checkbox" v-model="emailEnabled" /> Также отправить на почту с iripnews@mirea.ru</span>
        <span class="table-note">Сначала подставляются персональные значения. Одинаковые письма отправляются через проверенные списки, разные — отдельно. Адреса, которые почтовый портал не принимает в список, получают прямое письмо. Вложения до 10 МиБ включаются в письмо. Общий лимит — 100 разных адресов в сутки по Москве; остальные письма сохраняются в очереди на следующие дни. Кнопки и фрагменты «Не отправлять на почту» остаются только в MAX/Telegram. Отправленное письмо нельзя отредактировать или отозвать.</span>
      </label>

      <div v-if="canTestSend" class="test-send">
        <span class="field-label">Тестовая отправка</span>
        <p class="table-note">
          Отправляет сообщение только вам в доступные каналы; при включённой почте письмо поступит в очередь.
          Рассылка при этом сохраняется черновиком (без даты отправки).
        </p>
        <div class="action-row">
          <button class="btn btn-secondary" type="button" @click="handleTestSend" :disabled="testSending || loading">
            {{ testSending ? "Отправка..." : "Отправить тест себе" }}
          </button>
        </div>
        <p v-if="testMessage" class="table-note test-send-ok">{{ testMessage }}</p>
      </div>
    </section>

    <div class="action-row sticky-actions">
      <p v-if="loading" class="table-note submit-progress" role="status" aria-live="polite">
        {{ submitStage === 'saving' ? 'Сохраняем сообщение и проверяем получателей.' : 'Проверяем получателей и запускаем доставку.' }}
        Для большой аудитории подготовка может занять около минуты. Дождитесь открытия карточки рассылки.
      </p>
      <button class="btn btn-primary" type="button" @click="handleCreate" :disabled="loading">
        {{ submitLabel }}
      </button>
      <button class="btn btn-ghost" type="button" :disabled="loading" @click="router.push('/communications/broadcasts')">Отмена</button>
    </div>
  </div>
</template>

<style scoped>
.sticky-actions {
  position: sticky;
  /* Над нижней панелью телефона и полосой жестов; на компьютере отступ нулевой. */
  bottom: var(--chrome-bottom);
  z-index: 5;
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  margin-top: 4px;
  padding: 14px 16px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  box-shadow: var(--card-shadow);
}
.section-title {
  margin-bottom: 12px;
}
.submit-progress {
  flex: 1;
  margin: 0;
  align-self: center;
}
/* Тестовая отправка — вспомогательное действие в той же секции «Отправка»,
   отделено от переключателя режима линией. */
.test-send {
  display: grid;
  gap: 8px;
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
}
.test-send .table-note {
  margin: 0;
}
.test-send-ok {
  color: var(--success);
}
</style>
