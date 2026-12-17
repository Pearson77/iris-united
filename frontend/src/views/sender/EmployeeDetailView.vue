<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue"
import { useRoute, useRouter } from "vue-router"
import { useDirectoryStore } from "@/stores/directory"
import LoadingSpinner from "@/components/LoadingSpinner.vue"
import ErrorBanner from "@/components/ErrorBanner.vue"

const route = useRoute()
const router = useRouter()
const store = useDirectoryStore()
const selectedRoleIds = ref<number[]>([])
const loading = ref(true)
const error = ref("")
const employeeId = computed(() => Number(route.params.id))
const isEmployeeRoute = computed(() => route.name === "employee-detail")
const hasValidEmployeeId = computed(() => Number.isInteger(employeeId.value) && employeeId.value > 0)
const employee = computed(() => store.employeeDetails[employeeId.value] || {})
const roles = computed(() => store.roles)

async function load(force = false) {
  if (!isEmployeeRoute.value || !hasValidEmployeeId.value) {
    loading.value = false
    return
  }
  loading.value = true
  error.value = ""
  try {
    const [employeeData] = await Promise.all([
      store.ensureEmployeeLoaded(employeeId.value, force),
      store.ensureRolesLoaded(force),
    ])
    selectedRoleIds.value = employeeData.roles.map((r) => r.id)
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Не удалось загрузить сотрудника"
  } finally {
    loading.value = false
  }
}

async function save() {
  await store.saveEmployeeRoles(employeeId.value, selectedRoleIds.value)
  router.push("/sender/employees")
}

onMounted(() => {
  void load()
})

watch(
  () => [route.name, route.params.id],
  () => {
    void load(true)
  },
)
</script>

<template>
  <div class="page">
    <section class="page-header">
      <div>
        <h1 class="page-title">{{ employee.full_name || "Сотрудник" }}</h1>
      </div>
      <div class="action-row">
        <button class="btn btn-ghost" type="button" @click="router.push('/sender/employees')">К списку</button>
      </div>
    </section>

    <LoadingSpinner v-if="loading" />
    <ErrorBanner v-else-if="error" :message="error" @retry="() => load(true)" />

    <section v-else class="stat-grid">
      <article class="stat-card">
        <h3 class="stat-label">ID</h3>
        <p class="stat-value">{{ employee.id || "—" }}</p>
      </article>
      <article class="stat-card">
        <h3 class="stat-label">MAX ID</h3>
        <p class="stat-value">{{ employee.max_user_id || "—" }}</p>
      </article>
    </section>

    <section class="panel">
      <div class="page-header">
        <div>
          <h2 class="page-title">Роли</h2>
        </div>
      </div>

      <div class="field-grid">
        <label
          v-for="r in roles"
          :key="r.id"
          class="field"
          style="grid-template-columns:auto 1fr auto;align-items:center;gap:12px"
        >
          <input
            type="checkbox"
            :value="r.id"
            v-model="selectedRoleIds"
            style="width:18px;height:18px;accent-color:var(--accent)"
          />
          <span>{{ r.name }}</span>
          <span class="table-note">{{ r.employee_count }} сотрудников</span>
        </label>
      </div>
    </section>

    <div class="action-row">
      <button class="btn btn-primary" type="button" @click="save">Сохранить</button>
      <button class="btn btn-ghost" type="button" @click="router.push('/sender/employees')">Отмена</button>
    </div>
  </div>
</template>
