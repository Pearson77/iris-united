<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue"
import type { BroadcastAttachmentKind } from "@/types"
import Icon from "@/components/Icon.vue"
import {
  BROADCAST_ATTACHMENT_ACCEPT,
  inferBroadcastAttachmentKind,
  validateBroadcastAttachment,
} from "@/utils/attachments"

const file = defineModel<File | null>("file", { required: true })
const type = defineModel<BroadcastAttachmentKind>("type", { required: true })

// В режиме редактирования сюда приходит уже сохранённое вложение — показываем его,
// пока не выбран новый файл (бэкенд сохраняет текущее, если файл не заменяли).
const props = defineProps<{
  existing?: { name?: string | null; url?: string | null; type?: BroadcastAttachmentKind | null } | null
}>()

const input = ref<HTMLInputElement | null>(null)
const dragging = ref(false)
const typeTouched = ref(false)
const objectUrl = ref<string | null>(null)
const error = ref("")

const accept = BROADCAST_ATTACHMENT_ACCEPT

const TYPE_OPTIONS: { value: BroadcastAttachmentKind; label: string }[] = [
  { value: "image", label: "Изображение" },
  { value: "video", label: "Видео" },
  { value: "document", label: "Документ" },
]

watch(file, (value) => {
  if (objectUrl.value) {
    URL.revokeObjectURL(objectUrl.value)
    objectUrl.value = null
  }
  if (value && (value.type.startsWith("image/") || value.type.startsWith("video/"))) {
    objectUrl.value = URL.createObjectURL(value)
  }
})

onBeforeUnmount(() => {
  if (objectUrl.value) URL.revokeObjectURL(objectUrl.value)
})

const hasExisting = computed(() => !!(props.existing && (props.existing.name || props.existing.url)))
const showCard = computed(() => !!file.value || hasExisting.value)
const showingExisting = computed(() => !file.value && hasExisting.value)

const previewUrl = computed(() => objectUrl.value || (!file.value ? props.existing?.url : null) || null)
const previewIsImage = computed(() =>
  file.value ? file.value.type.startsWith("image/") : props.existing?.type === "image",
)
const previewIsVideo = computed(() =>
  file.value ? file.value.type.startsWith("video/") : props.existing?.type === "video",
)
const thumbIcon = computed(() => {
  const kind = file.value ? type.value : props.existing?.type
  if (kind === "video") return "video"
  if (kind === "image") return "image"
  return "file"
})
const fileName = computed(() => file.value?.name || props.existing?.name || "Вложение")

function pick() {
  input.value?.click()
}

async function setFile(value: File | null) {
  error.value = ""
  if (!value) {
    file.value = null
    return
  }
  // Тип для проверки: явно выбранный пользователем либо определённый по файлу.
  const kind = typeTouched.value ? type.value : inferBroadcastAttachmentKind(value)
  const problem = await validateBroadcastAttachment(value, kind)
  if (problem) {
    error.value = problem
    // Некорректный файл не принимаем — прежнее валидное вложение остаётся.
    if (input.value) input.value.value = ""
    return
  }
  file.value = value
  if (!typeTouched.value) type.value = kind
}

function onChange(event: Event) {
  const el = event.target as HTMLInputElement
  void setFile(el.files?.[0] ?? null)
}

function onDrop(event: DragEvent) {
  dragging.value = false
  const dropped = event.dataTransfer?.files?.[0]
  if (dropped) void setFile(dropped)
}

async function selectType(value: BroadcastAttachmentKind) {
  if (value === type.value) return
  // При смене категории для уже выбранного файла проверяем его по новым правилам.
  if (file.value) {
    const problem = await validateBroadcastAttachment(file.value, value)
    if (problem) {
      error.value = problem
      return
    }
  }
  error.value = ""
  type.value = value
  typeTouched.value = true
}

function remove() {
  void setFile(null)
  typeTouched.value = false
  error.value = ""
  if (input.value) input.value.value = ""
}
</script>

