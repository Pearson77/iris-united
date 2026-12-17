<script setup lang="ts">
import { computed, ref } from "vue"
import { messageAttachmentUrl, type DialogMessage } from "@/api/dialogs"
import { useCan } from "@/composables/useCan"
import { formatDateTime } from "@/utils/datetime"
import { shortName } from "@/utils/personName"
import {
  attachmentIconName,
  attachmentIsImage,
  attachmentTypeLabel,
  formatFileSize,
} from "@/utils/attachments"
import Icon from "@/components/Icon.vue"

// Одно сообщение ленты. Пометка нужна, чтобы отличить личный ответ сотрудника от
// того, что бот отправил сам: массовой рассылки, автоответа или системного события.
const props = defineProps<{ message: DialogMessage }>()

const can = useCan()

const isOutgoing = computed(() => props.message.direction === "out")
const isEvent = computed(() => props.message.kind === "event")

const KIND_LABELS: Record<string, string> = {
  broadcast: "рассылка",
  auto: "автоответ бота",
}

const kindLabel = computed(() => KIND_LABELS[props.message.kind] ?? "")

// Подпись автора — «Фамилия И.О.». Логин из `name` остаётся запасным вариантом:
// профиль автора мог быть удалён, и тогда ФИО взять неоткуда.
const authorLabel = computed(() => {
  if (!isOutgoing.value) return ""
  const author = props.message.author
  return shortName({ full_name: author.full_name }) || author.name || "бот"
})

// Ссылка на карточку автора — по тому же правилу, что и ссылка на собеседника:
// без права на справочник она уводила бы на «Нет доступа».
const authorLink = computed(() => {
  const profileId = props.message.author.profile_id
  if (!isOutgoing.value || !profileId || !can.canViewProfile()) return null
  return `/structure/employees/${profileId}`
})

const channelLabel = computed(() => (props.message.channel === "telegram" ? "TG" : "MAX"))

// Превью, которое не загрузилось (ссылка мессенджера живёт недолго), заменяется
// иконкой: сломанная картинка в ленте выглядит как потерянное вложение.
const brokenPreviews = ref<string[]>([])

const attachments = computed(() =>
  props.message.attachments.map((item, index) => {
    const key = `${props.message.id}-${index}`
    // Своё вложение отдаёт сервис; у пришедшего из мессенджера файла есть только
    // его ссылка, а иногда нет и её.
    const href = item.file_id
      ? messageAttachmentUrl(props.message.dialog_id, props.message.id)
      : item.url || ""
    const label = attachmentTypeLabel(item.type)
    // Имя файла есть не всегда — тогда подписью работает тип вложения.
    const name = (item.filename || "").trim() || label
    const notes = [name === label ? "" : label, formatFileSize(item.size)].filter(Boolean)
    if (!href) notes.push("файл остался в мессенджере")
    return {
      key,
      href,
      name,
      note: notes.join(" · "),
      icon: attachmentIconName(item.type),
      preview:
        href && attachmentIsImage(item.type) && !brokenPreviews.value.includes(key) ? href : "",
    }
  }),
)

function markPreviewBroken(key: string) {
  if (!brokenPreviews.value.includes(key)) brokenPreviews.value = [...brokenPreviews.value, key]
}
</script>

<template>
  <p v-if="isEvent" class="dialog-event table-note">
    {{ message.text }} · {{ formatDateTime(message.created_at) }}
  </p>

  <article v-else class="dialog-bubble-row" :class="{ 'dialog-bubble-row-out': isOutgoing }">
    <div class="dialog-bubble" :class="{ 'dialog-bubble-out': isOutgoing }">
      <p v-if="kindLabel" class="dialog-bubble-kind">{{ kindLabel }}</p>
      <p v-if="message.text" class="dialog-bubble-text">{{ message.text }}</p>

      <ul v-if="attachments.length" class="dialog-attachments">
        <li v-for="item in attachments" :key="item.key">
          <a
            class="dialog-attachment"
            :class="{ 'dialog-attachment-plain': !item.href }"
            :href="item.href || undefined"
            target="_blank"
            rel="noopener"
          >
            <span class="dialog-attachment-thumb">
              <img
                v-if="item.preview"
                :src="item.preview"
                :alt="item.name"
                @error="markPreviewBroken(item.key)"
              />
              <Icon v-else :name="item.icon" :size="18" />
            </span>
            <span class="dialog-attachment-info">
              <span class="dialog-attachment-name">{{ item.name }}</span>
              <span v-if="item.note" class="dialog-attachment-note">{{ item.note }}</span>
            </span>
          </a>
        </li>
      </ul>

      <p class="dialog-bubble-meta">
        <span v-if="authorLabel">
          <RouterLink
            v-if="authorLink"
            class="dialog-bubble-author"
            :to="authorLink"
          >{{ authorLabel }}</RouterLink>
          <template v-else>{{ authorLabel }}</template>
          ·
        </span>
        <span>{{ channelLabel }} · {{ formatDateTime(message.created_at) }}</span>
        <span v-if="message.status === 'failed'" class="dialog-bubble-failed">
          · не доставлено{{ message.error ? `: ${message.error}` : "" }}
        </span>
      </p>
    </div>
  </article>
</template>

<style scoped>
.dialog-event {
  margin: 8px auto;
  text-align: center;
  font-size: 12px;
}

.dialog-bubble-row {
  display: flex;
  margin-bottom: 10px;
}

.dialog-bubble-row-out {
  justify-content: flex-end;
}

.dialog-bubble {
  max-width: min(560px, 78%);
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface);
}

.dialog-bubble-out {
  border-color: transparent;
  background: var(--accent-soft);
}

.dialog-bubble-kind {
  margin: 0 0 4px;
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
}

.dialog-bubble-text {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  /* Панель красит все свои <p> в приглушённый цвет — тексту сообщения это не
     подходит, он здесь главный. */
  color: var(--text);
}

.dialog-attachments {
  display: grid;
  gap: 6px;
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}

.dialog-attachment {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px 6px 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-solid);
  color: var(--text);
  transition: border-color 0.15s ease, background 0.15s ease;
}

.dialog-attachment:hover {
  border-color: var(--accent);
  background: var(--accent-ghost);
}

.dialog-attachment-plain,
.dialog-attachment-plain:hover {
  border-color: var(--border);
  background: transparent;
  cursor: default;
}

.dialog-attachment-thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 38px;
  height: 38px;
  border-radius: var(--radius-sm);
  background: var(--surface-muted);
  color: var(--muted);
  overflow: hidden;
}

.dialog-attachment-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.dialog-attachment-info {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.dialog-attachment-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--heading);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dialog-attachment-note {
  font-size: 11px;
  color: var(--muted);
}

.dialog-bubble-meta {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--muted);
}

.dialog-bubble-author {
  color: var(--link-color);
  font-weight: 600;
}

.dialog-bubble-author:hover {
  text-decoration: underline;
}

.dialog-bubble-failed {
  color: var(--danger);
}

/* На телефоне 78% ширины оставляли пузырю ~260px — длинное сообщение вытягивалось
   в узкую колонку. */
@media (max-width: 760px) {
  .dialog-bubble {
    max-width: 88%;
  }
}
</style>
