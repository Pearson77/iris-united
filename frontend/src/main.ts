import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from '@/App.vue'
import router from '@/router'
import { storeResetPlugin } from '@/stores/reset'
import { getBridge, initPlatform } from '@/platform'
import '@/style.css'

// До монтирования: режим мини-приложения должен быть известен первому переходу
// роутера (какие разделы открываются) и первой отрисовке оболочки (есть ли шапка).
// SDK мессенджера догружается асинхронно и применяется, когда будет готов.
const platformReady = initPlatform()

const app = createApp(App)
const pinia = createPinia()
// Каждый стор получает `$resetState` — им очищается кэш при выходе из аккаунта.
pinia.use(storeResetPlugin)
app.use(pinia)
app.use(router)
app.mount('#app')

// Параметр MAX выбирает только экран. Авторизацию проверяет обычный роутер.
void Promise.all([platformReady, router.isReady()]).then(() => {
  const bridge = getBridge()
  if (bridge?.kind !== 'max') return
  const route = router.currentRoute.value
  if (route.name !== 'home' && route.name !== 'login') return
  const section = new URLSearchParams(bridge.initData).get('start_param')
  if (section === 'requests' || section === 'proactive') {
    void router.replace({ name: section })
  }
})
