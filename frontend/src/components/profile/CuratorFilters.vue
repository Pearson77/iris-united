<script setup lang="ts">
import { computed } from 'vue'
import CheckboxFilter from '@/components/ui/CheckboxFilter.vue'
import type { CuratorOptions } from '@/api/curator'
const props = defineProps<{ options: CuratorOptions; search: string; programs: number[] | null; courses: string[] | null; groups: number[] | null; searchLabel: string }>()
const emit = defineEmits<{ 'update:search': [value: string]; filter: [key: 'programs' | 'courses' | 'groups', value: (string | number)[] | null] }>()
const menus = computed(() => ({ programs: props.options.programs.map(x => ({ value: x.id, label: x.title })), courses: props.options.courses.map(x => ({ value: x.id, label: x.title })), groups: props.options.groups.map(x => ({ value: x.id, label: x.title })) }))
</script>
<template>
  <section class="panel curator-filters">
    <label class="search">{{ searchLabel }}<input :value="search" type="search" class="input" maxlength="200" :placeholder="searchLabel" @input="emit('update:search', ($event.target as HTMLInputElement).value)" /></label>
    <div class="filter"><CheckboxFilter :model-value="programs" :options="menus.programs" aria-label="Образовательные программы" all-label="Все программы" @update:model-value="emit('filter', 'programs', $event)" /></div>
    <div class="filter"><CheckboxFilter :model-value="courses" :options="menus.courses" aria-label="Курсы" all-label="Все курсы" @update:model-value="emit('filter', 'courses', $event)" /></div>
    <div class="filter"><CheckboxFilter :model-value="groups" :options="menus.groups" aria-label="Учебные группы" all-label="Все группы" @update:model-value="emit('filter', 'groups', $event)" /></div>
  </section>
</template>
<style scoped>
.curator-filters { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.curator-filters label, .filter { display: grid; gap: 6px; font-size: .875rem; }
.search { grid-column: 1 / -1; }
@media (max-width: 650px) { .curator-filters { grid-template-columns: 1fr; } }
</style>
