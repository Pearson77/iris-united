<script setup lang="ts">
import { computed, ref, shallowRef } from "vue"
import type { DialogChannel, DialogComposerPayload, DialogSendResult } from "@/api/dialogs"
import {
  attachmentIconName,
  formatFileSize,
  inferBroadcastAttachmentKind,
} from "@/utils/attachments"
import { useBreakpoint } from "@/composables/useBreakpoint"
import Icon from "@/components/Icon.vue"

// New messages always target current profile bindings resolved by the server.
const props = defineProps<{
  availableChannels: DialogChannel[]
  disabled: boolean
  sending: boolean
  disabledReason?: string
  submitMessage: (payload: DialogComposerPayload) => Promise<DialogSendResult | undefined>
}>()

const { isPhone, isTouch } = useBreakpoint()
const text = ref("")
const file = ref<File | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const input = ref<HTMLTextAreaElement | null>(null)
const failedAttempt = shallowRef<{ text: string; file: File | null; channels: DialogChannel[] } | null>(null)
const retryChannels = computed(() => {
  const attempt = failedAttempt.value
  return attempt && attempt.text === text.value && attempt.file === file.value ? attempt.channels : undefined
})
const pending = ref(false)
const deliveryNote = ref("")
const busy = computed(() => props.sending || pending.value)
const label = (channel: DialogChannel) => channel === "max" ? "MAX" : "Telegram"

const canSend = computed(
  () => !props.disabled && !busy.value && props.availableChannels.length > 0 && (text.value.trim().length > 0 || file.value !== null),
)

// Родное поле выбора файла показывает системную подпись «Файл не выбран» и не
// поддаётся оформлению — прячем его и открываем по кнопке, а выбранный файл
// показываем плашкой с именем и размером.
const fileIcon = computed(() =>
  file.value ? attachmentIconName(inferBroadcastAttachmentKind(file.value)) : "file",
)
const fileSize = computed(() => (file.value ? formatFileSize(file.value.size) : ""))

function openFileDialog() {
  fileInput.value?.click()
}

function pickFile(event: Event) {
  const input = event.target as HTMLInputElement
  file.value = input.files?.[0] ?? null
}

function clearFile() {
  file.value = null
  if (fileInput.value) fileInput.value.value = ""
}

// Поле ответа — одна строка, которая растёт с текстом, как в мессенджере: пустые
// строки заранее отнимали место у самой переписки. На телефоне оно растёт до пяти
// строк, на компьютере — до десяти, дальше прокручивается внутри себя.
const MAX_PHONE_HEIGHT = 132
const MAX_DESKTOP_HEIGHT = 240

function autoGrow() {
  const element = input.value
  if (!element) return
  element.style.height = "auto"
  const limit = isPhone.value ? MAX_PHONE_HEIGHT : MAX_DESKTOP_HEIGHT
  element.style.height = `${Math.min(element.scrollHeight, limit)}px`
}

const submitLabel = computed(() =>
  busy.value ? "Отправка…" : retryChannels.value ? "Повторить неотправленное" : "Отправить",
)

async function submit() {
  if (!canSend.value) return
  pending.value = true
  deliveryNote.value = ""
  try {
    const result = await props.submitMessage({ text: text.value, retryChannels: retryChannels.value, file: file.value })
    if (!result) {
      deliveryNote.value = "Результат не подтверждён. Проверьте ленту перед повторной отправкой."
      return
    }
    const channels = [...new Set(result.items.map((item) => item.channel))]
    if (!channels.length) {
      deliveryNote.value = "Результат не подтверждён. Проверьте ленту перед повторной отправкой."
      return
    }
    const sent = new Set(result.items.filter((item) => item.status === "sent").map((item) => item.channel))
    deliveryNote.value = channels.map((channel) => `${label(channel)} — ${sent.has(channel) ? "отправлено" : "не отправлено"}`).join(". ")
    const failed = channels.filter((channel) => !sent.has(channel))
    if (!failed.length) {
      failedAttempt.value = null
      text.value = ""
      clearFile()
      if (input.value) input.value.style.height = ""
    } else {
      failedAttempt.value = { text: text.value, file: file.value, channels: failed }
      deliveryNote.value += ". Повтор отправит это сообщение только туда, где произошла ошибка."
    }
  } finally {
    pending.value = false
  }
}

// Enter отправляет, Shift+Enter переносит строку — привычное поведение мессенджера
// на компьютере. На экранной клавиатуре Shift+Enter не набрать, поэтому там Enter
// переносит строку, а отправляет кнопка.
function onKeydown(event: KeyboardEvent) {
  if (event.key === "Enter" && !event.shiftKey && !isTouch.value && !event.isComposing) {
    event.preventDefault()
    void submit()
  }
}
</script>

