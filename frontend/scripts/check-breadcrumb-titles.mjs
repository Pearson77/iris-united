import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import ts from 'typescript'
import { createRenderer, h, KeepAlive, nextTick, ref } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'

const source = readFileSync(new URL('../src/composables/useBreadcrumbTitle.ts', import.meta.url), 'utf8')
let { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
})
for (const name of ['vue', 'vue-router']) outputText = outputText.replace(`from '${name}'`, `from '${import.meta.resolve(name)}'`)
const { useBreadcrumbTitle, breadcrumbTitleFor } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)

// Настоящие lifecycle-хуки Vue и RouterView/KeepAlive без браузерного DOM.
const element = () => ({ children: [], parent: null })
const renderer = createRenderer({
  createElement: element, createText: element, createComment: element,
  setText() {}, setComment() {}, setElementText() {}, patchProp() {},
  parentNode: (node) => node.parent,
  nextSibling: (node) => node.parent?.children[node.parent.children.indexOf(node) + 1] ?? null,
  insert(node, parent, anchor = null) {
    if (node.parent) node.parent.children.splice(node.parent.children.indexOf(node), 1)
    node.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    parent.children.splice(index < 0 ? parent.children.length : index, 0, node)
  },
  remove(node) {
    if (node.parent) node.parent.children.splice(node.parent.children.indexOf(node), 1)
    node.parent = null
  },
})
const title = ref('Первое мероприятие')
const loaded = ref(false)
const hiddenLoaded = ref(false)
const Header = {
  props: ['title'],
  setup(props) { useBreadcrumbTitle(() => props.title); return () => h('h1', props.title) },
}
const EventPage = { setup: () => () => h('section', [
  loaded.value ? h(Header, { title: title.value }) : null,
  hiddenLoaded.value ? h(Header, { title: 'Скрытый заголовок' }) : null,
]) }
const OtherPage = { setup: () => () => h(Header, { title: 'Другой сервис' }) }
const router = createRouter({ history: createMemoryHistory(), routes: [
  { path: '/events/:id', component: EventPage },
  { path: '/other/:id', component: OtherPage },
] })
const app = renderer.createApp({
  render: () => h(RouterView, null, { default: ({ Component }) => h(KeepAlive, null, () => Component) }),
})
app.use(router)
await router.push('/events/1')
await router.isReady()
app.mount(element())
await nextTick()
assert.equal(breadcrumbTitleFor('/events/1'), undefined)
loaded.value = true
await nextTick()
await nextTick()
assert.equal(breadcrumbTitleFor('/events/1'), 'Первое мероприятие', 'Заголовок после загрузки должен регистрироваться')
title.value = 'Переименованное мероприятие'
await nextTick()
assert.equal(breadcrumbTitleFor('/events/1'), title.value)

await router.push('/other/2')
await nextTick()
assert.equal(breadcrumbTitleFor('/events/1'), undefined)
assert.equal(breadcrumbTitleFor('/other/2'), 'Другой сервис')
hiddenLoaded.value = true
title.value = 'Изменение в скрытом дереве'
await nextTick()
await nextTick()
assert.equal(breadcrumbTitleFor('/other/2'), 'Другой сервис', 'Скрытая страница не должна подменять текущую крошку')
hiddenLoaded.value = false
await nextTick()
await router.push('/events/1')
await nextTick()
await nextTick()
assert.equal(breadcrumbTitleFor('/events/1'), title.value, 'Возврат в KeepAlive восстанавливает подпись')
assert.equal(breadcrumbTitleFor('/other/2'), undefined)
app.unmount()
assert.equal(breadcrumbTitleFor('/events/1'), undefined)
console.log('Динамические крошки: поздняя загрузка, переименование, переходы и скрытые KeepAlive-страницы проверены.')
