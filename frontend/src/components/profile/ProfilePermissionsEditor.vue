<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { fetchPermissionCatalog, type PermissionCatalog } from '@/api/adminUsers'
import { fetchProfilePermissions, updateProfilePermissions, type ProfilePermissions } from '@/api/profiles'
import { useAuthStore } from '@/stores/auth'
import { useToast } from '@/composables/useToast'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import Icon from '@/components/Icon.vue'
import RowActions, { type RowAction } from '@/components/ui/RowActions.vue'

const props = defineProps<{ profileId: number }>()
const auth = useAuthStore()
const toast = useToast()
const catalog = ref<PermissionCatalog | null>(null)
const original = ref<ProfilePermissions | null>(null)
const selected = ref<string[]>([])
const denied = ref<string[]>([])
const search = ref('')
const loading = ref(true)
const saving = ref(false)
const error = ref('')
const changed = computed(() => JSON.stringify([...selected.value].sort()) !== JSON.stringify(original.value?.direct_permissions ?? [])
  || JSON.stringify([...denied.value].sort()) !== JSON.stringify(original.value?.denied_permissions ?? []))
const inherited = computed(() => new Set(original.value?.inherited_permissions ?? []))
const byCode = computed(() => new Map(catalog.value?.items.map((p) => [p.code, p]) ?? []))
function expand(codes: Iterable<string>): Set<string> {
  const result = new Set<string>()
  const pending = [...codes]
  if (pending.includes('system.admin')) return new Set(byCode.value.keys())
  while (pending.length) {
    const code = pending.pop()!
    if (result.has(code)) continue
    result.add(code)
    pending.push(...(byCode.value.get(code)?.implies ?? []))
  }
  return result
}
const effective = computed(() => {
  const resolved = expand([...inherited.value, ...selected.value])
  return new Set([...resolved].filter((code) => ![...expand([code])].some((target) => denied.value.includes(target))))
})
const sections = computed(() => {
  const q = search.value.trim().toLocaleLowerCase('ru')
  return (catalog.value?.categories ?? []).map((category) => ({
    ...category,
    groups: (catalog.value?.domains ?? []).map((domain) => ({
      ...domain,
      items: (catalog.value?.items ?? []).filter((p) => !p.internal && p.category === category.key && p.domain === domain.key
        && (!q || `${p.description} ${p.code} ${domain.title}`.toLocaleLowerCase('ru').includes(q)))
        .sort((a, b) => a.display_order - b.display_order),
    })).filter((group) => group.items.length),
  })).filter((section) => section.groups.length)
})
function setStates(codes: string[], state: 'allow' | 'inherit' | 'deny') {
  const targets = new Set(codes)
  selected.value = selected.value.filter((c) => !targets.has(c))
  denied.value = denied.value.filter((c) => !targets.has(c))
  if (state === 'allow') selected.value.push(...targets)
  if (state === 'deny') denied.value.push(...targets)
}
function setState(code: string, state: 'allow' | 'inherit' | 'deny') {
  setStates([code], state)
}
function groupActions(codes: string[]): RowAction[] {
  return [
    { label: 'Разрешить все', disabled: saving.value, onSelect: () => setStates(codes, 'allow') },
    { label: 'Все — не менять', disabled: saving.value, onSelect: () => setStates(codes, 'inherit') },
    { label: 'Запретить все', disabled: saving.value, onSelect: () => setStates(codes, 'deny') },
  ]
}
function statusFor(code: string): string {
  if (denied.value.includes(code)) return 'Запрещено напрямую'
  if (!effective.value.has(code) && (inherited.value.has(code) || selected.value.includes(code))) return 'Блокируется личным запретом'
  if (selected.value.includes(code)) return 'Разрешено напрямую'
  if (inherited.value.has(code)) return 'Разрешено ролью'
  return effective.value.has(code) ? 'Включено другим личным правом' : 'Не выдано'
}
async function load() {
  loading.value = true
  error.value = ''
  try {
    const [definitions, permissions] = await Promise.all([fetchPermissionCatalog(), fetchProfilePermissions(props.profileId)])
    catalog.value = definitions
    original.value = permissions
    selected.value = [...permissions.direct_permissions]
    denied.value = [...(permissions.denied_permissions ?? [])]
  } catch (e) { error.value = e instanceof Error ? e.message : 'Не удалось загрузить права' }
  finally { loading.value = false }
}
async function save() {
  saving.value = true
  error.value = ''
  try {
    original.value = await updateProfilePermissions(props.profileId, selected.value, denied.value)
    selected.value = [...original.value.direct_permissions]
    denied.value = [...original.value.denied_permissions]
    await auth.refreshPermissions()
    toast.success('Личные права сохранены')
  } catch (e) { error.value = e instanceof Error ? e.message : 'Не удалось сохранить права'; toast.error(error.value) }
  finally { saving.value = false }
}
watch(() => props.profileId, load, { immediate: true })
</script>

