<script setup lang="ts">
import { ref } from "vue"
import Icon from "@/components/Icon.vue"
import {
  DEFAULT_BUTTON_REPLY,
  isValidButtonUrl,
  newButton,
  type EditableButton,
} from "@/utils/broadcastButtons"
import type { BroadcastButtonKind } from "@/types"

const buttons = defineModel<EditableButton[]>("buttons", { required: true })
const perRow = defineModel<number>("perRow", { required: true })

const MAX_PER_ROW = 8

// Раскрытые автоответы отслеживаем по ссылке на объект кнопки — стабильно при
// удалении и перетаскивании (индексы «плывут», ссылки — нет).
const openReplies = ref<EditableButton[]>([])
const dragIndex = ref<number | null>(null)
const dropIndex = ref<number | null>(null)

function isOpen(button: EditableButton) {
  return openReplies.value.includes(button)
}
function hasReply(button: EditableButton) {
  return !!button.reply_text && button.reply_text.trim().length > 0
}
function toggleReply(button: EditableButton) {
  const idx = openReplies.value.indexOf(button)
  if (idx >= 0) openReplies.value.splice(idx, 1)
  else openReplies.value.push(button)
}
function replyPreview(button: EditableButton) {
  const text = button.reply_text.trim()
  return text.length > 64 ? text.slice(0, 64) + "…" : text
}

function addButton() {
  buttons.value = [...buttons.value, newButton()]
}

// Тип кнопки. Переключение не стирает уже введённое: автор может передумать обратно, а
// сервер всё равно обнулит поля чужого типа при сохранении.
function setKind(button: EditableButton, kind: BroadcastButtonKind) {
  if (button.kind === kind) return
  button.kind = kind
  if (kind === "link") {
    const idx = openReplies.value.indexOf(button)
    if (idx >= 0) openReplies.value.splice(idx, 1)
  }
}

function urlInvalid(button: EditableButton) {
  return button.kind === "link" && button.url.trim().length > 0 && !isValidButtonUrl(button.url)
}
function removeButton(index: number) {
  const next = [...buttons.value]
  next.splice(index, 1)
  buttons.value = next
}

function decPerRow() {
  perRow.value = Math.max(1, (Math.floor(perRow.value) || 1) - 1)
}
function incPerRow() {
  perRow.value = Math.min(MAX_PER_ROW, (Math.floor(perRow.value) || 1) + 1)
}

function onDragStart(index: number, event: DragEvent) {
  dragIndex.value = index
  if (event.dataTransfer) event.dataTransfer.effectAllowed = "move"
}
function onDragOver(index: number) {
  if (dragIndex.value === null || dragIndex.value === index) {
    dropIndex.value = null
    return
  }
  dropIndex.value = index
}
function onDrop(index: number) {
  const from = dragIndex.value
  if (from === null || from === index) return
  const next = [...buttons.value]
  const [moved] = next.splice(from, 1)
  next.splice(index, 0, moved)
  buttons.value = next
  dragIndex.value = null
  dropIndex.value = null
}
function onDragEnd() {
  dragIndex.value = null
  dropIndex.value = null
}
</script>

