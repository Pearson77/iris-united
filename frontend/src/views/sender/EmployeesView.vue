<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue"
import { useDirectoryStore } from "@/stores/directory"
import { useAutoRefresh } from "@/composables/useAutoRefresh"
import LoadingSpinner from "@/components/LoadingSpinner.vue"
import EmptyState from "@/components/EmptyState.vue"
import ErrorBanner from "@/components/ErrorBanner.vue"
import type { Employee, Role } from "@/types"

type SortKey = "id" | "full_name" | "max_user_id" | "roles"

const store = useDirectoryStore()
const employees = computed<Employee[]>(() => store.employees)
const roles = computed<Role[]>(() => store.roles)
const search = ref(store.employeeSearch)
const roleFilter = ref<number | undefined>(undefined)
const loading = computed(() => store.employeesLoading && !store.hasLoadedEmployees)
const saving = ref(false)
const error = ref("")
const formError = ref("")
const editingId = ref<number | null>(null)
const isFormModalOpen = ref(false)
// По умолчанию — сортировка по роли от большей к меньшей.
const sortKey = ref<SortKey>("roles")
const sortDirection = ref<"asc" | "desc">("desc")
const form = reactive({
  full_name: "",
  surname: "",
  first_name: "",
  patronymic: "",
  max_user_id: "",
  role_ids: [] as number[],
})

const isEditing = computed(() => editingId.value !== null)
const formTitle = computed(() => (isEditing.value ? "Редактирование сотрудника" : "Новый сотрудник"))
const formSubmitLabel = computed(() => (isEditing.value ? "Сохранить" : "Создать"))

function resetForm() {
  editingId.value = null
  form.full_name = ""
  form.surname = ""
  form.first_name = ""
  form.patronymic = ""
  form.max_user_id = ""
  form.role_ids = []
  formError.value = ""
}

function openCreateModal() {
  resetForm()
  isFormModalOpen.value = true
}

function openEditModal(employee: Employee) {
  editingId.value = employee.id
  form.full_name = employee.full_name
  form.surname = employee.surname
  form.first_name = employee.first_name
  form.patronymic = employee.patronymic
  form.max_user_id = String(employee.max_user_id)
  form.role_ids = employee.roles.map((role: Role) => role.id)
  formError.value = ""
  isFormModalOpen.value = true
}

function closeFormModal() {
  isFormModalOpen.value = false
  resetForm()
}

function setSort(key: SortKey) {
  if (sortKey.value === key) {
    sortDirection.value = sortDirection.value === "asc" ? "desc" : "asc"
    return
  }
  sortKey.value = key
  sortDirection.value = key === "roles" ? "desc" : "asc"
}

function getRolePriority(employee: Employee) {
  const roleNames = employee.roles?.map((role) => role.name.toLocaleLowerCase("ru")) || []
  if (roleNames.some((name) => name.includes("ответ"))) return 2
  if (roleNames.length > 0) return 1
  return 0
}

function getMinRoleId(employee: Employee) {
  if (!employee.roles?.length) return Number.POSITIVE_INFINITY
  return Math.min(...employee.roles.map((role) => role.id))
}

const sortedEmployees = computed(() => {
  const query = search.value.trim().toLocaleLowerCase("ru")
  const items = employees.value.filter((employee) => {
    if (!query) return true
    return employee.full_name.toLocaleLowerCase("ru").includes(query)
  })
  const direction = sortDirection.value === "asc" ? 1 : -1
  items.sort((a, b) => {
    if (sortKey.value === "id") return (a.id - b.id) * direction
    if (sortKey.value === "max_user_id") return (a.max_user_id - b.max_user_id) * direction
    if (sortKey.value === "roles") {
      const aPriority = getRolePriority(a)
      const bPriority = getRolePriority(b)
      if (aPriority !== bPriority) return bPriority - aPriority
      const roleIdDiff = (getMinRoleId(a) - getMinRoleId(b)) * direction
      if (roleIdDiff !== 0) return roleIdDiff
      const aRoleNames = (a.roles || []).map((role) => role.name).sort((x, y) => x.localeCompare(y, "ru")).join(", ")
      const bRoleNames = (b.roles || []).map((role) => role.name).sort((x, y) => x.localeCompare(y, "ru")).join(", ")
      const roleNameDiff = aRoleNames.localeCompare(bRoleNames, "ru") * direction
      if (roleNameDiff !== 0) return roleNameDiff
      return a.full_name.localeCompare(b.full_name, "ru")
    }
    return a.full_name.localeCompare(b.full_name, "ru") * direction
  })
  return items
})

