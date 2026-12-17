<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { personInitials, shortName } from '@/utils/personName'

// ФИО человека ссылкой на его карточку в справочнике (сотрудника или студента).
// Без профиля или без права смотреть такие карточки остаётся текстом: ссылка на
// «Нет доступа» хуже её отсутствия.
const props = withDefaults(
  defineProps<{
    name: string | null | undefined
    profileId: number | null | undefined
    /** «Фамилия И.О.» — для таблиц; полное ФИО тогда видно в подсказке. */
    short?: boolean
    /** Чья карточка: сотрудника (по умолчанию) или студента. */
    kind?: 'employee' | 'student'
    /** Compact avatar before the name; opt-in for author columns. */
    avatar?: boolean
    /** null means the profile has no photo; undefined keeps legacy lookup. */
    avatarUrl?: string | null
  }>(),
  { short: false, kind: 'employee', avatar: false },
)

const auth = useAuthStore()
const fullName = computed(() => (props.name ?? '').trim())
const label = computed(() => (props.short ? shortName({ full_name: fullName.value }) || fullName.value : fullName.value))
const isStudent = computed(() => props.kind === 'student')
const canOpen = computed(() => (isStudent.value ? auth.canViewStudents : auth.canViewEmployees))
const linked = computed(() => Boolean(props.profileId && fullName.value && canOpen.value))
const routeName = computed(() => (isStudent.value ? 'structure-student-detail' : 'structure-employee-detail'))
const hint = computed(() => (props.short && label.value !== fullName.value ? fullName.value : undefined))
const avatarFailed = ref(false)
const avatarSrc = computed(() => {
  if (!props.profileId || !canOpen.value) return ''
  if (props.avatarUrl !== undefined) return props.avatarUrl || ''
  return `/api/users/profiles/${props.profileId}/avatar`
})
const initials = computed(() => personInitials({ full_name: fullName.value }))
watch(avatarSrc, () => { avatarFailed.value = false })
</script>

<template>
  <RouterLink
    v-if="linked"
    class="person-link"
    :class="{ 'person-short': short, 'person-with-avatar': avatar }"
    :to="{ name: routeName, params: { id: profileId! } }"
    :title="hint"
    @click.stop
  >
    <span v-if="avatar" class="person-avatar" aria-hidden="true">
      <img v-if="avatarSrc && !avatarFailed" :src="avatarSrc" alt="" loading="lazy" @error="avatarFailed = true" />
      <span v-else>{{ initials }}</span>
    </span>
    <span>{{ label }}</span>
  </RouterLink>
  <span v-else-if="label" class="person-text" :class="{ 'person-short': short, 'person-with-avatar': avatar }" :title="hint">
    <span v-if="avatar" class="person-avatar" aria-hidden="true">
      <img v-if="avatarSrc && !avatarFailed" :src="avatarSrc" alt="" loading="lazy" @error="avatarFailed = true" />
      <span v-else>{{ initials }}</span>
    </span>
    <span>{{ label }}</span>
  </span>
  <span v-else class="person-empty">—</span>
</template>

<style scoped>
.person-link {
  color: var(--link-color);
  font-weight: 600;
  text-decoration: none;
}

.person-link:hover,
.person-link:focus-visible {
  text-decoration: underline;
}

/* «Фамилия И.О.» в таблице не рвём; полное ФИО в карточке переносится. */
.person-short {
  white-space: nowrap;
}

.person-with-avatar {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  vertical-align: middle;
  max-width: 100%;
}

.person-with-avatar > span:last-child {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}

.person-avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 28px;
  width: 28px;
  height: 28px;
  overflow: hidden;
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent-text);
  font-size: 11px;
  font-weight: 600;
}

.person-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.person-empty {
  color: var(--muted);
}
</style>