<template>
  <div class="be">
    <div class="be-toolbar">
      <span class="be-hint">Порядок задаёт раскладку клавиатуры</span>
      <div class="be-stepper">
        <span class="be-stepper-label">Кнопок в строке</span>
        <button type="button" class="be-step" aria-label="Меньше кнопок в строке" @click="decPerRow">
          <Icon name="minus" :size="16" />
        </button>
        <span class="be-step-value">{{ perRow }}</span>
        <button type="button" class="be-step" aria-label="Больше кнопок в строке" @click="incPerRow">
          <Icon name="plus" :size="16" />
        </button>
      </div>
    </div>

    <div v-if="buttons.length" class="be-rows">
      <div
        v-for="(button, index) in buttons"
        :key="index"
        class="be-row"
        :class="{ 'be-row-drop': dropIndex === index, 'be-row-dragging': dragIndex === index }"
        @dragover.prevent="onDragOver(index)"
        @drop.prevent="onDrop(index)"
      >
        <span
          class="be-grip"
          draggable="true"
          aria-label="Перетащить кнопку"
          @dragstart="onDragStart(index, $event)"
          @dragend="onDragEnd"
        >
          <Icon name="grip" :size="18" />
        </span>
        <div class="be-main">
          <div class="be-line">
            <div class="be-kind" role="group" aria-label="Тип кнопки">
              <button
                type="button"
                class="be-kind-option"
                :class="{ active: button.kind !== 'link' }"
                title="Нажатие вернётся в бота: запишется ответ и уйдёт автоответ"
                @click="setKind(button, 'callback')"
              >
                <Icon name="message-circle" :size="14" /> Ответ
              </button>
              <button
                type="button"
                class="be-kind-option"
                :class="{ active: button.kind === 'link' }"
                title="Мессенджер откроет ссылку; нажатия таких кнопок не отслеживаются"
                @click="setKind(button, 'link')"
              >
                <Icon name="link" :size="14" /> Ссылка
              </button>
            </div>
            <input class="input" v-model="button.text" placeholder="Текст кнопки" />
            <button
              v-if="button.kind !== 'link'"
              type="button"
              class="be-icon"
              :class="{ active: isOpen(button) || hasReply(button) }"
              :title="hasReply(button) ? 'Автоответ задан' : `Добавить автоответ (по умолчанию «${DEFAULT_BUTTON_REPLY}»)`"
              aria-label="Автоответ на нажатие"
              @click="toggleReply(button)"
            >
              <Icon name="message-circle" :size="16" />
            </button>
            <button type="button" class="be-icon be-del" aria-label="Удалить кнопку" @click="removeButton(index)">
              <Icon name="trash" :size="16" />
            </button>
          </div>

          <div v-if="button.kind === 'link'" class="be-url">
            <input
              class="input"
              :class="{ 'be-url-invalid': urlInvalid(button) }"
              v-model="button.url"
              placeholder="https://example.ru/страница или {chat_link}"
              inputmode="url"
            />
            <span v-if="urlInvalid(button)" class="be-url-error">
              Адрес должен начинаться с http://, https:// или с плейсхолдера
            </span>
            <span v-else class="be-url-hint">
              Можно подставить <code>{chat_link}</code> — ссылку на чат группы получателя.
              Нажатия кнопок-ссылок не отслеживаются — в «Ответах на кнопки» их не будет.
            </span>
          </div>

          <div v-else-if="isOpen(button)" class="be-reply">
            <span class="be-reply-label"><Icon name="arrow-right" :size="14" /> Автоответ на нажатие</span>
            <textarea
              class="textarea"
              v-model="button.reply_text"
              rows="2"
              placeholder="Например: Спасибо, ваш ответ учтён."
            ></textarea>
            <span v-if="!hasReply(button)" class="be-reply-default">
              Если не заполнять, в ответ на нажатие уйдёт «{{ DEFAULT_BUTTON_REPLY }}».
            </span>
            <span class="be-reply-default">
              Работают те же плейсхолдеры, что и в тексте рассылки.
            </span>
            <span class="be-reply-default">
              Ответ приходит нажавшему в личную переписку с ботом — в том числе когда
              кнопку нажали в беседе. Остальные участники беседы его не увидят.
            </span>
          </div>
          <div v-else-if="hasReply(button)" class="be-reply-collapsed" @click="toggleReply(button)">
            <Icon name="arrow-right" :size="14" />
            <span>{{ replyPreview(button) }}</span>
          </div>
        </div>
      </div>
    </div>
    <p v-else class="be-empty">Кнопки не добавлены</p>

    <button type="button" class="btn btn-secondary btn-sm be-add" @click="addButton">
      <Icon name="plus" :size="16" /> Добавить кнопку
    </button>
  </div>
</template>

<style scoped>
.be {
  display: grid;
  gap: 12px;
}
.be-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.be-hint {
  font-size: 0.8rem;
  color: var(--muted);
}
.be-stepper {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.be-stepper-label {
  font-size: 0.8rem;
  color: var(--muted);
}
.be-step {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--text);
  cursor: pointer;
}
.be-step:hover {
  border-color: var(--accent);
}
.be-step-value {
  min-width: 16px;
  text-align: center;
  font-weight: 600;
  font-size: 0.9rem;
}
.be-rows {
  display: grid;
  gap: 8px;
}
.be-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface);
  transition: border-color 0.15s ease, box-shadow 0.15s ease, opacity 0.15s ease;
}
.be-row-drop {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-ring);
}
.be-row-dragging {
  opacity: 0.5;
}
.be-grip {
  display: inline-flex;
  align-items: center;
  padding-top: 8px;
  color: var(--muted);
  cursor: grab;
}
.be-grip:active {
  cursor: grabbing;
}
.be-main {
  display: grid;
  gap: 8px;
  flex: 1;
  min-width: 0;
}
.be-line {
  display: flex;
  align-items: center;
  gap: 8px;
}
.be-line .input {
  flex: 1;
  min-width: 0;
}
.be-kind {
  display: inline-flex;
  flex-shrink: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  overflow: hidden;
}
.be-kind-option {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 8px 10px;
  border: 0;
  background: var(--surface);
  color: var(--muted);
  font-size: 0.8rem;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
}
.be-kind-option + .be-kind-option {
  border-left: 1px solid var(--border);
}
.be-kind-option:hover {
  color: var(--text);
}
.be-kind-option.active {
  background: var(--accent-soft);
  color: var(--accent-strong);
}
.be-url {
  display: grid;
  gap: 4px;
}
.be-url-invalid {
  border-color: var(--danger);
}
.be-url-error {
  font-size: 0.78rem;
  color: var(--danger);
}
.be-url-hint {
  font-size: 0.78rem;
  color: var(--muted);
}
.be-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--muted);
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}
.be-icon:hover {
  border-color: var(--accent);
  color: var(--text);
}
.be-icon.active {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent-strong);
}
.be-del:hover {
  border-color: var(--danger);
  color: var(--danger);
}
.be-reply {
  display: grid;
  gap: 4px;
  padding-left: 2px;
}
.be-reply-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.8rem;
  color: var(--muted);
}
.be-reply-default {
  font-size: 0.78rem;
  color: var(--muted);
}
.be-reply-collapsed {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 0.82rem;
  color: var(--muted);
  cursor: pointer;
}
.be-reply-collapsed span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.be-empty {
  font-size: 0.85rem;
  color: var(--muted);
  margin: 0;
}
.be-add {
  justify-self: start;
}
</style>