async function load(force = false, silent = false) {
  if (!silent) error.value = ""
  try {
    await store.searchEmployees(search.value)
    await Promise.all([
      store.ensureEmployeesLoaded(force, roleFilter.value),
      store.ensureRolesLoaded(force),
    ])
  } catch (e) {
    if (!silent) error.value = e instanceof Error ? e.message : "Не удалось загрузить сотрудников"
  }
}

async function save() {
  if (!form.full_name.trim() || !form.max_user_id.trim()) return
  saving.value = true
  formError.value = ""
  try {
    await store.saveEmployee(editingId.value, {
      full_name: form.full_name.trim(),
      surname: form.surname.trim(),
      first_name: form.first_name.trim(),
      patronymic: form.patronymic.trim(),
      max_user_id: Number(form.max_user_id),
      role_ids: [...form.role_ids],
    })
    closeFormModal()
  } catch (e) {
    formError.value = e instanceof Error ? e.message : "Не удалось сохранить сотрудника"
  } finally {
    saving.value = false
  }
}

async function handleDelete(id: number) {
  if (!confirm("Удалить сотрудника?")) return
  try {
    await store.removeEmployee(id)
    if (editingId.value === id) closeFormModal()
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Не удалось удалить сотрудника"
  }
}

onMounted(load)
useAutoRefresh(() => load(true, true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <section class="page-header">
      <div>
        <h1 class="page-title">Сотрудники</h1>
      </div>
      <div class="action-row">
        <button class="btn btn-primary" type="button" @click="openCreateModal">Создать сотрудника</button>
      </div>
    </section>

    <section class="toolbar">
      <label class="field" style="flex: 1; margin: 0">
        <span class="field-label">Поиск</span>
        <input class="input" v-model="search" @input="load()" placeholder="Поиск по ФИО..." />
      </label>

      <div class="inline">
        <button class="btn btn-secondary" type="button" @click="setSort('id')">
          ID {{ sortKey === "id" ? (sortDirection === "asc" ? "↑" : "↓") : "" }}
        </button>
        <button class="btn btn-secondary" type="button" @click="setSort('full_name')">
          ФИО {{ sortKey === "full_name" ? (sortDirection === "asc" ? "↑" : "↓") : "" }}
        </button>
        <button class="btn btn-secondary" type="button" @click="setSort('max_user_id')">
          MAX ID {{ sortKey === "max_user_id" ? (sortDirection === "asc" ? "↑" : "↓") : "" }}
        </button>
        <button class="btn btn-secondary" type="button" @click="setSort('roles')">
          Роли {{ sortKey === "roles" ? (sortDirection === "asc" ? "↑" : "↓") : "" }}
        </button>
      </div>
    </section>

    <section v-if="roles.length" class="chip-filter-bar">
      <span class="table-note">Фильтр по роли:</span>
      <button
        class="chip"
        :class="{ 'chip-active': roleFilter === undefined }"
        type="button"
        @click="roleFilter = undefined; load()"
      >Все</button>
      <button
        v-for="role in roles"
        :key="role.id"
        class="chip"
        :class="{ 'chip-active': roleFilter === role.id }"
        type="button"
        @click="roleFilter = roleFilter === role.id ? undefined : role.id; load()"
      >{{ role.name }}</button>
    </section>

    <LoadingSpinner v-if="loading" />
    <ErrorBanner v-else-if="error" :message="error" @retry="() => load(true)" />
    <EmptyState v-else-if="!sortedEmployees.length" message="Сотрудники не найдены" />

    <div v-else class="table-shell">
      <table class="data-table">
        <thead>
          <tr>
            <th>ID</th>
            <th>ФИО</th>
            <th>MAX ID</th>
            <th>Роли</th>
            <th>Действия</th>
          </tr>
        </thead>
        <tbody>
          <!-- data-label — подписи полей в карточке, в которую строка превращается на
               телефоне («Адаптивная таблица» в style.css). -->
          <tr v-for="employee in sortedEmployees" :key="employee.id">
            <td class="td-hidden-phone"><span class="table-note">{{ employee.id }}</span></td>
            <td class="td-primary">
              <RouterLink :to="'/directory/employees/' + employee.id" class="table-link">{{ employee.full_name }}</RouterLink>
            </td>
            <td data-label="MAX ID"><span class="table-note">{{ employee.max_user_id }}</span></td>
            <td data-label="Роли">
              <div v-if="employee.roles?.length" class="chip-list">
                <span v-for="role in employee.roles" :key="role.id" class="chip">{{ role.name }}</span>
              </div>
              <span v-else class="table-note">—</span>
            </td>
            <td class="cell-actions">
              <div class="action-row">
                <button class="btn btn-secondary" type="button" @click="openEditModal(employee)">Редактировать</button>
                <button class="btn btn-danger" type="button" @click="handleDelete(employee.id)">Удалить</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <Teleport to="body">
      <div v-if="isFormModalOpen" class="modal-overlay" @click.self="closeFormModal">
        <section class="modal-panel" role="dialog" aria-modal="true" :aria-label="formTitle">
          <div class="section-header">
            <h3 class="modal-title">{{ formTitle }}</h3>
            <button class="btn btn-ghost" type="button" @click="closeFormModal">Закрыть</button>
          </div>

          <ErrorBanner v-if="formError" :message="formError" @retry="save" />

          <div class="field-grid">
            <label class="field field-span-full">
              <span class="field-label">ФИО</span>
              <input class="input" v-model="form.full_name" placeholder="Иванов Иван Иванович" />
            </label>

            <label class="field">
              <span class="field-label">MAX ID</span>
              <input class="input" v-model="form.max_user_id" type="number" min="1" />
            </label>

            <label class="field">
              <span class="field-label">Фамилия</span>
              <input class="input" v-model="form.surname" />
            </label>

            <label class="field">
              <span class="field-label">Имя</span>
              <input class="input" v-model="form.first_name" />
            </label>

            <label class="field">
              <span class="field-label">Отчество</span>
              <input class="input" v-model="form.patronymic" />
            </label>
          </div>

          <div class="section">
            <div class="section-header">
              <h3>Роли</h3>
              <span class="table-note">Выберите одну или несколько</span>
            </div>
            <div v-if="roles.length" class="field-grid">
              <label
                v-for="role in roles"
                :key="role.id"
                class="field"
                style="grid-template-columns:auto 1fr auto;align-items:center;gap:12px"
              >
                <input
                  type="checkbox"
                  :value="role.id"
                  v-model="form.role_ids"
                  style="width:18px;height:18px;accent-color:var(--accent)"
                />
                <span>{{ role.name }}</span>
                <span class="table-note">{{ role.employee_count }} сотрудников</span>
              </label>
            </div>
            <EmptyState v-else message="Роли не найдены" />
          </div>

          <div class="action-row" style="margin-top: 18px">
            <button class="btn btn-primary" type="button" @click="save" :disabled="saving">
              {{ saving ? "Сохранение..." : formSubmitLabel }}
            </button>
            <button class="btn btn-secondary" type="button" @click="resetForm">Очистить</button>
          </div>
        </section>
      </div>
    </Teleport>
  </div>
</template>
