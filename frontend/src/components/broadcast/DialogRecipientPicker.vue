<script setup lang="ts">
import { computed, ref, watch } from "vue"
import { lookupAudience, type AudienceLookupPerson } from "@/api/audience"
import { messengerList } from "@/utils/messengers"
import type { DialogChannel } from "@/api/dialogs"

// Выбор ОДНОГО получателя для диалога. В отличие от AudiencePicker здесь нет ни
// категорий аудитории, ни множественного выбора: диалог по определению адресован
// одному человеку, и бэкенд это же и проверяет.
//
// Поиск идёт через ту же ручку, что и «Поиск студентов и групп»: users-service ищет по
// частичному совпадению ФИО и сам сужает выдачу до тех, кому отправитель вправе писать,
// поэтому отдельного гейтинга по правам здесь не нужно.
const profileId = defineModel<number | null>("profileId", { required: true })
const props = defineProps<{ channel?: DialogChannel }>()

const query = ref("")
const menuOpen = ref(false)
const highlight = ref(0)
const loading = ref(false)
const error = ref("")
const suggestions = ref<AudienceLookupPerson[]>([])
const selected = ref<AudienceLookupPerson | null>(null)

let searchTimer: number | undefined
const MIN_QUERY = 3

const selectedNote = computed(() => (selected.value ? messengerList(selected.value) : ""))
const selectedUnreachable = computed(() => {
  if (!selected.value) return false
  if (!props.channel) return selected.value.max_user_id == null && selected.value.telegram_user_id == null
  return props.channel === "max"
    ? selected.value.max_user_id == null
    : selected.value.telegram_user_id == null
})
const channelLabel = computed(() => (props.channel ? props.channel === "max" ? "MAX" : "Telegram" : "мессенджер"))

async function runSearch() {
  const text = query.value.trim()
  if (text.length < MIN_QUERY) {
    suggestions.value = []
    return
  }
  loading.value = true
  error.value = ""
  try {
    const res = await lookupAudience([text])
    suggestions.value = res.people.filter((person) =>
      !props.channel ? person.max_user_id != null || person.telegram_user_id != null : props.channel === "max"
        ? person.max_user_id != null
        : person.telegram_user_id != null,
    )
    highlight.value = 0
    menuOpen.value = true
  } catch (e) {
    suggestions.value = []
    error.value = e instanceof Error ? e.message : "Не удалось выполнить поиск"
  } finally {
    loading.value = false
  }
}

watch(query, () => {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(runSearch, 350)
})

// Получателя, предвыбранного из профиля (`?profile_id=`), разрешаем через audience
// API. Обычная карточка профиля намеренно скрывает технические MAX/TG ID, тогда как
// этот API возвращает их только для доступной автору области рассылки.
watch(
  profileId,
  async (id) => {
    if (id == null) {
      selected.value = null
      return
    }
    if (selected.value?.id === id) return
    try {
      const result = await lookupAudience([], [id])
      selected.value = result.people.find((person) => person.id === id) ?? {
        id,
        full_name: `Профиль #${id}`,
        kind: "staff",
        max_user_id: null,
        telegram_user_id: null,
      }
    } catch {
      // Профиль недоступен (нет прав/удалён) — покажем хотя бы, что кто-то выбран.
      selected.value = { id, full_name: `Профиль #${id}`, kind: "staff", max_user_id: null, telegram_user_id: null }
    }
  },
  { immediate: true },
)

function select(person: AudienceLookupPerson) {
  selected.value = person
  profileId.value = person.id
  query.value = ""
  suggestions.value = []
  menuOpen.value = false
}

function clear() {
  selected.value = null
  profileId.value = null
}

function closeMenuSoon() {
  window.setTimeout(() => (menuOpen.value = false), 120)
}

function onKeydown(e: KeyboardEvent) {
  const n = suggestions.value.length
  if (e.key === "ArrowDown") {
    e.preventDefault()
    highlight.value = n ? (highlight.value + 1) % n : 0
  } else if (e.key === "ArrowUp") {
    e.preventDefault()
    highlight.value = n ? (highlight.value - 1 + n) % n : 0
  } else if (e.key === "Enter") {
    e.preventDefault()
    const person = suggestions.value[highlight.value]
    if (person) select(person)
  } else if (e.key === "Escape") {
    menuOpen.value = false
  }
}
</script>

<template>
  <div class="dialog-recipient">
    <div class="typeahead">
      <input
        v-model="query"
        class="input"
        type="search"
        placeholder="Начните вводить фамилию или ФИО"
        autocomplete="off"
        @focus="menuOpen = true"
        @keydown="onKeydown"
        @blur="closeMenuSoon"
      />
      <ul v-if="menuOpen && suggestions.length" class="typeahead-menu">
        <li
          v-for="(p, i) in suggestions"
          :key="p.id"
          class="typeahead-item"
          :class="{ 'is-active': i === highlight }"
          @mousedown.prevent="select(p)"
          @mouseenter="highlight = i"
        >
          {{ p.full_name }}
          <span class="typeahead-note">{{ messengerList(p) || "без бота" }}</span>
        </li>
      </ul>
    </div>

    <p v-if="error" class="table-note recipient-error">{{ error }}</p>
    <p v-else-if="loading" class="table-note">Поиск…</p>
    <p v-else-if="query.trim().length >= 3 && !suggestions.length" class="table-note">
      Никого не найдено. Возможно, этот человек вне вашей области рассылки.
    </p>

    <div v-if="selected" class="chip-row">
      <span class="entity-chip">
        {{ selected.full_name }}
        <span v-if="selectedNote" class="table-note">· {{ selectedNote }}</span>
        <button type="button" class="entity-chip-remove" aria-label="Убрать получателя" @click="clear">×</button>
      </span>
    </div>
    <p v-else class="table-note">Получатель не выбран.</p>

    <p v-if="selectedUnreachable" class="table-note recipient-error">
      У получателя не привязан {{ channelLabel }} — сообщение доставить не получится.
    </p>
  </div>
</template>

<style scoped>
/* Автоподсказка и плашка выбранного человека повторяют оформление AudiencePicker,
   чтобы два конструктора выглядели одинаково. */
.typeahead {
  position: relative;
}
.typeahead-menu {
  position: absolute;
  z-index: 20;
  top: calc(100% + 4px);
  left: 0;
  right: 0;
  margin: 0;
  padding: 4px;
  list-style: none;
  max-height: 240px;
  overflow-y: auto;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-strong);
}
.typeahead-item {
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  font-size: 0.86rem;
  cursor: pointer;
}
.typeahead-item.is-active,
.typeahead-item:hover {
  background: var(--accent-ghost);
  color: var(--accent-strong);
}
.typeahead-note {
  float: right;
  margin-left: 10px;
  font-size: 0.78rem;
  color: var(--text-muted);
}
.chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}
.entity-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px 5px 12px;
  font-size: 0.84rem;
  font-weight: 500;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent-strong);
  border: 1px solid var(--accent);
}
.entity-chip-remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: none;
  border-radius: 50%;
  background: transparent;
  color: inherit;
  font-size: 1rem;
  line-height: 1;
  cursor: pointer;
}
.entity-chip-remove:hover {
  background: var(--accent);
  color: var(--on-accent);
}
.recipient-error {
  color: var(--danger);
}
.dialog-recipient .table-note {
  margin-top: 8px;
}
</style>
