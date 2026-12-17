import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import ts from 'typescript'
import { createMemoryHistory, createRouter } from 'vue-router'

// Импорты экранов ленивые: проверяем реальный конфиг без запуска Vue и API.
const source = readFileSync(new URL('../src/config/navigation.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
})
const nav = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
const nodes = new Map(nav.routeNodes.map((node) => [node.name, node]))
assert.equal(nodes.size, nav.routeNodes.length, 'Имена маршрутов должны быть уникальными')

const router = createRouter({
  history: createMemoryHistory(),
  routes: nav.routeNodes.map((node) => ({ path: node.path, name: node.name, component: {} })),
})
const menu = (can) => nav.serviceMenuFor(nav.visibleHeaderTabs(can), can)
const fullMenu = menu(() => true)
// Структура живёт в меню сервисов, но крошка «Сервисы» у неё не появляется: это
// отдельная вкладка хедера.
const services = fullMenu.flat().filter((group) => nav.isServiceSection(group.key))
const params = { id: '42 / тест' }
const labels = (name, title) => nav.breadcrumbsFor(name, params, title).map((crumb) => crumb.label)

assert.deepEqual(labels('admission-overview'), ['Главная', 'Сервисы', 'Приёмная кампания', 'Обзор'])
assert.deepEqual(labels('broadcast-detail', 'Важная рассылка'), [
  'Главная', 'Сервисы', 'Отправка рассылок', 'Рассылки', 'Важная рассылка',
])
assert.deepEqual(labels('event-detail', 'День института'), [
  'Главная', 'Сервисы', 'Мероприятия института', 'Мероприятия', 'День института',
])
assert.deepEqual(labels('structure-student-edit'), [
  'Главная', 'Структура института', 'Студенты', 'Профиль студента', 'Редактирование студента',
])
assert.deepEqual(labels('request-detail'), ['Главная', 'Заявки и обращения', 'Мои заявки', 'Заявка'])
// «Научные публикации» открываются напрямую из выпадающего меню «Сервисы».
assert.deepEqual(labels('science-add'), ['Главная', 'Сервисы', 'Научные публикации', 'Мои статьи', 'Добавить статью'])
assert.deepEqual(labels('science-publication', 'Статья о графах'), ['Главная', 'Сервисы', 'Научные публикации', 'Мои статьи', 'Статья о графах'])
assert.deepEqual(labels('science-all-publication', 'Статья о графах'), ['Главная', 'Сервисы', 'Научные публикации', 'Все статьи', 'Статья о графах'])
assert.equal(nav.isServiceSection('science'), true)
// «Все статьи» — только тем, кому открыт общий перечень.
assert.deepEqual(
  menu(key => key === 'canAccessScience').flat().map(group => [group.key, group.to, group.links.map(link => link.name)]),
  [['science', '/science', ['science-found']]],
)
assert.deepEqual(
  menu(key => key === 'canAccessScience' || key === 'canViewAllPublications').flat().map(group => group.links.map(link => link.label)),
  [['Найденные статьи', 'Все статьи']],
)
assert.deepEqual(
  nav.visibleHeaderTabs((key) => key === 'canAccessScience').map((tab) => tab.key),
  ['science'],
)
assert.deepEqual(labels('management-home'), ['Главная', 'Админ-панель', 'Обзор'])
assert.deepEqual(labels('mgmt-role-edit'), ['Главная', 'Админ-панель', 'Роли и разрешения', 'Редактирование роли'])
assert.deepEqual(labels('me-groups'), ['Главная', 'Сервисы', 'Куратору', 'Мои группы'])
assert.deepEqual(labels('me'), ['Главная', 'Мой профиль'])
assert.deepEqual(labels('home'), ['Главная'])
assert.deepEqual(labels('dialog-detail', 'Имя собеседника'), labels('dialogs'))
assert.deepEqual(labels('event-detail', '  '), labels('event-detail'))
assert.deepEqual(nav.breadcrumbsFor(undefined), [{ label: 'Главная', to: '/' }])
assert.deepEqual(nav.breadcrumbsFor('unknown'), [{ label: 'Главная', to: '/' }])
assert.equal(menu(() => false).length, 0)
assert.deepEqual(menu((key) => key === 'canViewDialogs').flat().map((group) => group.key), ['dialogs'])
assert.deepEqual(menu((key) => key === 'canAccessCurator').flat().map((group) => group.key), ['curator'])
assert.deepEqual(
  menu((key) => key === 'canAccessProactive').flat().map((group) => [group.key, group.links.map((link) => link.name)]),
  [['proactive', ['proactive-rating']]],
)
for (const group of fullMenu.flat()) {
  for (const link of group.links) {
    assert.equal(nodes.get(link.name)?.section, group.key, `Подраздел не из своего раздела: ${link.name}`)
  }
}

for (const node of nav.routeNodes) {
  const ancestors = new Set()
  let current = node
  while (current) {
    assert(!ancestors.has(current.name), `Цикл родителей: ${node.name}`)
    ancestors.add(current.name)
    if (!current.parent) break
    assert(nodes.has(current.parent), `Отсутствует родитель: ${current.name}`)
    current = nodes.get(current.parent)
  }

  const crumbs = nav.breadcrumbsFor(node.name, params)
  assert.equal(crumbs[0].label, 'Главная', node.name)
  const last = crumbs.at(-1)
  assert.equal(last.to, undefined, `Текущая страница не должна быть ссылкой: ${node.name}`)
  assert.equal(last.action, undefined, node.name)
  assert.equal(last.label, node.breadcrumb === false ? nodes.get(node.parent).title : node.title, node.name)

  const service = services.find((tab) => tab.key === node.section)
  if (service) {
    assert.deepEqual(crumbs.slice(1, 3), [
      { label: 'Сервисы', action: 'services' },
      { label: service.label, to: service.to },
    ], node.name)
  } else {
    assert(!crumbs.some((crumb) => crumb.action === 'services'), node.name)
  }

  for (const crumb of crumbs.slice(0, -1)) {
    assert(crumb.to || crumb.action, `Неактивный предок: ${node.name} / ${crumb.label}`)
    if (!crumb.to) continue
    assert(!crumb.to.includes(':id'), `Параметр не подставлен: ${node.name}`)
    assert(router.resolve(crumb.to).matched.length, `Несуществующая ссылка: ${crumb.to}`)
  }

  if (node.breadcrumb !== false && node.name !== 'home') {
    assert.equal(labels(node.name, 'Название карточки').at(-1), 'Название карточки', node.name)
  }
}

const employeeParent = nav.breadcrumbsFor('structure-employee-edit', params).at(-2)
assert.equal(employeeParent.to, `/structure/employees/${encodeURIComponent(params.id)}`)
assert.equal(nav.breadcrumbsFor('structure-employee-edit', { id: ['7'] }).at(-2).to, '/structure/employees/7')
console.log(`Навигация: проверены все ${nodes.size} маршрутов, цепочки родителей, ссылки, права сервисов и динамические подписи.`)
