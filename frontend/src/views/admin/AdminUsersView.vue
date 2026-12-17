<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRouter } from "vue-router"
import type { AdminUser } from "@/api/adminUsers"
import { lastLoginLabel } from "@/utils/accountActivity"
import { useDirectoryStore } from "@/stores/directory"
import { useAutoRefresh } from "@/composables/useAutoRefresh"
import LoadingSpinner from "@/components/LoadingSpinner.vue"
import EmptyState from "@/components/EmptyState.vue"
import ErrorBanner from "@/components/ErrorBanner.vue"

// Обзор «кто вообще может войти на сайт» — только чтение.
//
// Создание, изменение и отзыв логина живут на карточке человека
// (`/structure/employees/{id}`), где аккаунт — одна из чётко разделённых вкладок рядом
// с профилем, подразделениями и ролями. Прежняя форма на этой странице делала всё
// сразу и по своим правилам,
// поэтому убрана целиком, а не спрятана.
const store = useDirectoryStore()
const router = useRouter()

const users = computed<AdminUser[]>(() => store.adminUsers)
const loading = computed(() => store.adminUsersLoading && !store.hasLoadedAdminUsers)
const error = ref("")

function roleLabel(user: AdminUser): string {
  if (!user.roles.length) return "Без ролей"
  return user.roles.map((role) => role.name || role.code).join(", ")
}

function messengerLabel(user: AdminUser): string {
  // Наличие привязки, но не сам идентификатор: MAX/Telegram ID — технические поля,
  // видимые только администратору.
  const bound = [user.has_max_binding ? "MAX" : null, user.has_telegram_binding ? "Telegram" : null]
  return bound.filter(Boolean).join(", ") || "—"
}

function openProfile(user: AdminUser) {
  router.push(`/structure/employees/${user.profile_id}`)
}

async function load(force = false, silent = false) {
  if (silent && store.adminUsersLoading) return
  if (!silent) error.value = ""
  try {
    await store.ensureAdminUsersLoaded(force)
    error.value = ""
  } catch (e) {
    if (!silent) error.value = e instanceof Error ? e.message : "Не удалось загрузить список учётных записей"
  }
}

onMounted(() => load())
useAutoRefresh(() => load(true, true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page stack">
    <section class="panel stack">
      <div class="section-header">
        <div>
          <h1 class="section-title">Учётные записи</h1>
          <p class="table-note">
            Кто может войти на сайт. Выдать, изменить или отозвать доступ — на карточке человека.
          </p>
        </div>
      </div>
    </section>

    <LoadingSpinner v-if="loading" />
    <ErrorBanner v-else-if="error" :message="error" @retry="() => load(true)" />
    <EmptyState v-else-if="!users.length" message="Учётные записи не найдены" />

    <div v-else class="table-shell">
      <table class="data-table">
        <thead>
          <tr>
            <th>ID</th>
            <th>Логин</th>
            <th>ФИО</th>
            <th>Последний вход</th>
            <th>Мессенджеры</th>
            <th>Роли</th>
            <th>Статус</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <!-- data-label — подписи полей в карточке, в которую строка превращается на
               телефоне («Адаптивная таблица» в style.css). -->
          <tr v-for="user in users" :key="user.id">
            <td class="td-hidden-phone"><span class="table-note">{{ user.id }}</span></td>
            <td class="td-primary"><strong>{{ user.username }}</strong></td>
            <td data-label="ФИО">{{ user.full_name }}</td>
            <td data-label="Последний вход">
              <span class="table-note nowrap">{{ lastLoginLabel(user.last_login_at) }}</span>
            </td>
            <td data-label="Мессенджеры"><span class="table-note">{{ messengerLabel(user) }}</span></td>
            <td data-label="Роли">
              <span class="badge-pass">{{ roleLabel(user) }}</span>
            </td>
            <td data-label="Статус">
              <span :class="user.is_active ? 'badge-pass' : 'badge-inactive'">
                {{ user.is_active ? "Активен" : "Отключён" }}
              </span>
            </td>
            <td class="cell-actions">
              <div class="action-row">
                <button class="btn btn-secondary" type="button" @click="openProfile(user)">Карточка</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