<template>
  <div class="attach">
    <input ref="input" class="attach-input" type="file" :accept="accept" @change="onChange" />

    <button
      v-if="!showCard"
      type="button"
      class="attach-drop"
      :class="{ 'attach-drop-over': dragging }"
      @click="pick"
      @dragover.prevent="dragging = true"
      @dragleave.prevent="dragging = false"
      @drop.prevent="onDrop"
    >
      <Icon name="upload" :size="22" />
      <span class="attach-drop-title">Перетащите файл или нажмите</span>
      <span class="attach-drop-hint">Изображение, видео или документ</span>
    </button>

    <div
      v-else
      class="attach-card"
      @dragover.prevent="dragging = true"
      @dragleave.prevent="dragging = false"
      @drop.prevent="onDrop"
      :class="{ 'attach-drop-over': dragging }"
    >
      <div class="attach-thumb">
        <img v-if="previewIsImage && previewUrl" :src="previewUrl" alt="" />
        <video v-else-if="previewIsVideo && previewUrl" :src="previewUrl" muted playsinline preload="metadata" />
        <Icon v-else :name="thumbIcon" :size="22" />
      </div>
      <div class="attach-info">
        <span class="attach-name">{{ fileName }}</span>
        <span v-if="showingExisting" class="attach-note">Текущее вложение — выберите файл, чтобы заменить</span>
        <div v-else class="attach-types">
          <button
            v-for="opt in TYPE_OPTIONS"
            :key="opt.value"
            type="button"
            class="attach-type"
            :class="{ active: type === opt.value }"
            @click="selectType(opt.value)"
          >
            {{ opt.label }}
          </button>
        </div>
      </div>
      <div class="attach-actions">
        <button type="button" class="btn btn-ghost btn-sm" @click="pick">Заменить</button>
        <button v-if="file" type="button" class="attach-remove" aria-label="Убрать вложение" @click="remove">
          <Icon name="x" :size="16" />
        </button>
      </div>
    </div>

    <p v-if="error" class="attach-error">{{ error }}</p>
    <p class="attach-rules">
      Изображение — до 50 МБ и 7680 × 7680 px (JPG, PNG, GIF, TIFF, BMP, HEIC).
      Видео — до 250 МБ (MP4, MOV, MKV, WEBM). Файл — до 1 ГБ.
    </p>
  </div>
</template>

<style scoped>
.attach {
  display: grid;
  gap: 8px;
}
.attach-input {
  display: none;
}
.attach-drop {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  width: 100%;
  min-height: 96px;
  padding: 16px;
  border: 1.5px dashed var(--border-strong);
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  color: var(--muted);
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease;
}
.attach-drop:hover,
.attach-drop-over {
  border-color: var(--accent);
  background: var(--accent-ghost);
  color: var(--text);
}
.attach-drop-title {
  font-weight: 600;
  font-size: 0.92rem;
}
.attach-drop-hint {
  font-size: 0.8rem;
}
.attach-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface);
  transition: border-color 0.15s ease;
}
.attach-thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 46px;
  height: 46px;
  flex-shrink: 0;
  border-radius: var(--radius-sm);
  background: var(--surface-muted);
  color: var(--muted);
  overflow: hidden;
}
.attach-thumb img,
.attach-thumb video {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.attach-info {
  display: grid;
  gap: 6px;
  min-width: 0;
  flex: 1;
}
.attach-name {
  font-weight: 600;
  font-size: 0.9rem;
  color: var(--heading);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.attach-note {
  font-size: 0.8rem;
  color: var(--muted);
}
.attach-types {
  display: inline-flex;
  border: 1px solid var(--border);
  border-radius: 999px;
  overflow: hidden;
  width: fit-content;
}
.attach-type {
  padding: 4px 12px;
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--muted);
  background: transparent;
  border: none;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
}
.attach-type + .attach-type {
  border-left: 1px solid var(--border);
}
.attach-type.active {
  background: var(--accent-soft);
  color: var(--accent-strong);
}
.attach-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.attach-remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border: none;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--danger);
  cursor: pointer;
}
.attach-remove:hover {
  background: var(--danger-soft);
}
.attach-error {
  margin: 0;
  font-size: 0.82rem;
  font-weight: 500;
  color: var(--danger);
}
.attach-rules {
  margin: 0;
  font-size: 0.76rem;
  line-height: 1.4;
  color: var(--muted);
}
</style>
