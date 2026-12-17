<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  fetchAuthRoles,
  fetchPermissionCatalog,
  createAuthRole,
  updateRolePermissions,
  type AuthRole,
  type PermissionCatalog,
  type PermissionDefinition,
} from '@/api/adminUsers'
import PageHeader from '@/components/ui/PageHeader.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import { useToast } from '@/composables/useToast'
import { useAuthStore } from '@/stores/auth'

// Встроенные роли приходят из seed'а, дополнительные можно создать здесь. После
// создания метаданные роли неизменяемы, а её назначение определяется permissions.
//
// Права показаны тремя секциями — персональные, подразделения, глобальные — и
// сгруппированы по доменам внутри каждой. Включённые права (граф `implies` каталога)
// отмечены и заблокированы: снять их, не сняв то, что их включает, нельзя.
const route = useRoute()
const router = useRouter()
const toast = useToast()
const auth = useAuthStore()

const roleId = computed(() => (route.params.id ? Number(route.params.id) : null))
const isCreating = computed(() => roleId.value === null)

const catalog = ref<PermissionCatalog | null>(null)
const editing = ref<AuthRole | null>(null)
const loading = ref(true)
const error = ref('')
const saving = ref(false)
const showDiff = ref(false)

const form = reactive({
  code: '',
  name: '',
  description: '',
  selected: new Set<string>(),
})

const canEdit = computed(() => auth.canEditRolePermissions && (isCreating.value || editing.value?.is_protected !== true))
const title = computed(() => (isCreating.value ? 'Создание роли' : `Роль: ${editing.value?.name ?? ''}`))
const description = computed(() =>
  isCreating.value
    ? 'Задайте понятное название, стабильный код и набор разрешений.'
    : 'Роль настраивается набором прав; код и название существующей роли не меняются.',
)
const codeIsValid = computed(() => /^[a-z][a-z0-9_.-]{2,63}$/.test(form.code.trim()))
const metadataIsValid = computed(() => codeIsValid.value && form.name.trim().length > 0)

const byCode = computed(() => {
  const map = new Map<string, PermissionDefinition>()
  for (const item of catalog.value?.items ?? []) map.set(item.code, item)
  return map
})

/** Транзитивное замыкание выбора — то же, что посчитает сервер. */
const effective = computed(() => {
  const resolved = new Set<string>()
  const pending = [...form.selected]
  while (pending.length) {
    const code = pending.pop() as string
    if (resolved.has(code)) continue
    resolved.add(code)
    pending.push(...(byCode.value.get(code)?.implies ?? []))
  }
  return resolved
})

/** Включённое право -> выбранные права, которые его включают (причина блокировки). */
const impliedBy = computed(() => {
  const reasons = new Map<string, string[]>()
  for (const code of form.selected) {
    const pending = [...(byCode.value.get(code)?.implies ?? [])]
    const seen = new Set<string>()
    while (pending.length) {
      const target = pending.pop() as string
      if (seen.has(target)) continue
      seen.add(target)
      reasons.set(target, [...(reasons.get(target) ?? []), code])
      pending.push(...(byCode.value.get(target)?.implies ?? []))
    }
  }
  return reasons
})

function reasonFor(code: string): string {
  const sources = impliedBy.value.get(code) ?? []
  const names = sources.map((c) => byCode.value.get(c)?.description ?? c)
  return names.length ? `Включено правом: ${names.join(', ')}` : ''
}

/** Секции редактора: категория -> домены -> права, в порядке каталога. */
const sections = computed(() => {
  const items = catalog.value?.items.filter((p) => !p.internal) ?? []
  return (catalog.value?.categories ?? []).map((category) => ({
    key: category.key,
    title: category.title,
    domains: (catalog.value?.domains ?? [])
      .map((domain) => ({
        key: domain.key,
        title: domain.title,
        permissions: items
          .filter((p) => p.category === category.key && p.domain === domain.key)
          .sort((a, b) => a.display_order - b.display_order),
      }))
      .filter((domain) => domain.permissions.length > 0),
  }))
})

