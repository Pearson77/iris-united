<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue"
import { useRouter } from "vue-router"
import { useBroadcastsStore } from "@/stores/broadcasts"
import { useToast } from "@/composables/useToast"
import { useAuthStore } from "@/stores/auth"
import { useQuerySync } from "@/composables/useQuerySync"
import { useBroadcastAuthors } from "@/composables/useBroadcastAuthors"
import PageHeader from "@/components/ui/PageHeader.vue"
import TabNav from "@/components/ui/TabNav.vue"
import EmptyState from "@/components/EmptyState.vue"
import LoadingSpinner from "@/components/LoadingSpinner.vue"
import ErrorBanner from "@/components/ErrorBanner.vue"
import RecurrenceEditorModal from "@/views/sender/RecurrenceEditorModal.vue"
import { formatDateTime } from "@/utils/datetime"
import { describeRecurrence } from "@/utils/formatters"
import type { BroadcastRecurrence } from "@/types"
import type { RecurrencePayload } from "@/api/broadcasts"

const router = useRouter()
const store = useBroadcastsStore()
const auth = useAuthStore()
// Ошибки действий показываем уведомлением в правом нижнем углу — страница
// при этом остаётся на месте, а баннер вверху резервируем за ошибками загрузки.
const toast = useToast()

const canSeeAll = computed(() => auth.canViewAllBroadcasts)
const canCreate = computed(() => auth.canCreateBroadcast)
const tab = ref<string>(canSeeAll.value ? "all" : "mine")
useQuerySync({ tab })
// Недоступная вкладка «Все» заменяется вкладкой «Мои».
if (tab.value === "all" && !canSeeAll.value) tab.value = "mine"

const tabs = computed(() => {
  const list = [{ key: "mine", label: "Мои шаблоны" }]
  if (canSeeAll.value) list.unshift({ key: "all", label: "Все шаблоны" })
  return list
})

const error = ref("")
const recurrences = computed(() => store.recurrences)
const loading = computed(() => store.recurrencesLoading)

const isModalOpen = ref(false)
const editing = ref<BroadcastRecurrence | null>(null)

// Автора показываем как «Фамилия И.О.» — колонка есть только на вкладке «Все шаблоны»,
// поэтому справочник имён грузим лишь тем, кому она доступна.
const { ensureAuthorNames, authorLabel } = useBroadcastAuthors()

async function load() {
  error.value = ""
  try {
    if (canSeeAll.value) void ensureAuthorNames()
    await store.loadRecurrences({ scope: tab.value === "all" ? "all" : "mine" })
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Не удалось загрузить шаблоны"
  }
}

watch(tab, () => {
  if (tab.value === "all" && !canSeeAll.value) tab.value = "mine"
  void load()
})

function openEdit(rec: BroadcastRecurrence) {
  editing.value = rec
  isModalOpen.value = true
}
function closeModal() {
  isModalOpen.value = false
  editing.value = null
}
async function saveSchedule(payload: RecurrencePayload) {
  if (!editing.value) return
  await store.saveRecurrence("edit", editing.value.id, payload)
}
// Пока запрос в полёте, тумблер этой строки заблокирован: иначе быстрым
// повторным кликом можно отправить встречное переключение и получить состояние,
// обратное последнему клику.
const switching = ref<Set<number>>(new Set())

async function toggle(rec: BroadcastRecurrence, event: Event) {
  const input = event.target as HTMLInputElement
  error.value = ""
  switching.value = new Set(switching.value).add(rec.id)
  try {
    await store.switchRecurrence(rec.id, input.checked)
  } catch (e) {
    // Тумблер уже перерисован браузером, а is_active в сторе не изменился, так
    // что сам по себе он назад не вернётся — возвращаем вручную.
    input.checked = rec.is_active
    toast.error(e instanceof Error ? e.message : "Не удалось изменить шаблон")
  } finally {
    const next = new Set(switching.value)
    next.delete(rec.id)
    switching.value = next
  }
}
async function remove(rec: BroadcastRecurrence) {
  if (!confirm("Удалить шаблон рассылки?")) return
  error.value = ""
  try {
    await store.removeRecurrence(rec.id)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось удалить шаблон")
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="page">
    <PageHeader
      title="Шаблоны рассылок"
      description="Повторяющиеся по расписанию рассылки. Активные шаблоны отправляются автоматически."
    >
      <template #actions>
        <button
          v-if="canCreate"
          class="btn btn-primary"
          type="button"
          @click="router.push('/communications/templates/new')"
        >
          Создать шаблон
        </button>
      </template>
    </PageHeader>

    <TabNav v-if="tabs.length > 1" v-model="tab" :tabs="tabs" />

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <LoadingSpinner v-if="loading && !recurrences.length" />
    <EmptyState v-else-if="!recurrences.length" message="Шаблоны не найдены" />

    <div v-else class="table-shell">
      <table class="data-table">
        <thead>
          <tr>
            <th>Название</th>
            <th>Расписание</th>
            <th>Статус</th>
            <th v-if="tab === 'all'">Автор</th>
            <th>Следующий запуск</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <!-- data-label — подписи полей в карточке, в которую строка превращается на
               телефоне (см. «Адаптивная таблица» в style.css). -->
          <tr v-for="rec in recurrences" :key="rec.id">
            <td class="td-primary">
              <span
                class="table-link"
                style="cursor: pointer"
                @click="router.push('/communications/broadcasts/' + rec.broadcast_id)"
              >
                {{ rec.broadcast_title || "—" }}
              </span>
            </td>
            <td data-label="Расписание"><span class="table-note">{{ describeRecurrence(rec) }}</span></td>
            <!-- Тумблер вместо кнопки «Включить/Выключить»: активность — это
                 состояние шаблона, а не разовое действие, и переключатель
                 показывает текущее состояние и способ его сменить одним
                 элементом. Заодно ушло дублирование бейджа в этой колонке и
                 кнопки в колонке действий. -->
            <td data-label="Статус">
              <label class="switch-field">
                <span class="switch">
                  <input
                    type="checkbox"
                    role="switch"
                    :checked="rec.is_active"
                    :disabled="switching.has(rec.id)"
                    @change="toggle(rec, $event)"
                  />
                  <span class="switch-track"></span>
                  <span class="switch-thumb"></span>
                </span>
                <span class="switch-field-label">{{ rec.is_active ? "Активен" : "Выключен" }}</span>
              </label>
            </td>
            <td v-if="tab === 'all'" class="td-hidden-phone" data-label="Автор">
              <span class="table-note">{{ authorLabel(rec) }}</span>
            </td>
            <td data-label="Следующий запуск">
              <span class="table-note">{{ rec.is_active ? formatDateTime(rec.next_run_at) : "—" }}</span>
            </td>
            <td class="cell-actions">
              <div class="action-row">
                <button class="btn btn-secondary btn-sm" type="button" @click="router.push('/communications/broadcasts/' + rec.broadcast_id)">
                  Просмотр
                </button>
                <button class="btn btn-secondary btn-sm" type="button" @click="openEdit(rec)">Расписание</button>
                <button class="btn btn-danger btn-sm" type="button" @click="remove(rec)">Удалить</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <RecurrenceEditorModal
      :open="isModalOpen"
      :title="editing?.broadcast_title ?? ''"
      :initial="editing"
      :on-save="saveSchedule"
      @close="closeModal"
    />
  </div>
</template>
