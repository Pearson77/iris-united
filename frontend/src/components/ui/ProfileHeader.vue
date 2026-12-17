<script setup lang="ts">
import { computed } from 'vue'
import { useBreadcrumbTitle } from '@/composables/useBreadcrumbTitle'
import { personInitials } from '@/utils/personName'

// Переиспользуемая шапка профиля человека: аватар/инициалы, ФИО, подзаголовки
// (должность/группа/подразделение) и слот действий. Используется профилями
// сотрудника, студента и страницей «Мой профиль».
const props = defineProps<{
  fullName: string
  subtitle?: string
  meta?: string[]
  // Ссылка на аватар (ручка users-service). Пока её нет — рисуем инициалы.
  avatarUrl?: string | null
}>()

const initials = computed(() => personInitials({ full_name: props.fullName }) || '—')

useBreadcrumbTitle(() => props.fullName)
</script>

<template>
  <header class="profile-header">
    <div class="profile-avatar" aria-hidden="true">
      <img v-if="avatarUrl" :src="avatarUrl" alt="" />
      <template v-else>{{ initials }}</template>
    </div>
    <div class="profile-head-copy">
      <h1 class="profile-name">{{ fullName }}</h1>
      <p v-if="subtitle" class="profile-subtitle">{{ subtitle }}</p>
      <div v-if="meta && meta.length" class="profile-meta">
        <span v-for="(m, i) in meta" :key="i" class="profile-meta-item">{{ m }}</span>
      </div>
    </div>
    <div v-if="$slots.actions" class="profile-actions action-row">
      <slot name="actions" />
    </div>
  </header>
  <nav v-if="$slots.tabs" class="profile-tabs" aria-label="Разделы профиля">
    <slot name="tabs" />
  </nav>
</template>