/** Что изменится при сохранении — показываем до записи, а не после. */
const diff = computed(() => {
  const before = new Set(editing.value?.permissions ?? [])
  const after = form.selected
  const label = (code: string) => byCode.value.get(code)?.description ?? code
  return {
    added: [...after].filter((c) => !before.has(c)).map(label).sort(),
    removed: [...before].filter((c) => !after.has(c)).map(label).sort(),
  }
})

const hasChanges = computed(() => diff.value.added.length > 0 || diff.value.removed.length > 0)

async function load() {
  loading.value = true
  error.value = ''
  editing.value = null
  try {
    catalog.value = await fetchPermissionCatalog()
    if (roleId.value === null) {
      form.code = ''
      form.name = ''
      form.description = ''
      form.selected = new Set()
      return
    }
    // Отдельного GET одной роли нет — берём из общего списка.
    const role = (await fetchAuthRoles()).items.find((r) => r.id === roleId.value) ?? null
    if (!role) {
      error.value = 'Роль не найдена'
      return
    }
    editing.value = role
    form.code = role.code
    form.name = role.name
    form.description = role.description
    form.selected = new Set(role.permissions)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить данные роли'
  } finally {
    loading.value = false
  }
}

function toggle(code: string) {
  if (!canEdit.value) return
  // Включённое право нельзя снять, не сняв то, что его включает.
  if (impliedBy.value.has(code) && !form.selected.has(code)) return
  if (form.selected.has(code)) form.selected.delete(code)
  else form.selected.add(code)
  // Реактивность Set: пересоздаём ссылку.
  form.selected = new Set(form.selected)
}

function isChecked(code: string): boolean {
  return effective.value.has(code)
}

function isLocked(code: string): boolean {
  return !canEdit.value || (impliedBy.value.has(code) && !form.selected.has(code))
}

async function save() {
  if (!canEdit.value) return
  if (isCreating.value && !metadataIsValid.value) {
    toast.error('Укажите название и код роли латиницей')
    return
  }
  if (!isCreating.value && !editing.value) return
  saving.value = true
  try {
    if (isCreating.value) {
      const created = await createAuthRole({
        code: form.code.trim(),
        name: form.name.trim(),
        description: form.description.trim(),
        permissions: [...form.selected],
      })
      toast.success(`Роль «${created.name}» создана`)
      router.push('/management/access/roles')
      return
    }
    const updated = await updateRolePermissions(editing.value!.id, [...form.selected])
    editing.value = updated
    form.selected = new Set(updated.permissions)
    showDiff.value = false
    // Права могли измениться и у текущего пользователя — обновляем свою личность,
    // чтобы меню и кнопки пришли в соответствие без повторного входа.
    await auth.refreshPermissions()
    toast.success(`Права роли «${updated.name}» сохранены`)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось сохранить права роли')
  } finally {
    saving.value = false
  }
}

function cancel() {
  router.push('/management/access/roles')
}

watch(roleId, load)
onMounted(load)
</script>

