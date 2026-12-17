<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useQuerySync } from '@/composables/useQuerySync'
import { fetchMyProfile, type Profile } from '@/api/profiles'
import PageHeader from '@/components/ui/PageHeader.vue'
import SideTabNav from '@/components/ui/SideTabNav.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import GeneralTab from './settings/GeneralTab.vue'
import AppearanceTab from './settings/AppearanceTab.vue'
import SecurityTab from './settings/SecurityTab.vue'

// Личные настройки: сам человек, оформление интерфейса и своя учётная запись.
//
// Оболочка держит единственную загрузку профиля и раздаёт его вкладкам: все три
// смотрят на одни и те же данные, и после любой правки достаточно перечитать профиль
// один раз (`@updated`). Права каждой операции проверяет бэкенд — здесь мы лишь не
// показываем то, что он всё равно отклонит.
const auth = useAuthStore()

const tab = ref('general')
useQuerySync({ tab })

const tabs = [
  { key: 'general', label: 'Общее' },
  { key: 'appearance', label: 'Тема' },
  { key: 'security', label: 'Безопасность' },
]

const profile = ref<Profile | null>(null)
const loading = ref(true)
const error = ref('')

// Учётная запись без профиля: настраивать нечего, кроме темы.
const unlinked = computed(() => auth.profileId == null)

async function load() {
  if (unlinked.value) {
    loading.value = false
    return
  }
  loading.value = true
  error.value = ''
  try {
    profile.value = await fetchMyProfile()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить профиль'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <PageHeader title="Настройки" description="Ваш профиль, оформление интерфейса и учётная запись." />

    <div class="settings-layout">
      <SideTabNav v-model="tab" :tabs="tabs" class="settings-nav" />

      <div class="settings-content">
        <template v-if="tab === 'appearance'">
          <AppearanceTab />
        </template>

        <template v-else>
          <Skeleton v-if="loading" variant="profile" />

          <div v-else-if="unlinked" class="panel">
            <p class="table-note">
              Ваша учётная запись <strong>{{ auth.username }}</strong> ещё не связана с профилем
              человека. Обратитесь к администратору — тогда здесь появятся личные данные и настройки
              доступа.
            </p>
          </div>

          <div v-else-if="error" class="empty-state">
            <p>{{ error }}</p>
            <button class="btn btn-secondary" type="button" @click="load">Повторить</button>
          </div>

          <template v-else-if="profile">
            <GeneralTab v-if="tab === 'general'" :profile="profile" @updated="load" />
            <SecurityTab v-else-if="tab === 'security'" :profile="profile" @updated="load" />
          </template>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.settings-layout {
  display: grid;
  grid-template-columns: 190px minmax(0, 1fr);
  gap: 32px;
  align-items: start;
}
.settings-nav {
  position: sticky;
  top: calc(var(--header-h) + 20px);
  /* Отступ слева — место для акцентной полосы активной вкладки. */
  padding-left: 8px;
}
.settings-content {
  display: grid;
  gap: 16px;
  min-width: 0;
}

@media (max-width: 860px) {
  .settings-layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }
  .settings-nav {
    position: static;
    padding-left: 0;
  }
}
</style>
