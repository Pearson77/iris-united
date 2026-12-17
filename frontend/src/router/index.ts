import {
  createRouter,
  createWebHistory,
  type RouteLocationRaw,
  type RouteRecordRaw,
} from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { routeInMiniApp, routeNodes, type AccessKey } from '@/config/navigation'
import { isMiniApp } from '@/platform'

// Все страницы живут в единой оболочке AppLayout (полноширинный хедер + опц.
// сайдбар). Дети роутера собираются из конфига навигации: путь узла абсолютный,
// поэтому под родителем «/» берём его без ведущего слэша.
function childrenFor(): RouteRecordRaw[] {
  return routeNodes.map((node) => ({
    path: node.path === '/' ? '' : node.path.replace(/^\//, ''),
    name: node.name,
    component: node.component,
    meta: { access: node.access, ...(node.meta ?? {}) },
  }))
}

// Редиректы со старых URL: сохраняем query-параметры и параметры пути.
function redirectRoutes(): RouteRecordRaw[] {
  const routes: RouteRecordRaw[] = []
  for (const node of routeNodes) {
    for (const from of node.redirectFrom ?? []) {
      routes.push({
        path: from,
        redirect: (to) => ({ name: node.name, params: to.params, query: to.query }),
      })
    }
  }
  return routes
}

// Отдельные редиректы, которым нужно доложить query (вкладка/тип финансирования).
const augmentedRedirects: RouteRecordRaw[] = [
  { path: '/stats/paid', redirect: (to) => ({ name: 'admission-bachelor', query: { ...to.query, scope: 'paid' } }) },
  { path: '/stats/master/paid', redirect: (to) => ({ name: 'admission-master', query: { ...to.query, scope: 'paid' } }) },
  { path: '/stats/sources', redirect: (to) => ({ name: 'admission-data', query: { ...to.query, tab: 'sources' } }) },
  { path: '/stats/updates', redirect: (to) => ({ name: 'admission-data', query: { ...to.query, tab: 'updates' } }) },
  { path: '/admin', redirect: { name: 'management-home' } },
  { path: '/stats', redirect: { name: 'admission-overview' } },
  { path: '/sender', redirect: { name: 'broadcasts' } },
]

const routes: RouteRecordRaw[] = [
  { path: '/login', name: 'login', component: () => import('@/views/LoginView.vue'), meta: { public: true } },

  { path: '/', component: () => import('@/layouts/AppLayout.vue'), children: childrenFor() },

  ...redirectRoutes(),
  ...augmentedRedirects,

  { path: '/forbidden', name: 'forbidden', component: () => import('@/views/ForbiddenView.vue') },
  // Страница «сервер недоступен». Сюда уводят api-клиенты, получив 502/503/504 или
  // вовсе не достучавшись до гейтвея, поэтому она должна открываться и без сессии:
  // проверить её через /api/users/me как раз и не получится.
  { path: '/error/502', name: 'server-error', component: () => import('@/views/ServerErrorView.vue') },
  { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('@/views/NotFoundView.vue') },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior(to, _from, savedPosition) {
    if (savedPosition) return savedPosition
    if (to.hash) return { el: to.hash }
    return { top: 0 }
  },
})

router.beforeEach(async (to): Promise<boolean | RouteLocationRaw> => {
  const auth = useAuthStore()
  // Страница 502 не должна ничего спрашивать у сервера: её и показывают потому, что
  // сервер не отвечает, а hydrate() тогда просто уронил бы пользователя на /login.
  if (to.name === 'server-error') return true
  if (!auth.hydrated) {
    await auth.hydrate()
  }

  if (to.meta.public) {
    return auth.authenticated ? { name: 'home' } : true
  }

  // 404-страница публична для аутентифицированного пользователя.
  if (to.name === 'not-found') {
    return auth.authenticated ? true : { name: 'login', query: { redirect: to.fullPath } }
  }

  if (!auth.authenticated) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }

  // Внутри мессенджера открывается только часть разделов (navigation.ts,
  // MINI_APP_SECTIONS). Остальные — заглушка со ссылкой на полную версию: это не
  // защита, а то, что экран под мини-приложение не приспособлен.
  if (isMiniApp() && !routeInMiniApp(to.name as string | undefined)) {
    return { name: 'mini-app-unavailable', query: { from: to.fullPath } }
  }

  // Право на просмотр страницы. Недоступный маршрут ведёт на 403. Права на
  // операции внутри страницы проверяются отдельно (composables/useCan).
  const access = to.meta.access as AccessKey | undefined
  // У отчётов инициативности своя область доступа. На каноническом адресе
  // читатель без доступа к справочнику получает только прежнюю карточку баллов.
  const initiativeReport = to.name === 'structure-student-detail'
    && to.query.tab === 'initiative' && auth.canViewProactiveReports
  // Group-only readers may reach the restricted summary; users-service still
  // checks this exact group and exposes no documents or other groups' students.
  const scopedGroupEvent = to.name === 'event-detail'
    && typeof to.query.from_group === 'string' && /^[1-9]\d*$/.test(to.query.from_group)
    && Number.isSafeInteger(Number(to.query.from_group))
  if (access && !auth[access] && !initiativeReport && !scopedGroupEvent) {
    return { name: 'forbidden' }
  }

  return true
})

export default router
