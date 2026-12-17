import { getCurrentInstance, onActivated, onBeforeUnmount, onDeactivated, onMounted, shallowReactive, watch } from 'vue'
import { onBeforeRouteLeave, useRoute } from 'vue-router'

interface BreadcrumbTitleRegistration {
  owner: symbol
  title: string
}

// Заголовок динамической карточки становится известен только после загрузки
// сущности. Реестр связывает его с конкретным URL, не перенося подпись между
// закешированными через KeepAlive страницами.
const registrations = shallowReactive(new Map<string, BreadcrumbTitleRegistration>())

export function breadcrumbTitleFor(fullPath: string): string | undefined {
  return registrations.get(fullPath)?.title
}

export function useBreadcrumbTitle(title: () => string): void {
  const route = useRoute()
  const instance = getCurrentInstance()
  const owner = Symbol('breadcrumb-title')
  // Заголовок может впервые появиться после загрузки данных, когда родитель
  // уже активирован. При этом onActivated у нового заголовка не вызывается.
  let active = false
  let registeredPath: string | null = null

  function unregister(): void {
    if (registeredPath && registrations.get(registeredPath)?.owner === owner) {
      registrations.delete(registeredPath)
    }
    registeredPath = null
  }

  function sync(): void {
    unregister()
    if (!active || !route.matched.some((record) => record.path.includes(':'))) return
    // Асинхронная загрузка может дорисовать заголовок и в скрытом KeepAlive-
    // дереве. Такой заголовок не должен регистрироваться под текущим URL.
    let ancestor = instance
    while (ancestor) {
      if (ancestor.isDeactivated) return
      ancestor = ancestor.parent
    }

    const value = title().trim()
    if (!value) return
    registeredPath = route.fullPath
    registrations.set(registeredPath, { owner, title: value })
  }

  watch([() => route.fullPath, title], sync, { immediate: true, flush: 'post' })
  onMounted(() => {
    active = true
    sync()
  })
  onActivated(() => {
    active = true
    sync()
  })
  onBeforeRouteLeave(() => {
    // Не даём watcher старой страницы записать её заголовок под новый URL между
    // началом навигации и деактивацией KeepAlive-компонента.
    active = false
    unregister()
  })
  onDeactivated(() => {
    active = false
    unregister()
  })
  onBeforeUnmount(unregister)
}
