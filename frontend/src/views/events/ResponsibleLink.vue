<script setup lang="ts">
import { computed } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { shortPersonName } from './eventFormat'

// Ответственный за мероприятие. Если в плане записан сотрудник, которого
// система нашла, имя ведёт на его профиль; иначе остаётся текстом — ссылка
// «в никуда» хуже её отсутствия.
const props = withDefaults(
  defineProps<{
    name: string
    profileId: number | null | undefined
    /** «Фамилия И.О.» — для таблиц и списков; полное ФИО — в карточке. */
    short?: boolean
  }>(),
  { short: false },
)

const auth = useAuthStore()
const label = computed(() => (props.short ? shortPersonName(props.name) : props.name.trim()))
const linked = computed(() => Boolean(props.profileId && props.name.trim() && auth.canViewEmployees))
</script>

<template>
  <RouterLink
    v-if="linked"
    class="responsible-link"
    :to="{ name: 'structure-employee-detail', params: { id: profileId! } }"
    :class="{ 'responsible-short': short }"
    :title="short ? name : undefined"
    @click.stop
  >{{ label }}</RouterLink>
  <span v-else-if="label" class="responsible-text" :title="short && label !== name ? name : undefined">{{ label }}</span>
  <span v-else class="responsible-empty">—</span>
</template>

<style scoped>
.responsible-link {
  color: var(--link-color);
  font-weight: 600;
  text-decoration: none;
}

/* «Фамилия И.О.» в таблице не рвём; полное ФИО в карточке переносится. */
.responsible-short {
  white-space: nowrap;
}

.responsible-link:hover,
.responsible-link:focus-visible {
  text-decoration: underline;
}

.responsible-text {
  color: inherit;
}

.responsible-empty {
  color: var(--muted);
}
</style>
