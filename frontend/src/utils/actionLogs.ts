export const ACTION_LABELS: Record<string, string> = {
  login: "Вход",
  login_failed: "Неудачный вход",
  logout: "Выход",
  refresh: "Обновление сессии",
  refresh_failed: "Неудачное обновление сессии",
  password_change_failed: "Неудачная смена пароля",
  create: "Создание",
  update: "Изменение",
  delete: "Удаление",
  send: "Отправка",
  click: "Нажатие кнопки",
  duplicate: "Копирование",
  test_send: "Тестовая отправка",
  recalculate_delivery_plan: "Пересчёт плана доставки",
  cancel_dispatch: "Отмена отправки",
  error: "Ошибка",
  edit_sent_message: "Редактирование отправленного сообщения",
  revoke_sent_message: "Отзыв отправленного сообщения",
  report_export: "Экспорт отчёта",
  bot_started: "Запуск бота",
  bot_added: "Бота добавили в беседу",
  bot_removed: "Бота удалили из беседы",
  command: "Команда боту",
  message: "Сообщение боту",
  bot_send: "Отправка ботом",
  login_bind: "Привязка учётной записи",
  webhook_rejected: "Отклонение вебхука",
  webhook_updated: "Изменение вебхука",
  webhook_registered: "Регистрация вебхука",
  webhook_deleted: "Удаление вебхука",
  webhook_subscription_deleted: "Удаление подписки вебхука",
  bot_profile_updated: "Изменение профиля бота",
  bot_avatar_updated: "Изменение аватара бота",
  bot_avatar_deleted: "Удаление аватара бота",
  sync_source: "Синхронизация источника",
  sync_source_failed: "Ошибка синхронизации источника",
  event: "Событие",
  event_create: "Создание мероприятия",
  event_update: "Изменение мероприятия",
  event_news_update: "Изменение новости о мероприятии",
  event_hold: "Проведение мероприятия",
  event_cancel: "Отмена мероприятия",
  event_restore: "Возврат мероприятия в работу",
  event_review: "Проверка мероприятия",
  event_delete: "Удаление мероприятия",
  event_document_upload: "Загрузка документа мероприятия",
  event_document_update: "Изменение документа мероприятия",
  event_document_delete: "Удаление документа мероприятия",
  event_participants_import: "Импорт участников мероприятия",
  event_participant_add: "Добавление участника мероприятия",
  event_participant_resolve: "Сопоставление участника мероприятия",
  event_participant_remove: "Удаление участника мероприятия",
  events_plan_import: "Импорт плана мероприятий",
  // Историческое имя действия старого sender-service.
  broadcast: "Рассылка",
}

// Краткий идентификатор сервиса, создавшего запись журнала.
// `stats` — имя, под которым priem-service писал в журнал до переименования;
// исторические записи не переписывались, поэтому подпись для него остаётся.
export const SERVICE_LABELS: Record<string, string> = {
  users: "Пользователи",
  sender: "Рассылки",
  priem: "Приёмная кампания",
  stats: "Приёмная кампания (до 2026)",
  bot: "MAX-бот",
  telegram: "Telegram-бот",
  events: "Мероприятия",
}

export const ENTITY_TYPE_LABELS: Record<string, string> = {
  account: "Учётная запись",
  profile: "Профиль",
  admin_user: "Пользователь сайта",
  employee: "Сотрудник",
  role: "Роль",
  conversation: "Чат",
  chat: "Чат мессенджера",
  broadcast: "Рассылка",
  broadcast_button: "Кнопка",
  access_session: "Сеанс",
  subdivision: "Подразделение",
  direction: "Направление подготовки",
  direction_source: "Источник данных",
  study_group: "Учебная группа",
  profile_roles: "Роли профиля",
  profile_permissions: "Личные права профиля",
  webhook: "Вебхук",
  bot_profile: "Профиль бота",
  report_export: "Экспорт отчёта",
  report_alert: "Оповещение об отчёте",
  site_update: "Обновление сайта приёмной кампании",
  event: "Мероприятие",
  plan_import: "Импорт плана мероприятий",
}

export const ACTOR_TYPE_LABELS: Record<string, string> = {
  admin: "Администратор",
  employee: "Сотрудник",
  system: "Система",
  user: "Пользователь",
}

// Продление сессии и всё, что связано с вебхуками, logs-service из журнала
// действий не отдаёт (`HIDDEN_ACTIONS`, `HIDDEN_ENTITY_TYPES`). Подписи для них
// остаются — исторические записи могут прийти из других выборок, — но в фильтрах
// им не место: выбор дал бы гарантированно пустой список.
const HIDDEN_ACTION_FILTERS = new Set(["refresh", "refresh_failed"])
const HIDDEN_ENTITY_FILTERS = new Set(["webhook"])

export const ACTION_FILTER_OPTIONS = Object.entries(ACTION_LABELS)
  .filter(([value]) => !HIDDEN_ACTION_FILTERS.has(value))
  .map(([value, label]) => ({ value, label }))
  .sort((left, right) => left.label.localeCompare(right.label, "ru"))

export const ENTITY_FILTER_OPTIONS = Object.entries(ENTITY_TYPE_LABELS)
  .filter(([value]) => !HIDDEN_ENTITY_FILTERS.has(value))
  .map(([value, label]) => ({ value, label }))
  .sort((left, right) => left.label.localeCompare(right.label, "ru"))

export function actionLabel(action: string): string {
  return ACTION_LABELS[action] || "Неизвестное действие"
}

export function entityLabel(entity: string): string {
  return ENTITY_TYPE_LABELS[entity] || entity
}

export function actorTypeLabel(actorType: string): string {
  return ACTOR_TYPE_LABELS[actorType] || actorType
}

export function serviceLabel(service: string): string {
  return SERVICE_LABELS[service] || service
}