<template>
  <section class="panel stack permissions-panel">
    <div class="permissions-heading">
      <div><h3>Личные права пользователя</h3><p class="table-note">«Не менять» оставляет решение за ролями. Личный запрет имеет приоритет над разрешениями и блокирует также права, включающие запрещённое действие.</p></div>
      <span class="permission-count">Разрешено: {{ selected.length }} · Запрещено: {{ denied.length }}</span>
    </div>
    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <Skeleton v-if="loading" variant="table" :rows="6" />
    <template v-else-if="original && catalog">
      <div class="permissions-tools">
        <input v-model="search" class="input" placeholder="Найти право…" aria-label="Поиск прав" />
        <button class="btn btn-secondary btn-sm" type="button" :disabled="saving || (!selected.length && !denied.length)" @click="selected = []; denied = []">Сбросить личные назначения</button>
      </div>
      <div class="permission-sections" :aria-busy="saving">
        <section v-for="section in sections" :key="section.key" class="permission-section">
          <h4>{{ section.title }}</h4>
          <details v-for="group in section.groups" :key="group.key" open class="permission-group">
            <summary>{{ group.title }} <span class="table-note">{{ group.items.length }}</span></summary>
            <div class="permission-group-tools" role="group" :aria-label="`Быстрая установка прав: ${section.title}, ${group.title}`">
              <span class="table-note">{{ search.trim() ? 'Для найденных прав:' : 'Для всей группы:' }}</span>
              <RowActions label="Быстрая установка" :title="`Быстрая установка: ${section.title}, ${group.title}`" :disabled="saving" :actions="groupActions(group.items.map((p) => p.code))" />
            </div>
            <div v-for="permission in group.items" :key="permission.code" class="permission-row">
              <div class="permission-description">
                <span>{{ permission.description }}</span>
                <small :class="{ 'permission-enabled': effective.has(permission.code), 'permission-direct': selected.includes(permission.code) && effective.has(permission.code), 'permission-denied': denied.includes(permission.code) }">{{ statusFor(permission.code) }}</small>
              </div>
              <div class="permission-options" role="group" :aria-label="permission.description">
                <label class="permission-option-allow" :class="{ 'chosen-allow': selected.includes(permission.code) }"><input type="radio" :name="`permission-${permission.code}`" :checked="selected.includes(permission.code)" :disabled="saving" @change="setState(permission.code, 'allow')" /><Icon v-if="selected.includes(permission.code)" name="check" :size="18" />Разрешить</label>
                <label :class="{ chosen: !selected.includes(permission.code) && !denied.includes(permission.code) }"><input type="radio" :name="`permission-${permission.code}`" :checked="!selected.includes(permission.code) && !denied.includes(permission.code)" :disabled="saving" @change="setState(permission.code, 'inherit')" /><Icon v-if="!selected.includes(permission.code) && !denied.includes(permission.code)" name="check" :size="18" />Не менять</label>
                <label class="permission-option-deny" :class="{ 'chosen-deny': denied.includes(permission.code) }"><input type="radio" :name="`permission-${permission.code}`" :checked="denied.includes(permission.code)" :disabled="saving" @change="setState(permission.code, 'deny')" /><Icon v-if="denied.includes(permission.code)" name="ban" :size="18" />Запретить</label>
              </div>
            </div>
          </details>
        </section>
        <p v-if="!sections.length" class="table-note">Подходящих прав нет.</p>
      </div>
      <div class="permissions-save">
        <span class="table-note">{{ changed ? 'Есть несохранённые изменения личных прав' : 'Личные права сохранены' }}</span>
        <button class="btn btn-primary" type="button" :disabled="saving || !changed" @click="save">{{ saving ? 'Сохранение…' : 'Сохранить личные права' }}</button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.permissions-heading, .permissions-tools, .permissions-save { display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.permissions-heading h3 { margin: 0 0 8px; color: var(--heading); }
.permissions-heading > div { flex: 1 1 440px; }
.permission-count { color: var(--accent); font-size: 0.85rem; }
.permissions-tools .input { flex: 1 1 260px; max-width: 520px; }
.permission-section h4 { color: var(--heading); margin: 24px 0 12px; }
.permission-group { border: 1px solid var(--border); border-radius: var(--radius-sm); margin-bottom: 12px; overflow: hidden; }
.permission-group summary { cursor: pointer; padding: 14px 16px; background: var(--accent-ghost); color: var(--heading); font-weight: 600; }
.permission-group summary span { margin-left: 8px; }
.permission-group-tools { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 10px 16px; border-top: 1px solid var(--border); }
.permission-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 20px; padding: 12px 16px; border-top: 1px solid var(--border); }
.permission-description { display: flex; flex-direction: column; gap: 5px; }
.permission-description small { color: var(--muted); }
.permission-description .permission-enabled { color: var(--accent); }
.permission-description .permission-direct { color: var(--success); }
.permission-description .permission-denied { color: var(--danger); }
.permission-options { display: flex; gap: 4px; }
.permission-options label { position: relative; display: flex; gap: 7px; align-items: center; cursor: pointer; border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 8px 12px; font-size: 0.85rem; }
.permission-options label:has(input:focus-visible) { box-shadow: var(--focus-ring-tight); }
.permission-options label:has(input:disabled) { cursor: default; opacity: 0.6; }
.permission-options label.chosen { background: var(--accent-ghost); border-color: var(--accent); }
.permission-options label.chosen-allow { background: var(--success-soft); border-color: var(--success); }
.permission-options label.chosen-deny { background: var(--danger-soft); border-color: var(--danger); }
.permission-options input { width: 14px; height: 14px; margin: 0; accent-color: var(--accent); }
.permission-options input:checked { position: absolute; width: 1px; height: 1px; opacity: 0; }
.permission-options svg { color: var(--accent); flex-shrink: 0; }
.permission-option-allow svg { color: var(--success); flex-shrink: 0; }
.permission-option-deny svg { color: var(--danger); flex-shrink: 0; }
.permissions-save { position: sticky; bottom: var(--chrome-bottom); padding: 14px 0; background: var(--surface); border-top: 1px solid var(--border); }
@media (max-width: 980px) { .permission-row { grid-template-columns: 1fr; gap: 10px; } .permission-options label { flex: 1; } }
@media (max-width: 520px) { .permission-options { flex-direction: column; } .permission-options label { min-height: 40px; } }
</style>
