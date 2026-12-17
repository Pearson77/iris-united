<script setup lang="ts">
import { ref, watch } from 'vue'
import type { ContactInput, ContactType } from '@/api/profiles'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import Icon from '@/components/Icon.vue'

// Редактор контактных данных: почта, телефон и публичные ссылки на соцсети.
// Полностью контролируемый через v-model (`ContactInput[]`). Пустые значения
// допускаются во время ввода; отфильтровать их следует при отправке формы.
const props = defineProps<{ modelValue: ContactInput[] }>()
const emit = defineEmits<{ 'update:modelValue': [value: ContactInput[]] }>()

const typeOptions: SelectOption<ContactType>[] = [
  { value: 'email', label: 'Почта' },
  { value: 'phone', label: 'Телефон' },
  { value: 'telegram', label: 'Telegram' },
  { value: 'vk', label: 'ВКонтакте' },
]

interface Row {
  uid: number
  type: ContactType
  value: string
}

let uidSeq = 0
const rows = ref<Row[]>([])

function toPayload(rs: Row[]): ContactInput[] {
  return rs.map((r) => ({ type: r.type, value: r.value }))
}

// Совпадает ли пришедшее извне значение с текущими строками (чтобы не сбрасывать
// ввод пользователя на каждый собственный emit).
function sameAsRows(value: ContactInput[]): boolean {
  if (value.length !== rows.value.length) return false
  return value.every((c, i) => c.type === rows.value[i].type && c.value === rows.value[i].value)
}

watch(
  () => props.modelValue,
  (value) => {
    if (sameAsRows(value)) return
    rows.value = value.map((c) => ({ uid: uidSeq++, type: c.type, value: c.value }))
  },
  { immediate: true, deep: true },
)

// Изменения строк (ввод/выбор типа) транслируем наружу.
watch(rows, () => emit('update:modelValue', toPayload(rows.value)), { deep: true })

function addRow(type: ContactType) {
  rows.value.push({ uid: uidSeq++, type, value: '' })
}

function removeRow(uid: number) {
  rows.value = rows.value.filter((r) => r.uid !== uid)
}

function placeholderFor(type: ContactType): string {
  if (type === 'email') return 'alekhin_m@mirea.ru'
  if (type === 'phone') return '+7 (900) 000-00-00'
  if (type === 'telegram') return 'https://t.me/username'
  return 'https://vk.com/username'
}

function inputTypeFor(type: ContactType): 'email' | 'tel' | 'url' {
  if (type === 'email') return 'email'
  if (type === 'phone') return 'tel'
  return 'url'
}
</script>

<template>
  <div class="contacts-editor">
    <p v-if="!rows.length" class="table-note">Контакты не добавлены.</p>
    <div v-for="row in rows" :key="row.uid" class="contact-row">
      <SelectMenu v-model="row.type" :options="typeOptions" aria-label="Тип контакта" />
      <input
        class="input"
        v-model="row.value"
        :type="inputTypeFor(row.type)"
        :placeholder="placeholderFor(row.type)"
        :aria-label="typeOptions.find((option) => option.value === row.type)?.label || 'Контакт'"
        autocomplete="off"
      />
      <button
        class="btn btn-ghost btn-icon"
        type="button"
        aria-label="Удалить контакт"
        @click="removeRow(row.uid)"
      >
        <Icon name="trash" :size="16" />
      </button>
    </div>
    <div class="button-row">
      <button class="btn btn-ghost add-contact" type="button" @click="addRow('email')">
        <Icon name="plus" :size="14" /><span>Добавить почту</span>
      </button>
      <button class="btn btn-ghost add-contact" type="button" @click="addRow('phone')">
        <Icon name="plus" :size="14" /><span>Добавить телефон</span>
      </button>
      <button class="btn btn-ghost add-contact" type="button" @click="addRow('telegram')">
        <Icon name="plus" :size="14" /><span>Добавить Telegram</span>
      </button>
      <button class="btn btn-ghost add-contact" type="button" @click="addRow('vk')">
        <Icon name="plus" :size="14" /><span>Добавить ВКонтакте</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.contacts-editor {
  display: grid;
  gap: 10px;
}
.contact-row {
  display: grid;
  grid-template-columns: 160px minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
}
/* Кнопки добавления — вспомогательные: не спорят по весу со строками контактов
   и с кнопкой сохранения формы. Селектор с `button` нужен, чтобы перебить
   глобальное `.button-row button:not(.select)` из style.css, которое иначе
   вернуло бы им полноразмерные отступы кнопки формы. */
.button-row button.add-contact {
  gap: 6px;
  padding: 6px 10px;
  min-height: 32px;
  font-size: 0.85rem;
  font-weight: 600;
  background: transparent;
  border-color: var(--border);
  color: var(--muted);
}
.button-row button.add-contact:hover {
  border-color: var(--accent);
  color: var(--accent-text);
}
.btn-icon {
  padding: 8px;
  color: var(--muted);
}
.btn-icon:hover {
  color: var(--danger);
}
@media (max-width: 560px) {
  .contact-row {
    grid-template-columns: minmax(0, 1fr) 44px;
    gap: 8px;
  }
  .contact-row .select-menu {
    grid-column: 1;
  }
  .contact-row .input {
    grid-column: 1 / -1;
    grid-row: 2;
    min-width: 0;
  }
  .contact-row .btn-icon {
    grid-column: 2;
    grid-row: 1;
    min-height: 44px;
  }
  .button-row button.add-contact {
    min-height: 44px;
  }
}
</style>
