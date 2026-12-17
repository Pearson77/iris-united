<script setup lang="ts">
import { computed, nextTick, ref } from "vue"
import Icon from "@/components/Icon.vue"

const props = withDefaults(
  defineProps<{
    modelValue: string
    rows?: number
    placeholder?: string
    emailExclusion?: boolean
  }>(),
  { rows: 8, placeholder: "", emailExclusion: false },
)

const emit = defineEmits<{ (e: "update:modelValue", value: string): void }>()

const textarea = ref<HTMLTextAreaElement | null>(null)
const emailHint = ref("")
const emailExcludedFragments = computed(() => {
  if (!props.emailExclusion) return []
  return Array.from(props.modelValue.matchAll(/<no-email\b[^>]*>([\s\S]*?)(?:<\/no-email\s*>|$)/gi))
    .map((match) => match[1].replace(/<[^>]+>/g, "").trim())
    .filter(Boolean)
})

function toggleEmailExclusion() {
  const el = textarea.value
  if (!el || el.selectionStart === el.selectionEnd) {
    emailHint.value = "Сначала выделите фрагмент сообщения."
    return
  }
  const start = el.selectionStart
  const end = el.selectionEnd
  const before = props.modelValue.slice(0, start)
  const after = props.modelValue.slice(end)
  const insideTag = (position: number) => {
    const prefix = props.modelValue.slice(0, position)
    const opening = prefix.lastIndexOf("<")
    return opening > prefix.lastIndexOf(">") && /^<\/?[a-z]/i.test(prefix.slice(opening))
  }
  if (insideTag(start) || insideTag(end)) {
    emailHint.value = "Выделите текст или ссылку целиком, не захватывая только часть HTML-тега."
    return
  }
  if (before.endsWith("<no-email>") && after.startsWith("</no-email>")) {
    const selected = props.modelValue.slice(start, end)
    emit("update:modelValue", before.slice(0, -10) + selected + after.slice(11))
    void nextTick(() => {
      el.focus()
      el.setSelectionRange(start - 10, end - 10)
    })
    emailHint.value = "Выделенный фрагмент снова включён в письмо."
    return
  }
  wrapSelection("<no-email>", "</no-email>")
  emailHint.value = "Выделенный фрагмент получат только в MAX и Telegram. Повторное нажатие вернёт его в письмо."
}

function wrapSelection(before: string, after: string, fallback = "") {
  const el = textarea.value
  if (!el) return
  const value = props.modelValue
  const start = el.selectionStart
  const end = el.selectionEnd
  const selected = value.slice(start, end) || fallback
  emit("update:modelValue", value.slice(0, start) + before + selected + after + value.slice(end))
  const selStart = start + before.length
  const selEnd = selStart + selected.length
  void nextTick(() => {
    el.focus()
    el.setSelectionRange(selStart, selEnd)
  })
}

function insertLink() {
  const el = textarea.value
  if (!el) return
  const value = props.modelValue
  const start = el.selectionStart
  const end = el.selectionEnd
  const label = value.slice(start, end) || "текст ссылки"
  const before = '<a href="'
  // Результат: <a href="">текст</a>, курсор устанавливается между кавычками href.
  emit("update:modelValue", value.slice(0, start) + before + '">' + label + "</a>" + value.slice(end))
  const caret = start + before.length
  void nextTick(() => {
    el.focus()
    el.setSelectionRange(caret, caret)
  })
}

// В поле ещё не ставили курсор: у нетронутого <textarea> selectionStart равен
// нулю, и вставка «на место курсора» уехала бы в начало готового текста.
const everFocused = ref(false)

// Вставка плейсхолдера из списка под полем. Список — вне <textarea>, поэтому
// кнопки гасят mousedown: выделение и позиция курсора остаются те же, что были
// до клика, и подставлять есть куда. Курсор встаёт после вставленного текста,
// чтобы можно было сразу продолжить печатать.
function insertAtCursor(text: string) {
  const el = textarea.value
  if (!el) return
  const value = props.modelValue
  const start = everFocused.value ? el.selectionStart : value.length
  const end = everFocused.value ? el.selectionEnd : start
  emit("update:modelValue", value.slice(0, start) + text + value.slice(end))
  const caret = start + text.length
  void nextTick(() => {
    el.focus()
    el.setSelectionRange(caret, caret)
  })
}

defineExpose({ insertAtCursor })

function onInput(event: Event) {
  emit("update:modelValue", (event.target as HTMLTextAreaElement).value)
}

