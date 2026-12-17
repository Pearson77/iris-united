import type { BroadcastButton, BroadcastButtonKind } from "@/types"

export type EditableButton = Pick<BroadcastButton, "text" | "reply_text" | "kind" | "url">

// Кнопка без своего автоответа не остаётся молчаливой: на нажатие уходит этот текст.
// Дублирует DEFAULT_BUTTON_REPLY из sender-service (src/services/callback_handler.py) —
// здесь он нужен только чтобы честно показать это в конструкторе.
export const DEFAULT_BUTTON_REPLY = "Информация принята"

export function newButton(kind: BroadcastButtonKind = "callback"): EditableButton {
  return { text: "", reply_text: "", kind, url: "" }
}

// Адрес кнопки-ссылки. Повторяет проверку sender-service (core/utils.normalize_button_url):
// здесь — чтобы автор увидел ошибку в конструкторе, там — чтобы её нельзя было обойти.
// Адрес, начинающийся с плейсхолдера (`{chat_link}`), проверить до отправки нельзя:
// схема приедет вместе со значением получателя, и сверяет её уже сборка клавиатуры.
export function isValidButtonUrl(url: string): boolean {
  const value = url.trim()
  return /^https?:\/\/\S+$/i.test(value) || /^\{[^{}]+\}/.test(value)
}

// Что не так с кнопками — текстом для формы; пустая строка, если всё в порядке.
// Кнопку без подписи мессенджер не принимает и отвергает вместе с ней всё сообщение,
// поэтому пустой текст ловим здесь, а не узнаём о нём из упавшей рассылки.
export function buttonsError(buttons: EditableButton[]): string {
  if (buttons.some((button) => !button.text.trim())) return "У кнопки не указан текст"
  if (buttons.some((button) => button.kind === "link" && !isValidButtonUrl(button.url))) {
    return "У кнопки-ссылки не указан или неверен адрес"
  }
  return ""
}

// Опрос за баллы «Инициативного студента». Потолок повторяет sender-service и
// proactive-students (SURVEY_MAX_POINTS): там проверка обязательна, здесь — подсказка.
export const SURVEY_MAX_POINTS = 100

// Что не так с опросом за баллы; пустая строка, если всё в порядке или опрос выключен.
export function surveyPointsError(enabled: boolean, points: string, buttons: EditableButton[]): string {
  if (!enabled) return ""
  const value = Number(points)
  if (!Number.isInteger(value) || value < 1 || value > SURVEY_MAX_POINTS) {
    return `Баллы за опрос — целое число от 1 до ${SURVEY_MAX_POINTS}`
  }
  if (!buttons.some((button) => button.kind !== "link")) {
    return "Опросу за баллы нужен хотя бы один вариант ответа — кнопка «Ответ»"
  }
  return ""
}

// Значение для API: null — обычная рассылка без баллов.
export function serializeSurveyPoints(enabled: boolean, points: string): number | null {
  return enabled ? Number(points) : null
}

// Раскладка кнопок хранится плоским списком: индекс в списке задаёт строку/позицию
// исходя из «кнопок в строке». Общая сериализация для create и edit форм.
export function serializeBroadcastButtons(buttons: EditableButton[], perRow: number) {
  const per = Math.max(1, Math.floor(perRow || 1))
  return buttons.map((button, index) => ({
    text: button.text,
    kind: button.kind,
    // Поля другого типа кнопки не отправляем: сервер их всё равно обнулит, а лишнее
    // значение в теле запроса только путало бы при отладке.
    ...(button.kind === "link"
      ? { url: button.url.trim() }
      : { reply_text: button.reply_text }),
    row: Math.floor(index / per),
    position: index % per,
  }))
}

// Обратное преобразование: из сохранённых кнопок восстанавливаем порядок и
// определяем «кнопок в строке» по числу кнопок в первой строке.
export function parseBroadcastButtons(source: BroadcastButton[]): {
  buttons: EditableButton[]
  perRow: number
} {
  const ordered = [...source].sort(
    (a, b) => (a.row ?? 0) - (b.row ?? 0) || (a.position ?? 0) - (b.position ?? 0),
  )
  const firstRowCount = ordered.filter((button) => (button.row ?? 0) === 0).length
  return {
    // kind/url подставляем по умолчанию: кнопки, созданные до появления ссылок,
    // приходят без этих полей.
    buttons: ordered.map((button) => ({
      text: button.text,
      reply_text: button.reply_text ?? "",
      kind: button.kind ?? "callback",
      url: button.url ?? "",
    })),
    perRow: firstRowCount > 0 ? firstRowCount : 1,
  }
}
