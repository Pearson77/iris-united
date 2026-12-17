<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import BrandMark from '@/components/BrandMark.vue'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const username = ref('')
const password = ref('')

async function handleLogin() {
  const ok = await auth.login({ username: username.value, password: password.value })
  if (!ok) return
  const redirect = route.query.redirect
  router.push(typeof redirect === 'string' && redirect ? redirect : '/')
}
</script>

<template>
  <div class="login-shell">
    <section class="login-panel">
      <div class="login-brand">
        <BrandMark :size="40" />
        <div class="brand-copy">
          <p class="eyebrow">ИРИС · Цифровой ассистент</p>
          <h1>Вход</h1>
        </div>
      </div>

      <p v-if="auth.error" class="form-error">{{ auth.error }}</p>

      <form class="login-form" @submit.prevent="handleLogin">
        <label class="field">
          <span class="field-label">Логин</span>
          <input class="input" v-model="username" placeholder="Введите логин" autocomplete="username" />
        </label>

        <label class="field">
          <span class="field-label">Пароль</span>
          <input
            class="input"
            v-model="password"
            type="password"
            placeholder="Введите пароль"
            autocomplete="current-password"
          />
        </label>

        <button class="btn btn-primary" type="submit" :disabled="auth.loading">
          {{ auth.loading ? 'Вход…' : 'Войти' }}
        </button>
      </form>
    </section>
  </div>
</template>
