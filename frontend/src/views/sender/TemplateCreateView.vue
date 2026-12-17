<script setup lang="ts">
import { computed, ref } from "vue"
import { useRouter } from "vue-router"
import type {
  AudienceTargetItem,
  BroadcastAttachmentKind,
  BroadcastTargetType,
  CustomPlaceholderColumn,
  RecipientVariablesItem,
  RecurrenceFrequency,
} from "@/types"
import { useBroadcastsStore } from "@/stores/broadcasts"
import { buttonsError, serializeBroadcastButtons, type EditableButton } from "@/utils/broadcastButtons"
import ErrorBanner from "@/components/ErrorBanner.vue"
import MessageEditor from "@/components/MessageEditor.vue"
import AudiencePicker from "@/components/AudiencePicker.vue"
import PlaceholderHints from "@/components/broadcast/PlaceholderHints.vue"
import PageHeader from "@/components/ui/PageHeader.vue"
import BroadcastAttachmentField from "@/components/broadcast/BroadcastAttachmentField.vue"
import BroadcastButtonsEditor from "@/components/broadcast/BroadcastButtonsEditor.vue"
import RecurrenceFields, {
  buildRecurrencePayload,
  validateRecurrence,
} from "@/components/broadcast/RecurrenceFields.vue"

const router = useRouter()
const broadcastsStore = useBroadcastsStore()

// Шаблон = рассылка-образец + расписание, по которому она копируется и уходит. Раньше
// его можно было завести только из карточки уже созданной рассылки; здесь оба шага
// делаются сразу, поэтому страница совмещает конструктор сообщения и поля расписания.
const editor = ref<InstanceType<typeof MessageEditor> | null>(null)
const title = ref("")
const content = ref("")
const targetType = ref<BroadcastTargetType | string>("all_students")
const targetIds = ref<number[]>([])
const targets = ref<AudienceTargetItem[]>([])
const recipientVariables = ref<RecipientVariablesItem[]>([])
const customPlaceholders = ref<CustomPlaceholderColumn[]>([])
const attachmentFile = ref<File | null>(null)
const attachmentType = ref<BroadcastAttachmentKind>("image")

const buttons = ref<EditableButton[]>([])
const buttonsPerRow = ref(1)

const frequency = ref<RecurrenceFrequency>("daily")
const runTime = ref("11:00")
const daysOfWeek = ref<number[]>([])
const isActive = ref(true)

const loading = ref(false)
const error = ref("")

// Образец, уже созданный этой страницей. Если расписание не сохранилось (упал второй
// запрос), повторная попытка правит тот же черновик, а не плодит новые.
const draftId = ref<number | null>(null)

const submitLabel = computed(() => (loading.value ? "Сохранение…" : "Создать шаблон"))

function validate(): string {
  if (!title.value.trim()) return "Укажите название шаблона"
  if (!content.value.trim()) return "Заполните текст сообщения"
  const buttonsProblem = buttonsError(buttons.value)
  if (buttonsProblem) return buttonsProblem
  if (["search", "import"].includes(targetType.value) && targets.value.length === 0) return "Выберите получателей рассылки"
  if (targetType.value === "conversation" && targetIds.value.length === 0 && targets.value.length === 0) return "Выберите чаты рассылки"
  return validateRecurrence(recurrencePayload())
}

function recurrencePayload() {
  return buildRecurrencePayload(frequency.value, runTime.value, daysOfWeek.value, isActive.value)
}

// Образец никогда не уходит сам: `scheduled_at: null` оставляет его черновиком, а
// отправляют уже его копии, которые создаёт планировщик по расписанию.
function buildBroadcastPayload() {
  const usesTargets = targets.value.length > 0 || ["search", "import"].includes(targetType.value)
  return {
    title: title.value,
    content: content.value,
    target_type: targetType.value,
    target_ids: targetIds.value,
    ...(usesTargets ? { targets: targets.value } : {}),
    recipient_variables: recipientVariables.value,
    scheduled_at: null,
    buttons: serializeBroadcastButtons(buttons.value, buttonsPerRow.value),
    ...(attachmentFile.value
      ? { attachment_file: attachmentFile.value, attachment_type: attachmentType.value }
      : {}),
  }
}

async function handleCreate() {
  const invalid = validate()
  if (invalid) {
    error.value = invalid
    return
  }
  loading.value = true
  error.value = ""
  try {
    const broadcastId = await broadcastsStore.saveBroadcast(
      draftId.value ? "edit" : "create",
      draftId.value,
      buildBroadcastPayload(),
    )
    draftId.value = broadcastId
    await broadcastsStore.saveRecurrence("create", null, {
      ...recurrencePayload(),
      broadcast_id: broadcastId,
    })
    router.push("/communications/templates")
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Не удалось создать шаблон"
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Новый шаблон"
      description="Рассылка, которая по расписанию будет отправляться автоматически."
    />

    <ErrorBanner v-if="error" :message="error" @retry="handleCreate" />

    <!-- 1. Сообщение -->
    <section class="panel">
      <h2 class="section-title">1. Сообщение</h2>
      <div class="field-grid">
        <label class="field field-span-full">
          <span class="field-label">Название</span>
          <input class="input" v-model="title" placeholder="Например: Напоминание о зачётной неделе" />
        </label>

        <div class="field field-span-full">
          <span class="field-label">Текст</span>
          <MessageEditor ref="editor" v-model="content" :rows="8" placeholder="Текст уведомления..." />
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
        v-model:recipient-variables="recipientVariables"
        v-model:custom-placeholders="customPlaceholders"
      />
    </section>

    <!-- 3. Кнопки -->
    <section class="panel">
      <h2 class="section-title">3. Кнопки (необязательно)</h2>
      <BroadcastButtonsEditor v-model:buttons="buttons" v-model:per-row="buttonsPerRow" />
    </section>

    <!-- 4. Расписание -->
    <section class="panel">
      <h2 class="section-title">4. Расписание</h2>
      <RecurrenceFields
        v-model:frequency="frequency"
        v-model:run-time="runTime"
        v-model:days-of-week="daysOfWeek"
        v-model:is-active="isActive"
      />
      <p class="table-note schedule-note">
        Сам шаблон никому не отправляется: по расписанию создаётся его копия, и уходит она.
      </p>
    </section>

    <div class="action-row sticky-actions">
      <button class="btn btn-primary" type="button" @click="handleCreate" :disabled="loading">
        {{ submitLabel }}
      </button>
      <button class="btn btn-ghost" type="button" @click="router.push('/communications/templates')">Отмена</button>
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
.schedule-note {
  margin-top: 12px;
}
</style>
