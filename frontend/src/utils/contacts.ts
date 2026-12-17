// Утилиты для отображения и группировки контактных данных профиля
// (почты и телефоны). Тип контакта — 'email' | 'phone'.
import type { ContactType, ProfileContact } from '@/api/profiles'

export const CONTACT_TYPE_LABELS: Record<ContactType, string> = {
  email: 'Почта',
  phone: 'Телефон',
  telegram: 'Telegram',
  vk: 'ВКонтакте',
}

// Множественная подпись для группы контактов одного типа.
export const CONTACT_GROUP_LABELS: Record<ContactType, string> = {
  email: 'Электронная почта',
  phone: 'Телефоны',
  telegram: 'Telegram',
  vk: 'ВКонтакте',
}

export const CONTACT_TYPE_ICONS: Record<ContactType, string> = {
  email: 'mail',
  phone: 'phone',
  telegram: 'link',
  vk: 'link',
}

export function contactTypeLabel(type: ContactType): string {
  return CONTACT_TYPE_LABELS[type] ?? type
}

// Ссылка mailto:/tel: для кликабельного контакта (телефон очищается от разделителей).
export function contactHref(contact: ProfileContact): string {
  if (contact.type === 'email') return `mailto:${contact.value}`
  if (contact.type === 'phone') return `tel:${contact.value.replace(/[^\d+]/g, '')}`
  try {
    const parsed = new URL(contact.value)
    const allowed = contact.type === 'telegram'
      ? ['t.me', 'telegram.me']
      : ['vk.com', 'www.vk.com', 'm.vk.com']
    return parsed.protocol === 'https:'
      && allowed.includes(parsed.hostname.toLowerCase())
      && !parsed.username
      && !parsed.password
      && (!parsed.port || parsed.port === '443')
      && parsed.pathname !== '/'
      ? parsed.toString()
      : '#'
  } catch {
    return '#'
  }
}

export function emailContacts(contacts: ProfileContact[]): ProfileContact[] {
  return contacts.filter((c) => c.type === 'email')
}

export function isWorkEmail(contact: Pick<ProfileContact, 'value' | 'email_kind'>): boolean {
  if (contact.email_kind) return contact.email_kind === 'work'
  const domain = contact.value.trim().toLowerCase().split('@').pop()
  return domain === 'mirea.ru' || domain === 'edu.mirea.ru'
}

export function phoneContacts(contacts: ProfileContact[]): ProfileContact[] {
  return contacts.filter((c) => c.type === 'phone')
}

export function contactsByType(contacts: ProfileContact[], type: ContactType): ProfileContact[] {
  return contacts.filter((contact) => contact.type === type)
}