<template>
  <form class="dialog-composer" @submit.prevent="submit">
    <p v-if="disabled && disabledReason" class="table-note dialog-composer-note">
      {{ disabledReason }}
    </p>
    <p v-if="deliveryNote" class="table-note dialog-composer-note" role="status">{{ deliveryNote }}</p>

    <textarea
      ref="input"
      v-model="text"
      class="textarea dialog-composer-input"
      rows="1"
      placeholder="Сообщение от лица бота"
      :enterkeyhint="isTouch ? 'enter' : 'send'"
      :disabled="disabled || busy"
      @input="autoGrow"
      @keydown="onKeydown"
    ></textarea>

    <div class="dialog-composer-actions">
      <input
        ref="fileInput"
        class="dialog-composer-file-input"
        type="file"
        :disabled="disabled || busy"
        @change="pickFile"
      />
      <button
        v-if="!file"
        class="btn btn-ghost dialog-composer-attach"
        type="button"
        aria-label="Прикрепить файл"
        title="Прикрепить файл"
        :disabled="disabled || busy"
        @click="openFileDialog"
      >
        <Icon name="upload" :size="16" />
        <span class="dialog-composer-attach-text">Прикрепить файл</span>
      </button>
      <span v-else class="dialog-composer-file">
        <Icon :name="fileIcon" :size="16" class="dialog-composer-file-icon" />
        <span class="dialog-composer-file-name">{{ file.name }}</span>
        <span v-if="fileSize" class="dialog-composer-file-size">{{ fileSize }}</span>
        <button
          class="dialog-composer-file-remove"
          type="button"
          aria-label="Убрать файл"
          :disabled="busy"
          @click="clearFile"
        >
          <Icon name="x" :size="14" />
        </button>
      </span>

      <div class="dialog-composer-send">
        <button
          class="btn btn-primary dialog-composer-submit"
          type="submit"
          :aria-label="submitLabel"
          :disabled="!canSend"
        >
          <Icon
            :name="retryChannels ? 'refresh' : 'arrow-right'"
            :size="18"
            class="dialog-composer-submit-icon"
          />
          <span class="dialog-composer-submit-text">{{ submitLabel }}</span>
        </button>
      </div>
    </div>
  </form>
</template>

<style scoped>
/* Одна строка «скрепка — поле — отправить», как в мессенджере: раньше поле в три
   строки и ряд кнопок под ним отнимали у ленты ~150px высоты.
   Обёртка кнопок растворяется (display: contents), и её кнопки встают в общую
   сетку с полем; порядок задаёт order, а плашка файла и заметки (причина
   блокировки, итог доставки) занимают строку целиком над полем. */
.dialog-composer {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: end;
  gap: 8px;
  padding: 10px 16px;
  border-top: 1px solid var(--border);
  background: var(--surface);
}

.dialog-composer-actions {
  display: contents;
}

.dialog-composer-note,
.dialog-composer-file {
  grid-column: 1 / -1;
}

.dialog-composer-note { order: 0; margin: 0; }
.dialog-composer-file { order: 1; }
.dialog-composer-attach { order: 2; }
.dialog-composer-input { order: 3; }
.dialog-composer-send { order: 4; }

/* Высоту ведёт autoGrow, поэтому ручной уголок не нужен: после него поле
   прыгало бы обратно при первом же символе. */
.dialog-composer-input {
  min-height: 44px;
  max-height: 240px;
  padding-top: 10px;
  padding-bottom: 10px;
  resize: none;
  line-height: 1.4;
}

.dialog-composer-send {
  display: flex;
}

.dialog-composer-file-input {
  display: none;
}

/* Кнопки в рост поля в одну строку: иначе при пустом поле ряд читался бы
   ступенькой. */
.dialog-composer-attach,
.dialog-composer-submit {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 44px;
}

.dialog-composer-attach {
  width: 44px;
  padding: 0;
}

.dialog-composer-attach-text {
  display: none;
}

.dialog-composer-file {
  display: inline-flex;
  align-items: center;
  justify-self: start;
  gap: 8px;
  max-width: 100%;
  min-height: 40px;
  padding: 5px 8px 5px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  font-size: 0.84rem;
}

.dialog-composer-file-icon {
  flex-shrink: 0;
  color: var(--muted);
}

.dialog-composer-file-name {
  min-width: 0;
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--heading);
}

.dialog-composer-file-size {
  flex-shrink: 0;
  color: var(--muted);
}

.dialog-composer-file-remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 22px;
  height: 22px;
  padding: 0;
  border: none;
  border-radius: 50%;
  background: transparent;
  color: var(--muted);
}

.dialog-composer-file-remove:hover {
  background: var(--danger-soft);
  color: var(--danger);
}

@media (pointer: coarse) {
  .dialog-composer-file-remove {
    width: 36px;
    height: 36px;
  }
}

/* Телефон: отправка — квадратной кнопкой со стрелкой, поле растёт до пяти строк. */
@media (max-width: 760px) {
  .dialog-composer {
    gap: 8px 6px;
    padding: 8px calc(8px + var(--safe-right)) 8px calc(8px + var(--safe-left));
  }

  .dialog-composer-input {
    max-height: 132px;
  }

  .dialog-composer-submit {
    width: 44px;
    padding: 0;
  }

  .dialog-composer-submit-text {
    display: none;
  }

  .dialog-composer-file {
    min-height: 44px;
    justify-self: stretch;
  }

  .dialog-composer-file-name {
    flex: 1 1 auto;
    max-width: none;
  }
}
</style>
