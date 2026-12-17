<script setup lang="ts">
// Список доступных плейсхолдеров под полем текста. Каждый — кнопка: клик
// подставляет плейсхолдер в текст на место курсора, а не заставляет набирать
// имя переменной руками (и ошибаться в нём).
import { computed } from "vue"
import { useCan } from "@/composables/useCan"
import type { CustomPlaceholderColumn } from "@/types"

// `text` — текущий текст сообщения. Нужен только чтобы предупредить о
// плейсхолдерах, которые в нём уже есть, но этому автору недоступны: чипы им не
// показываются, а вот открытый ранее шаблон вполне может их содержать.
const props = withDefaults(
  defineProps<{ columns?: CustomPlaceholderColumn[]; text?: string }>(),
  { columns: () => [], text: "" },
)

const can = useCan()

const emit = defineEmits<{ (e: "insert", value: string): void }>()

// Плейсхолдеры сгруппированы по смыслу и каждая группа занимает свою строку:
// в общем «облаке» кнопок обращение, части ФИО и ссылки сливались в один список,
// и выбрать нужное можно было только вчитавшись в каждую подпись.
// Ключи — подмножество переменных шаблонизатора sender-service
// (`TemplateEngine.variables`); `{max_user_id}` намеренно не показываем: в тексте
// сообщения он не нужен.
type Placeholder = { key: string; hint: string }

const PLACEHOLDER_GROUPS: Placeholder[][] = [
  [
    { key: "full_name", hint: "Фамилия Имя Отчество" },
    { key: "name", hint: "Имя Отчество" },
    { key: "short_name", hint: "Фамилия и инициалы" },
  ],
  [
    { key: "surname", hint: "Фамилия" },
    { key: "first_name", hint: "Имя" },
    { key: "patronymic", hint: "Отчество" },
  ],
  [{ key: "roles", hint: "роли получателя" }],
  [
    { key: "chat_link", hint: "чат учебной группы в MAX" },
    { key: "curator_chat_links", hint: "чаты всех курируемых групп" },
    { key: "max_profile_link", hint: "профиль получателя в MAX" },
    // Автор, а не «вы»: рассылку мог завести коллега, а подставится всё равно
    // профиль автора — так же, как это видит получатель.
    { key: "my_max_profile", hint: "профиль автора рассылки в MAX" },
  ],
  [{ key: "cloud_folder", hint: "личная папка сотрудника" }],
  [
    // Единственное число намеренно: у учебной группы один куратор-преподаватель
    // и один куратор-студент. Ключи остаются во множественном — они часть
    // контракта шаблонизатора и уже стоят в текстах отправленных рассылок.
    { key: "teacher_curators", hint: "куратор-преподаватель группы" },
    { key: "student_curators", hint: "куратор-студент группы" },
    { key: "group_students", hint: "алфавитный список студентов группы и регистрация в MAX" },
  ],
]

// Плейсхолдеры, которые в сценарии куратора не наполняются данными: роли и
// личная папка приходят из карточки сотрудника, а чаты всех курируемых групп —
// это набор адресата, а не получателя. Показывать их куратору значило бы
// предлагать переменную, на месте которой в сообщении окажется пустота.
// Порог тот же, что и у остальной аудитории шире группы, — `broadcasts.create.unit`
// (зам. заведующего кафедрой) и выше; бэкенд подставляет им пустые значения
// независимо от этого списка.
// `{group_students}` в этом списке нет намеренно: состав учебной группы отмерен
// правом видеть сами группы, а оно у куратора-преподавателя есть — ту же таблицу
// он открывает на карточке группы (см. `restricts_group_students` в users-service).
const RESTRICTED_KEYS = new Set(["roles", "cloud_folder", "curator_chat_links"])

const groups = computed(() =>
  PLACEHOLDER_GROUPS.map((group) =>
    group.filter((item) => !RESTRICTED_KEYS.has(item.key) || can.canCreateUnitBroadcasts()),
  ).filter((group) => group.length > 0),
)

