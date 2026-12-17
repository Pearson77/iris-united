import { ref } from 'vue'

// Стандартный confirm-dialog для опасных действий. Заменяет нативный
// window.confirm единым оформленным диалогом. Используется как:
//   const ok = await confirm({ title, message, danger: true })
export interface ConfirmOptions {
  title?: string
  message: string
  confirmLabel?: string
  cancelLabel?: string
  // Опасное действие (удаление) — отдельный визуальный стиль кнопки.
  danger?: boolean
}

interface ConfirmState extends ConfirmOptions {
  open: boolean
  resolve: ((ok: boolean) => void) | null
}

const state = ref<ConfirmState>({ open: false, message: '', resolve: null })

function confirm(options: ConfirmOptions): Promise<boolean> {
  return new Promise((resolve) => {
    state.value = {
      open: true,
      title: options.title ?? 'Подтвердите действие',
      message: options.message,
      confirmLabel: options.confirmLabel ?? 'Подтвердить',
      cancelLabel: options.cancelLabel ?? 'Отмена',
      danger: options.danger ?? false,
      resolve,
    }
  })
}

function settle(ok: boolean) {
  state.value.resolve?.(ok)
  state.value = { open: false, message: '', resolve: null }
}

export function useConfirm() {
  return { confirm }
}

// Внутренний API для хост-компонента.
export function useConfirmHost() {
  return {
    state,
    accept: () => settle(true),
    cancel: () => settle(false),
  }
}
