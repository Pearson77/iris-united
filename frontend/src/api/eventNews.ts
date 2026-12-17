import { getJson, postForm, postJson } from './client'

export const EVENT_UPLOAD_LIMIT = 40 * 1024 * 1024
export const NEWS_PHOTO_LIMIT = 10
export const NEWS_PHOTO_BYTES = 50 * 1024 * 1024

export interface EventNewsState {
  id?: string
  status: string
  status_label?: string
  error?: string
  title?: string
  text?: string
  corrected_title?: string
  corrected_text?: string
  changes?: string[]
  photos: Array<{ name: string; size: number }>
  published_url?: string
  photo_optimization?: string
  can_retry?: boolean
}

export function eventUploadError(files: readonly File[]): string {
  if (files.some(file => file.size > EVENT_UPLOAD_LIMIT)) return 'Размер каждого файла должен быть не более 40 МиБ.'
  return ''
}

export function newsPhotosError(files: readonly File[]): string {
  if (files.length > NEWS_PHOTO_LIMIT) return 'Можно выбрать не более 10 фотографий.'
  if (files.some(file => file.size === 0)) return 'Пустой файл фотографии нельзя отправить.'
  if (files.reduce((sum, file) => sum + file.size, 0) > NEWS_PHOTO_BYTES) return 'Общий размер фотографий должен быть не более 50 МиБ.'
  return ''
}

const path = (eventId: number) => `/api/events/events/${eventId}/news-submission`
export function getEventNews(eventId: number): Promise<EventNewsState> {
  return getJson(path(eventId), { skipServerErrorRedirect: true })
}
export function submitEventNews(eventId: number, value: { title: string; text: string; confirmed: boolean; requestId: string; photos: File[] }): Promise<EventNewsState> {
  const error = newsPhotosError(value.photos)
  if (error) return Promise.reject(new Error(error))
  const form = new FormData()
  form.append('title', value.title)
  form.append('text', value.text)
  form.append('confirmed', String(value.confirmed))
  form.append('request_id', value.requestId)
  for (const file of value.photos) form.append('photos', file)
  return postForm(path(eventId), form)
}
export function retryEventNews(eventId: number): Promise<EventNewsState> {
  return postJson(`${path(eventId)}/retry`, {})
}