function onKeydown(event: KeyboardEvent) {
  if (!(event.ctrlKey || event.metaKey) || event.altKey) return
  const key = event.key.toLowerCase()
  if (key === "b") {
    event.preventDefault()
    wrapSelection("<b>", "</b>")
  } else if (key === "i") {
    event.preventDefault()
    wrapSelection("<i>", "</i>")
  } else if (key === "u") {
    event.preventDefault()
    wrapSelection("<u>", "</u>")
  }
}
</script>

<template>
  <div class="msg-editor">
    <div class="msg-editor-toolbar">
      <!-- Подпись кнопки — aria-label: title виден только при наведении мышью, на
           телефоне и в скринридере глиф «Ж» оставался без имени. -->
      <button type="button" class="msg-editor-btn" title="Жирный (Ctrl+B)" aria-label="Жирный" @click="wrapSelection('<b>', '</b>')">
        <span style="font-weight: 700">Ж</span>
      </button>
      <button type="button" class="msg-editor-btn" title="Курсив (Ctrl+I)" aria-label="Курсив" @click="wrapSelection('<i>', '</i>')">
        <span style="font-style: italic">К</span>
      </button>
      <button type="button" class="msg-editor-btn" title="Подчёркнутый (Ctrl+U)" aria-label="Подчёркнутый" @click="wrapSelection('<u>', '</u>')">
        <span style="text-decoration: underline">Ч</span>
      </button>
      <button type="button" class="msg-editor-btn" title="Зачёркнутый" aria-label="Зачёркнутый" @click="wrapSelection('<del>', '</del>')">
        <span style="text-decoration: line-through">З</span>
      </button>
      <span class="msg-editor-sep" aria-hidden="true"></span>
      <button type="button" class="msg-editor-btn" title="Моноширинный" aria-label="Моноширинный" @click="wrapSelection('<code>', '</code>')">
        <span style="font-family: ui-monospace, 'Cascadia Code', Consolas, monospace; font-size: 0.8rem">&lt;/&gt;</span>
      </button>
      <button type="button" class="msg-editor-btn" title="Выделенный" aria-label="Выделенный" @click="wrapSelection('<mark>', '</mark>')">
        <!-- design-token-exempt: образец того, как <mark> выглядит в мессенджере
             у получателя, — цвета фиксированы там и от нашей темы не зависят. -->
        <span style="background: #fde68a; color: #1f2937; padding: 0 3px; border-radius: 2px">В</span>
      </button>
      <button type="button" class="msg-editor-btn" title="Заголовок" aria-label="Заголовок" @click="wrapSelection('<h1>', '</h1>')">
        <span style="font-weight: 700">H</span>
      </button>
      <button type="button" class="msg-editor-btn" title="Цитата" aria-label="Цитата" @click="wrapSelection('<blockquote>', '</blockquote>')">
        <span style="font-weight: 700">&#8220;</span>
      </button>
      <span class="msg-editor-sep" aria-hidden="true"></span>
      <button type="button" class="msg-editor-btn" title="Ссылка" aria-label="Ссылка" @click="insertLink">
        <Icon name="link" :size="16" />
      </button>
      <template v-if="emailExclusion">
        <span class="msg-editor-sep" aria-hidden="true"></span>
        <button type="button" class="msg-editor-btn msg-editor-email-exclusion"
          title="Выделенный текст останется в MAX и Telegram; в письмо он не попадёт"
          aria-label="Не отправлять выделенный текст по email"
          @mousedown.prevent @click="toggleEmailExclusion">
          Не отправлять по email
        </button>
      </template>
    </div>
    <textarea
      ref="textarea"
      class="textarea msg-editor-area"
      :value="modelValue"
      :rows="rows"
      :placeholder="placeholder"
      @input="onInput"
      @keydown="onKeydown"
      @focus="everFocused = true"
    ></textarea>
    <p v-if="emailExclusion && emailHint" class="table-note" role="status">{{ emailHint }}</p>
    <div v-if="emailExcludedFragments.length" class="msg-editor-email-fragments">
      <strong>Только MAX и Telegram — в письме этого текста не будет:</strong>
      <div v-for="(fragment, index) in emailExcludedFragments" :key="index" class="msg-editor-email-fragment">{{ fragment }}</div>
    </div>
  </div>
</template>

<style scoped>
.msg-editor-email-exclusion { width: auto; padding-inline: 10px; font-size: 0.8rem; }
.msg-editor-email-fragments { margin-top: 8px; padding: 10px 12px; border: 1px solid var(--border); border-left: 3px solid var(--warning); border-radius: 6px; font-size: 0.85rem; }
.msg-editor-email-fragment { white-space: pre-wrap; margin-top: 6px; padding-top: 6px; border-top: 1px solid var(--border); }
</style>