// Недоступные плейсхолдеры, уже написанные в тексте. Молча подставить на их
// месте пустоту — значит дать человеку отправить сообщение с дырой там, где он
// ждал данные. Предупреждаем до отправки, но не мешаем: текст его, и он может
// оставить всё как есть.
const restrictedInText = computed(() => {
  if (can.canCreateUnitBroadcasts()) return []
  return [...RESTRICTED_KEYS].filter((key) => props.text.includes("{" + key + "}")).sort()
})

// mousedown.prevent — чтобы поле ввода не теряло фокус и выделение: вставлять
// плейсхолдер нужно ровно туда, где курсор стоял до клика.
function insert(key: string) {
  emit("insert", "{" + key + "}")
}
</script>

<template>
  <div class="placeholder-hints">
    <div class="placeholder-hints-title">Доступные плейсхолдеры — нажмите, чтобы вставить:</div>
    <div class="placeholder-hints-list">
      <div v-for="(group, index) in groups" :key="index" class="placeholder-hints-row">
        <button
          v-for="item in group"
          :key="item.key"
          type="button"
          class="placeholder-chip"
          :title="`Вставить {${item.key}}`"
          @mousedown.prevent="insert(item.key)"
        >
          <code>{{ '{' + item.key + '}' }}</code>
          <span>{{ item.hint }}</span>
        </button>
      </div>
      <!-- Столбцы загруженного Excel — своя строка: набор у каждой рассылки свой. -->
      <div v-if="columns.length" class="placeholder-hints-row">
        <button
          v-for="column in columns"
          :key="column.key"
          type="button"
          class="placeholder-chip"
          :title="`Вставить {${column.key}}`"
          @mousedown.prevent="insert(column.key)"
        >
          <code>{{ '{' + column.key + '}' }}</code>
          <span>{{ column.header }} из Excel</span>
        </button>
      </div>
    </div>
    <p v-if="restrictedInText.length" class="placeholder-hints-warning">
      В тексте есть плейсхолдеры, недоступные для вашей роли —
      <template v-for="(key, index) in restrictedInText" :key="key">
        <code>{{ '{' + key + '}' }}</code><span v-if="index < restrictedInText.length - 1">, </span>
      </template>.
      При отправке на их месте будет пусто.
    </p>
    <p class="placeholder-hints-note">
      Плейсхолдеры работают и в подписях кнопок, в адресах кнопок-ссылок и в автоответах.
    </p>
  </div>
</template>

<style scoped>
.placeholder-hints {
  margin-top: 8px;
}

.placeholder-hints-title {
  color: var(--muted);
  font-size: 0.9rem;
}

.placeholder-hints-list {
  display: grid;
  gap: 6px;
  margin-top: 6px;
}

/* Группа = строка. Внутри группы кнопки переносятся сами, если места мало. */
.placeholder-hints-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.placeholder-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  max-width: 100%;
  padding: 5px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--muted);
  font: inherit;
  font-size: 0.82rem;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.2s ease, background-color 0.2s ease, color 0.2s ease;
}

.placeholder-chip:hover,
.placeholder-chip:focus-visible {
  border-color: var(--accent);
  background: var(--accent-ghost);
  color: var(--heading);
}

.placeholder-chip code {
  color: var(--accent-strong);
  font-family: var(--font-mono);
  white-space: nowrap;
}

.placeholder-chip span {
  min-width: 0;
}

.placeholder-hints-note {
  margin: 8px 0 0;
  color: var(--muted);
  font-size: 0.9rem;
}

/* Предупреждение, а не ошибка: отправку оно не блокирует. */
.placeholder-hints-warning {
  margin: 8px 0 0;
  padding: 8px 12px;
  border-left: 3px solid var(--warning);
  border-radius: var(--radius-xs);
  background: var(--warning-soft);
  color: var(--text);
  font-size: 0.9rem;
}

.placeholder-hints-warning code {
  font-family: var(--font-mono);
  white-space: nowrap;
}
</style>
