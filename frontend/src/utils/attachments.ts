import type { Broadcast, BroadcastAttachmentKind } from "@/types"

// --- Разрешённые форматы по категориям вложений ---
// Изображения: JPG, JPEG, PNG, GIF, TIFF, BMP, HEIC.
const IMAGE_EXTENSIONS = new Set(["jpg", "jpeg", "png", "gif", "tif", "tiff", "bmp", "heic", "heif"])
// Видео: MP4, MOV, MKV, WEBM.
const VIDEO_EXTENSIONS = new Set(["mp4", "mov", "mkv", "webm"])

// --- Ограничения размера/разрешения (правила из ТЗ) ---
export const IMAGE_MAX_BYTES = 50 * 1024 * 1024 // 50 МБ
export const IMAGE_MAX_DIMENSION = 7680 // px, и по ширине, и по высоте
export const VIDEO_MAX_BYTES = 250 * 1024 * 1024 // 250 МБ
export const FILE_MAX_BYTES = 1024 * 1024 * 1024 // 1 ГБ

// Один широкий accept: пользователь выбирает любой поддерживаемый файл, тип
// определяется автоматически, а лимиты/форматы проверяет validateBroadcastAttachment.
export const BROADCAST_ATTACHMENT_ACCEPT =
  "image/*,video/*," +
  ".jpg,.jpeg,.png,.gif,.tif,.tiff,.bmp,.heic,.heif," +
  ".mp4,.mov,.mkv,.webm," +
  ".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.rtf,.csv,.zip,.rar,.7z"

function extensionOf(file: File): string {
  return file.name.split(".").pop()?.toLowerCase() || ""
}

export function inferBroadcastAttachmentKind(file: File): BroadcastAttachmentKind {
  const extension = extensionOf(file)
  if (file.type.startsWith("image/") || IMAGE_EXTENSIONS.has(extension)) {
    return "image"
  }
  if (file.type.startsWith("video/") || VIDEO_EXTENSIONS.has(extension)) {
    return "video"
  }
  return "document"
}

export function normalizeAttachmentType(type: string | null | undefined): BroadcastAttachmentKind | null {
  if (type === "image") return "image"
  if (type === "video") return "video"
  if (type === "document" || type === "file") return "document"
  return null
}

// Уже сохранённое вложение рассылки/диалога в виде, который понимают
// BroadcastAttachmentField (проп `existing`) и просмотр отправленного сообщения.
// Поля дублируются в двух местах ответа (плоские `attachment_*` и вложенный
// `attachment`), поэтому разбор один на всех, чтобы карточки не расходились.
export function resolveAttachmentInfo(item: Broadcast | null) {
  if (!item) return null
  const type = normalizeAttachmentType(item.attachment_type || null)
  const attachment = item.attachment || null
  const name = attachment?.original_filename || attachment?.filename || item.attachment_filename || null
  const url = attachment?.url || null
  const mimeType = attachment?.mime_type || item.attachment_content_type || null
  const size = attachment?.size || item.attachment_size || null
  if (!type && !name) return null
  return { type, name, url, mimeType, size }
}

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} ГБ`
  return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`
}

// Размер вложения в ленте переписки. В отличие от formatSize единица подбирается
// по величине: сообщения чаще всего короткие, и «0.0 МБ» вместо «14 КБ» выглядит
// как ошибка.
export function formatFileSize(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return ""
  const units = ["Б", "КБ", "МБ", "ГБ"]
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(unit === 0 || value >= 100 ? 0 : 1)} ${units[unit]}`
}

// Мессенджеры называют типы вложений по-своему и имя файла присылают не всегда.
// Подпись по типу — то, чем в этом случае заменяется имя, поэтому список ведём
// по всем типам, которые реально приходят из MAX и Telegram.
const ATTACHMENT_TYPE_LABELS: Record<string, string> = {
  image: "Изображение",
  photo: "Изображение",
  video: "Видео",
  audio: "Аудио",
  voice: "Голосовое сообщение",
  sticker: "Стикер",
  document: "Документ",
  file: "Файл",
  share: "Ссылка",
  location: "Геопозиция",
  contact: "Контакт",
}

export function attachmentTypeLabel(type: string | null | undefined): string {
  return ATTACHMENT_TYPE_LABELS[(type || "").toLowerCase()] || "Файл"
}

export function attachmentIsImage(type: string | null | undefined): boolean {
  const kind = (type || "").toLowerCase()
  return kind === "image" || kind === "photo"
}

/** Имя иконки из `Icon.vue` под тип вложения. */
export function attachmentIconName(type: string | null | undefined): string {
  const kind = (type || "").toLowerCase()
  if (attachmentIsImage(kind)) return "image"
  if (kind === "video") return "video"
  return "file"
}

// Читаем размеры изображения через объектный URL. HEIC/HEIF браузер обычно не
// декодирует — тогда resolve(null), и проверку разрешения пропускаем (остаётся лимит по размеру).
function readImageDimensions(file: File): Promise<{ width: number; height: number } | null> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => {
      const dims = { width: img.naturalWidth, height: img.naturalHeight }
      URL.revokeObjectURL(url)
      resolve(dims.width && dims.height ? dims : null)
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      resolve(null)
    }
    img.src = url
  })
}

// Проверяет файл против правил выбранной категории.
// Возвращает текст ошибки для показа пользователю либо null, если всё в порядке.
export async function validateBroadcastAttachment(
  file: File,
  kind: BroadcastAttachmentKind,
): Promise<string | null> {
  const extension = extensionOf(file)

  if (kind === "image") {
    const looksImage = file.type.startsWith("image/") || IMAGE_EXTENSIONS.has(extension)
    if (!looksImage) {
      return "Неподдерживаемый формат изображения. Разрешены: JPG, JPEG, PNG, GIF, TIFF, BMP, HEIC."
    }
    if (file.size > IMAGE_MAX_BYTES) {
      return `Изображение больше 50 МБ (${formatSize(file.size)}).`
    }
    const dims = await readImageDimensions(file)
    if (dims && (dims.width > IMAGE_MAX_DIMENSION || dims.height > IMAGE_MAX_DIMENSION)) {
      return `Разрешение больше 7680 × 7680 px (${dims.width} × ${dims.height}).`
    }
    return null
  }

  if (kind === "video") {
    const looksVideo = file.type.startsWith("video/") || VIDEO_EXTENSIONS.has(extension)
    if (!looksVideo) {
      return "Неподдерживаемый формат видео. Разрешены: MP4, MOV, MKV, WEBM."
    }
    if (file.size > VIDEO_MAX_BYTES) {
      return `Видео больше 250 МБ (${formatSize(file.size)}).`
    }
    return null
  }

  // document / прочие файлы — без ограничения по формату, только размер.
  if (file.size > FILE_MAX_BYTES) {
    return `Файл больше 1 ГБ (${formatSize(file.size)}).`
  }
  return null
}
