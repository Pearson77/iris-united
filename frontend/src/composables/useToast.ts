import { ref } from 'vue'

// Глобальные toast-уведомления об успешных и ошибочных операциях. Синглтон на
// уровне модуля — один список на всё приложение, отрисовывается <ToastHost/>.
export type ToastKind = 'success' | 'error' | 'info'

export interface Toast {
  id: number
  kind: ToastKind
  message: string
}

const toasts = ref<Toast[]>([])
let seq = 0

function push(kind: ToastKind, message: string, timeout = 4000) {
  const id = ++seq
  toasts.value.push({ id, kind, message })
  if (timeout > 0) {
    window.setTimeout(() => dismiss(id), timeout)
  }
}

function dismiss(id: number) {
  toasts.value = toasts.value.filter((t) => t.id !== id)
}

export function useToast() {
  return {
    toasts,
    dismiss,
    success: (message: string) => push('success', message),
    error: (message: string) => push('error', message, 6000),
    info: (message: string) => push('info', message),
  }
}
