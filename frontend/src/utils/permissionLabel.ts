// Человекочитаемые описания прав по коду — для мест, где на экран попадает сам код
// (карточка человека, журнал действий). Словарь зеркалит каталог бэкенда
// (users-service `src/permissions/catalog.py`).
//
// Редактор роли этим словарём НЕ пользуется: он берёт описания, категории, домены и
// граф включений прямо из `GET /api/users/permissions`, чтобы добавление права не
// требовало правки фронтенда. Здесь остаётся только подстановка для одиночных кодов.

export const PERMISSION_LABELS: Record<string, string> = {
  // персональные
  'profiles.avatar.update.self': 'Редактирование своего аватара',
  'profiles.contacts.update.self': 'Редактирование своих контактов',
  'accounts.manage.self': 'Полное управление своим аккаунтом (пароль, свои сессии)',
  // пользователи: подразделение
  'profiles.view.unit': 'Просмотр пользователей своих подразделений',
  'profiles.update.unit': 'Редактирование профилей пользователей своих подразделений',
  'accounts.manage.unit': 'Полное управление аккаунтами своих подразделений',
  'profiles.memberships.manage.unit': 'Управление принадлежностью к своим подразделениям',
  'access.roles.assign.unit': 'Назначение ролей пользователям своих подразделений',
  // пользователи: глобально
  'profiles.view.global': 'Просмотр всех пользователей',
  'profiles.update.global': 'Редактирование всех профилей',
  'accounts.manage.global': 'Полное управление всеми аккаунтами',
  'profiles.memberships.manage.global': 'Управление принадлежностью к любым подразделениям',
  'access.roles.assign.global': 'Назначение ролей любому пользователю',
  // структура: подразделение
  'structure.subdivisions.view.unit': 'Просмотр своих подразделений',
  'structure.subdivisions.manage.unit': 'Изменение своих подразделений (без создания и удаления)',
  'structure.directions.view.unit': 'Просмотр направлений своих подразделений',
  'structure.directions.manage.unit': 'Управление направлениями своих подразделений',
  'structure.groups.view.unit': 'Просмотр учебных групп своих подразделений',
  'structure.groups.manage.unit': 'Управление учебными группами своих подразделений',
  // структура: глобально
  'structure.subdivisions.view.global': 'Просмотр всех подразделений',
  'structure.subdivisions.manage.global': 'Управление всеми подразделениями (включая создание и удаление)',
  'structure.directions.view.global': 'Просмотр всех направлений',
  'structure.directions.manage.global': 'Управление всеми направлениями',
  'structure.groups.view.global': 'Просмотр всех учебных групп',
  'structure.groups.manage.global': 'Управление всеми учебными группами',
  // рассылки и чаты
  'broadcasts.view.own': 'Просмотр собственных рассылок',
  'broadcasts.manage.own': 'Управление собственными рассылками',
  'broadcasts.view.unit': 'Просмотр рассылок своих подразделений',
  'broadcasts.create.curated': 'Создание рассылок по курируемым группам',
  'broadcasts.create.unit': 'Создание рассылок по своим подразделениям',
  'broadcasts.manage.unit': 'Управление рассылками своих подразделений',
  'broadcasts.view.global': 'Просмотр всех рассылок',
  'broadcasts.create.global': 'Создание рассылок по любым аудиториям',
  'broadcasts.manage.global': 'Управление всеми рассылками',
  'chats.view.unit': 'Просмотр чатов своих подразделений',
  'chats.manage.unit': 'Управление чатами своих подразделений',
  'chats.view.global': 'Просмотр всех чатов',
  'chats.manage.global': 'Управление всеми чатами',
  // приёмная кампания
  'admission.view': 'Просмотр приёмной кампании и скачивание отчётов',
  'admission.data.manage': 'Данные и запуск синхронизации приёмной кампании',
  // администрирование
  'access.roles.view.global': 'Просмотр ролей и их прав',
  'access.roles.permissions.update.global': 'Редактирование прав ролей',
  'bots.view.global': 'Просмотр раздела «Боты»',
  'bots.manage.global': 'Управление ботами и ручная отправка отчётов в MAX',
  'audit.actions.view.global': 'Просмотр журнала действий',
  'audit.bot_hooks.view.global': 'Просмотр вебхуков ботов',
  'integrations.manage.global': 'Управление интеграциями и источниками данных',
  'files.manage.global': 'Управление файловым хранилищем',
  'system.settings.manage.global': 'Управление настройками системы',
  'system.admin': 'Администратор: полный доступ ко всем правам',
}

// Вернуть описание права по коду; неизвестный код показываем как есть.
export function permissionLabel(code: string): string {
  return PERMISSION_LABELS[code] ?? code
}