<template>
  <div class="page stack">
    <PageHeader :title="title" :description="description" />

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <Skeleton v-if="loading" variant="table" :rows="6" />

    <template v-else-if="!error && (editing || isCreating)">
      <section v-if="editing?.is_protected" class="panel notice">
        Системная роль администратора неизменяема: она всегда даёт полный доступ.
      </section>
      <section v-else-if="!auth.canEditRolePermissions" class="panel notice">
        У вас нет права изменять состав прав ролей — страница доступна только для просмотра.
      </section>

      <section class="panel stack">
        <div class="field-grid">
          <label class="field">
            <span class="field-label">Код</span>
            <input
              class="input"
              v-model="form.code"
              :disabled="!isCreating || !canEdit"
              autocomplete="off"
              placeholder="например: content_editor"
            />
            <span v-if="isCreating" class="table-note">Латиница, цифры, точки, дефисы и подчёркивания; от 3 символов.</span>
          </label>
          <label class="field">
            <span class="field-label">Название</span>
            <input class="input" v-model="form.name" :disabled="!isCreating || !canEdit" autocomplete="off" />
          </label>
          <label class="field field-span-full">
            <span class="field-label">Описание</span>
            <input class="input" v-model="form.description" :disabled="!isCreating || !canEdit" autocomplete="off" />
          </label>
        </div>
      </section>

      <section v-for="section in sections" :key="section.key" class="panel stack">
        <div class="section-header">
          <h3>{{ section.title }}</h3>
        </div>
        <div v-for="domain in section.domains" :key="domain.key" class="perm-domain">
          <h4 class="perm-domain-title">{{ domain.title }}</h4>
          <div class="perm-column">
            <label
              v-for="perm in domain.permissions"
              :key="perm.code"
              class="perm-check"
              :class="{ 'perm-check-locked': isLocked(perm.code) }"
              :title="reasonFor(perm.code)"
            >
              <input
                type="checkbox"
                :checked="isChecked(perm.code)"
                :disabled="isLocked(perm.code)"
                @change="toggle(perm.code)"
              />
              <span class="perm-check-body">
                {{ perm.description }}
                <small v-if="reasonFor(perm.code)" class="perm-reason">{{ reasonFor(perm.code) }}</small>
              </span>
            </label>
          </div>
        </div>
      </section>

      <section v-if="showDiff && !isCreating" class="panel stack">
        <div class="section-header">
          <h3>Что изменится</h3>
        </div>
        <ul v-if="diff.added.length" class="diff-list">
          <li v-for="item in diff.added" :key="`add-${item}`" class="diff-added">+ {{ item }}</li>
        </ul>
        <ul v-if="diff.removed.length" class="diff-list">
          <li v-for="item in diff.removed" :key="`del-${item}`" class="diff-removed">− {{ item }}</li>
        </ul>
        <p v-if="!hasChanges" class="table-note">Изменений нет.</p>
      </section>

      <div class="footer">
        <button class="btn btn-secondary" type="button" @click="cancel">Отмена</button>
        <button
          v-if="isCreating"
          class="btn btn-primary"
          type="button"
          :disabled="saving || !canEdit || !metadataIsValid"
          @click="save"
        >
          {{ saving ? 'Создание…' : 'Создать роль' }}
        </button>
        <button
          v-else-if="!showDiff"
          class="btn btn-secondary"
          type="button"
          :disabled="!canEdit || !hasChanges"
          @click="showDiff = true"
        >
          Показать изменения
        </button>
        <button
          v-else
          class="btn btn-primary"
          type="button"
          :disabled="saving || !canEdit || !hasChanges"
          @click="save"
        >
          {{ saving ? 'Сохранение…' : 'Сохранить' }}
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.notice {
  color: var(--text-muted);
}
.perm-domain + .perm-domain {
  margin-top: 12px;
}
.perm-domain-title {
  margin: 0 0 4px;
  font-size: 0.85rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-muted);
}
.perm-column {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.perm-check {
  display: grid;
  grid-template-columns: auto 1fr;
  align-items: start;
  gap: 10px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  cursor: pointer;
}
.perm-check:hover {
  background: var(--accent-ghost);
}
.perm-check-locked {
  cursor: default;
  opacity: 0.75;
}
.perm-check input[type='checkbox'] {
  width: 18px;
  height: 18px;
  accent-color: var(--accent);
}
.perm-check-body {
  min-width: 0;
  color: var(--text);
  display: flex;
  flex-direction: column;
}
.perm-reason {
  color: var(--text-muted);
  font-size: 0.78rem;
}
.diff-list {
  margin: 0;
  padding-left: 18px;
}
.diff-added {
  color: var(--success);
}
.diff-removed {
  color: var(--danger);
}
</style>
