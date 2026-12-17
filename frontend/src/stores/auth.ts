import { defineStore } from 'pinia'
import { login as apiLogin, logout as apiLogout, me as apiMe, type LoginPayload } from '../api/auth'
import { getJson } from '@/api/client'
import { useScheme } from '../composables/useScheme'
import { resetAllStores } from './reset'
import { firstAndPatronymic, personInitials, shortName } from '../utils/personName'

// Каждый геттер ниже соответствует ровно одному backend-guard'у: интерфейс не решает,
// кому что можно, он лишь не показывает то, что бэкенд всё равно отклонит. Никаких
// выводов по коду роли, `highestRole` или уровню — только permissions из каталога
// (см. users-service, src/permissions/catalog.py).
//
// Права приходят уже раскрытыми: users-service возвращает транзитивное замыкание графа
// `implies` с развёрнутым `system.admin`, поэтому здесь достаточно проверки вхождения.

const WILDCARD = 'system.admin'

// --- пользователи и профили ---
const PROFILE_VIEW = ['profiles.view.unit', 'profiles.view.global']
const PROFILE_UPDATE = ['profiles.update.unit', 'profiles.update.global']
const ACCOUNT_MANAGE = ['accounts.manage.unit', 'accounts.manage.global']
const MEMBERSHIP_MANAGE = ['profiles.memberships.manage.unit', 'profiles.memberships.manage.global']
const ROLE_ASSIGN = ['access.roles.assign.unit', 'access.roles.assign.global']

// --- структура ---
const SUBDIVISION_VIEW = ['structure.subdivisions.view.unit', 'structure.subdivisions.view.global']
const SUBDIVISION_MANAGE = ['structure.subdivisions.manage.unit', 'structure.subdivisions.manage.global']
const DIRECTION_VIEW = ['structure.directions.view.unit', 'structure.directions.view.global']
const DIRECTION_MANAGE = ['structure.directions.manage.unit', 'structure.directions.manage.global']
const GROUP_VIEW = ['structure.groups.view.unit', 'structure.groups.view.global']
// Куратор-студент видит только свои группы — область `curated`, а не подразделение.
const GROUP_VIEW_CURATED = 'structure.groups.view.curated'
const GROUP_MANAGE = ['structure.groups.manage.unit', 'structure.groups.manage.global']

// --- рассылки и чаты ---
const BROADCAST_VIEW = ['broadcasts.view.own', 'broadcasts.view.unit', 'broadcasts.view.global']
const BROADCAST_CREATE = [
  'broadcasts.create.curated',
  'broadcasts.create.unit',
  'broadcasts.create.global',
]
const BROADCAST_VIEW_BEYOND_OWN = ['broadcasts.view.unit', 'broadcasts.view.global']
// Создание рассылок шире курируемых групп. Отделяет куратора (у него только
// `create.curated`) от зам. заведующего и выше — по этой границе проходит и
// набор доступных плейсхолдеров, и часть типов аудитории.
const BROADCAST_CREATE_BEYOND_CURATED = ['broadcasts.create.unit', 'broadcasts.create.global']
const CHAT_VIEW = [
  'chats.view.curated',
  'chats.view.unit',
  'chats.view.global',
  'chats.manage.unit',
  'chats.manage.global',
]
const CHAT_MANAGE = ['chats.manage.unit', 'chats.manage.global']
// Выгрузка списка чатов — от руководства кафедры и выше: куратор видит свои
// несколько бесед на экране, а кафедру целиком выгружают её руководители.
const CHAT_EXPORT = ['chats.view.unit', 'chats.view.global', ...CHAT_MANAGE]
// Переписка с ботом видна по собеседнику, а не по автору сообщения, поэтому у неё
// свои коды: право на рассылки её не открывает.
const DIALOG_VIEW = [
  'dialogs.view.curated',
  'dialogs.view.unit',
  'dialogs.view.global',
  'dialogs.write.curated',
  'dialogs.write.unit',
  'dialogs.write.global',
]
const DIALOG_WRITE = ['dialogs.write.curated', 'dialogs.write.unit', 'dialogs.write.global']

// --- мероприятия ---
// Раздел открывает любое из прав домена: заведующий видит свою кафедру,
// дирекция — институт, а преподаватель-ответственный — только свои строки плана.
const EVENT_VIEW = ['events.view.own', 'events.view.unit', 'events.view.global']
const EVENT_MANAGE = ['events.manage.unit', 'events.manage.global']
const EVENT_SECTION = [
  ...EVENT_VIEW,
  ...EVENT_MANAGE,
  'events.plan.manage.global',
  'events.review.global',
  'events.reports.view.global',
]

// --- заявки ---
// Подать заявку и видеть свои может каждый (`create.own` есть у всех ролей);
// рассматривать все — дирекция и те, кому выдано `manage.global`.
const REQUEST_CREATE = 'requests.create.own'
const REQUEST_MANAGE = 'requests.manage.global'

// «Инициативный студент». Студент копит баллы (`view.own`); преподаватель видит
// итоги семестра; проверяющий засчитывает достижения; выдающий призы решает
// заявки на обмен; администратор раздела настраивает всё (и включает остальное).
const PROACTIVE_VIEW_OWN = 'proactive.view.own'
const PROACTIVE_REPORTS = 'proactive.reports.view.global'
const PROACTIVE_REPORTS_UNIT = 'proactive.reports.view.unit'
const PROACTIVE_REVIEW = 'proactive.achievements.review.global'
const PROACTIVE_REVIEW_UNIT = 'proactive.achievements.review.unit'
const PROACTIVE_ISSUE = 'proactive.prizes.issue.global'
const PROACTIVE_MANAGE = 'proactive.manage.global'

// «Наука»: свои статьи ведёт каждый сотрудник (`manage.own`); руководство
// подразделений и дирекция видят статьи своей области (`view.*`) и запускают
// поиск статей (`manage.unit` / `manage.global`).
const SCIENCE_OWN = 'science.publications.manage.own'
const SCIENCE_VIEW_ALL = ['science.publications.view.unit', 'science.publications.view.global']
const SCIENCE_MANAGE_ALL = ['science.publications.manage.unit', 'science.publications.manage.global']

// --- администрирование ---
// Наличие ЛЮБОГО из этих прав открывает раздел «Администрирование»; каждый его пункт
// при этом имеет собственный ключ доступа.
const ADMIN_SECTION = [
  'access.roles.view.global',
  'access.roles.permissions.update.global',
  'bots.view.global',
  'bots.manage.global',
  'audit.actions.view.global',
  'audit.bot_hooks.view.global',
  'integrations.manage.global',
  'files.manage.global',
  'system.settings.manage.global',
]

const curatorAccessRequests = new WeakMap<object, { version: number; promise: Promise<void> }>()
export const useAuthStore = defineStore('auth', {
  state: () => ({
    userId: null as number | null,
    username: null as string | null,
    profileId: null as number | null,
    fullName: null as string | null,
    surname: null as string | null,
    firstName: null as string | null,
    patronymic: null as string | null,
    // Отображаемые роли: чипы в шапке и на карточке. В решениях доступа не участвуют.
    roles: [] as string[],
    highestRole: null as string | null,
    // Название старшей роли, как оно записано в базе. Только для показа: у
    // пользовательских ролей словаря русских подписей на фронтенде нет.
    highestRoleName: null as string | null,
    // Курирует ли человек хотя бы одну учебную группу. Не право, а факт из базы:
    // раздел «Куратору» весь про «свои» группы, и без них он пуст.
    curatesGroups: false,
    permissions: [] as string[],
    curatorWorkAllowed: false,
    curatorWorkAccessVersion: 0,
    // Ссылка на аватар текущего пользователя (или null). Приходит вместе с
    // личностью, чтобы шапка рисовала фото без отдельного запроса профиля.
    avatarUrl: null as string | null,
    hydrated: false,
    loading: false,
    error: null as string | null,
  }),
  getters: {
    authenticated: (state) => state.username !== null,
    // Отображаемое имя человека: «Фамилия И.О.», с откатом на логин. Используется
    // в шапке и на приветственном экране вместо «сырого» логина.
    displayName: (state) =>
      shortName({
        surname: state.surname,
        first_name: state.firstName,
        patronymic: state.patronymic,
        full_name: state.fullName,
      }) ||
      state.username ||
      'Гость',
    avatarInitials: (state) =>
      personInitials({
        surname: state.surname,
        first_name: state.firstName,
        patronymic: state.patronymic,
        full_name: state.fullName,
      }) || '—',
    greetingName: (state) =>
      firstAndPatronymic({
        surname: state.surname,
        first_name: state.firstName,
        patronymic: state.patronymic,
        full_name: state.fullName,
      }) || state.username || 'Гость',
    can: (state) => (perm: string) =>
      state.permissions.includes(perm) || state.permissions.includes(WILDCARD),
    hasAny: (state) => (perms: string[]) =>
      state.permissions.includes(WILDCARD) || perms.some((p) => state.permissions.includes(p)),
    isSuperuser: (state) => state.permissions.includes(WILDCARD),

    // --- Персональные права ---
    canEditOwnAvatar(): boolean {
      return this.can('profiles.avatar.update.self')
    },
    canEditOwnContacts(): boolean {
      return this.can('profiles.contacts.update.self')
    },
    canManageOwnAccount(): boolean {
      return this.can('accounts.manage.self')
    },

    // --- Приёмная кампания: ровно два гранта ---
    // `admission.view` открывает весь раздел, кроме вкладки «Данные», и все скачивания.
    canAccessStats(): boolean {
      return this.can('admission.view')
    },
    // Скачивание — часть просмотра, отдельного права для него нет и быть не должно.
    canDownloadStats(): boolean {
      return this.can('admission.view')
    },
    // Вкладка «Данные» и кнопка синхронизации.
    canManageAdmissionData(): boolean {
      return this.can('admission.data.manage')
    },

    // --- Мероприятия института ---
    canAccessEvents(): boolean {
      return this.hasAny(EVENT_SECTION) || this.curatorWorkAllowed
    },
    canViewCuratorWork(): boolean { return this.curatorWorkAllowed },
    // Загрузка документов, списков участников и фактических дат.
    canManageEvents(): boolean {
      return this.hasAny(EVENT_MANAGE)
    },
    // Импорт плана и правка плановых полей — дирекция.
    canManageEventPlan(): boolean {
      return this.can('events.plan.manage.global')
    },
    // Приёмка: принять мероприятие или вернуть на доработку.
    canReviewEvents(): boolean {
      return this.can('events.review.global')
    },
    // Сводные отчёты и мониторинги по институту.
    canViewEventReports(): boolean {
      return this.can('events.reports.view.global')
    },

    // --- Заявки ---
    canAccessRequests(): boolean {
      return this.hasAny([REQUEST_CREATE, REQUEST_MANAGE])
    },
    // Полный список заявок с фильтрами и смена статуса.
    canReviewAppeals(): boolean {
      return this.can('system.admin') || (this.canAccessRequests && this.roles.some(role =>
        ['department_head', 'deputy_department_head', 'academic_department_head',
          'academic_acting_department_head', 'academic_office', 'academic_office_head',
          'director', 'deputy_director'].includes(role)))
    },
    canManageRequests(): boolean {
      return this.can(REQUEST_MANAGE)
    },
    // Заявки на обмен баллов на призы рассматривает и тот, кто выдаёт призы.
    canReviewPrizeRequests(): boolean {
      return this.hasAny([REQUEST_MANAGE, PROACTIVE_ISSUE, PROACTIVE_MANAGE])
    },

    // --- Инициативный студент ---
    canAccessProactive(): boolean {
      return this.hasAny([PROACTIVE_VIEW_OWN, PROACTIVE_REPORTS_UNIT, PROACTIVE_REPORTS, PROACTIVE_REVIEW, PROACTIVE_REVIEW_UNIT, PROACTIVE_ISSUE, PROACTIVE_MANAGE])
    },
    // Свои баллы и подача достижений — только у студентов: суперпользователю
    // копить баллы незачем, поэтому здесь точное право, а не `can`.
    canEarnPoints(): boolean {
      return this.permissions.includes(PROACTIVE_VIEW_OWN)
    },
    canReviewAchievements(): boolean {
      return this.hasAny([PROACTIVE_REVIEW, PROACTIVE_REVIEW_UNIT, PROACTIVE_MANAGE])
    },
    canViewProactiveReports(): boolean {
      return this.hasAny([PROACTIVE_REPORTS, PROACTIVE_REPORTS_UNIT, PROACTIVE_REVIEW, PROACTIVE_MANAGE])
    },
    canManageProactive(): boolean {
      return this.can(PROACTIVE_MANAGE)
    },

    // --- Наука ---
    // Раздел, «Мои статьи» и «Найденные статьи» (свои у сотрудника).
    canAccessScience(): boolean {
      return this.hasAny([SCIENCE_OWN, ...SCIENCE_VIEW_ALL, ...SCIENCE_MANAGE_ALL])
    },
    // «Все статьи» области и чужие находки в «Найденных».
    canViewAllPublications(): boolean {
      return this.hasAny([...SCIENCE_VIEW_ALL, ...SCIENCE_MANAGE_ALL])
    },
    // «Поиск статей»: запуск воркера по своим сотрудникам или институту.
    canRunPublicationSearch(): boolean {
      return this.can('science.publications.search.global')
    },

    // --- Рассылки и чаты ---
    canAccessCommunications(): boolean {
      return this.hasAny([...BROADCAST_VIEW, ...BROADCAST_CREATE, ...CHAT_VIEW, ...DIALOG_VIEW])
    },
    canAccessSender(): boolean {
      return this.canAccessCommunications
    },
    canViewBroadcasts(): boolean {
      return this.hasAny([...BROADCAST_VIEW, ...BROADCAST_CREATE])
    },
    // Вкладка «Подразделение»: чужие рассылки своих кафедр.
    canViewUnitBroadcasts(): boolean {
      return this.can('broadcasts.view.unit')
    },
    // Вкладка «Все»: доступна и unit-, и global-читателю — бэкенд сам ограничит выдачу
    // теми рассылками, до которых читатель дотягивается.
    canViewAllBroadcasts(): boolean {
      return this.hasAny(BROADCAST_VIEW_BEYOND_OWN)
    },
    canCreateBroadcast(): boolean {
      return this.hasAny(BROADCAST_CREATE)
    },
    // Рассылки шире курируемых групп — зам. заведующего кафедрой и выше. По
    // этому признаку конструктор показывает плейсхолдеры `{roles}`,
    // `{cloud_folder}` и `{curator_chat_links}`: у куратора они не наполняются
    // данными, и бэкенд отдаёт по ним пустые значения (см. audience_service в
    // users-service). `{group_students}` под этот признак не подпадает — его
    // граница проходит по праву видеть учебные группы.
    canCreateUnitBroadcasts(): boolean {
      return this.hasAny(BROADCAST_CREATE_BEYOND_CURATED)
    },
    canSendBroadcast(): boolean {
      return this.hasAny(BROADCAST_CREATE)
    },
    // Переписка — отдельный ресурс со своей областью видимости.
    canViewDialogs(): boolean {
      return this.hasAny(DIALOG_VIEW)
    },
    canWriteDialogs(): boolean {
      return this.hasAny(DIALOG_WRITE)
    },
    // Чаты — отдельный ресурс: управление рассылками их не открывает.
    canViewChats(): boolean {
      return this.hasAny(CHAT_VIEW)
    },
    canManageChats(): boolean {
      return this.hasAny(CHAT_MANAGE)
    },
    canExportChats(): boolean {
      return this.hasAny(CHAT_EXPORT)
    },

    // --- Справочник людей ---
    // Свою карточку видит каждый вошедший; дальше охват определяет `profiles.view.*`,
    // и режет его бэкенд, а не этот геттер.
    canViewEmployees(): boolean {
      return this.authenticated
    },
    canViewAllEmployees(): boolean {
      return this.can('profiles.view.global')
    },
    canViewStudents(): boolean {
      return this.hasAny(PROFILE_VIEW)
    },
    canViewDirectory(): boolean {
      return this.canViewEmployees || this.canViewStudents
    },
    canViewProfiles(): boolean {
      return this.canViewDirectory
    },
    canEditProfiles(): boolean {
      return this.hasAny(PROFILE_UPDATE)
    },
    // Выгрузка справочника — действие руководителя, а не читателя: куратор видит
    // свою кафедру, но выносить её списком наружу ему незачем.
    canExportProfiles(): boolean {
      return this.hasAny(PROFILE_UPDATE)
    },
    // MAX ID и Telegram ID — по ним пишут человеку от лица бота. Выгружает их
    // только администратор; бэкенд отклоняет эти поля у всех остальных.
    canExportMessengerIds(): boolean {
      return this.isSuperuser
    },
    // Сброс паролей при выгрузке — не «расширенный экспорт», а массовая смена
    // доступа, поэтому право то же, что и у технических идентификаторов:
    // только администратор. Бэкенд проверяет это независимо.
    canResetProfilePasswords(): boolean {
      return this.isSuperuser
    },
    // Вкладка «Доступ» на карточке человека: логин, роли, эффективные права.
    canViewAccessTab(): boolean {
      return this.hasAny([...ACCOUNT_MANAGE, 'access.roles.view.global'])
    },
    canManageAccounts(): boolean {
      return this.hasAny(ACCOUNT_MANAGE)
    },
    canManageMemberships(): boolean {
      return this.hasAny(MEMBERSHIP_MANAGE)
    },
    canAssignRoles(): boolean {
      return this.hasAny(ROLE_ASSIGN)
    },
    // Совокупный признак «человек вообще кем-то управляет» — для пунктов меню.
    canManagePeople(): boolean {
      return this.hasAny([...PROFILE_UPDATE, ...ACCOUNT_MANAGE, ...MEMBERSHIP_MANAGE, ...ROLE_ASSIGN])
    },

    // --- Организационная структура ---
    canViewStructure(): boolean {
      return this.authenticated
    },
    canViewSubdivisions(): boolean {
      return this.hasAny(SUBDIVISION_VIEW)
    },
    canManageSubdivisions(): boolean {
      return this.hasAny(SUBDIVISION_MANAGE)
    },
    // Создание и удаление подразделения — только глобальный менеджер: у unit-менеджера
    // нового подразделения ещё нет в области видимости.
    canCreateSubdivisions(): boolean {
      return this.can('structure.subdivisions.manage.global')
    },
    canViewDirections(): boolean {
      return this.hasAny(DIRECTION_VIEW)
    },
    canManageDirections(): boolean {
      return this.hasAny(DIRECTION_MANAGE)
    },
    canViewGroups(): boolean {
      return this.hasAny(GROUP_VIEW)
    },
    // Свои группы и их состав — то немногое, что открыто куратору-студенту.
    canViewCuratedGroups(): boolean {
      return this.hasAny([GROUP_VIEW_CURATED, ...GROUP_VIEW])
    },
    canManageGroups(): boolean {
      return this.hasAny(GROUP_MANAGE)
    },
    // Обобщённый признак для пунктов меню «управление структурой».
    canManageStructure(): boolean {
      return this.hasAny([...SUBDIVISION_MANAGE, ...DIRECTION_MANAGE, ...GROUP_MANAGE])
    },

    // --- Раздел «Куратору» ---
    // Открыт тому, кто ведёт рассылки по курируемым группам или шире, и
    // куратору-студенту: у него из всего раздела работают только «Мои группы».
    //
    // Одних прав мало: весь раздел построен вокруг «своих» групп, а область
    // `curated` достаётся любой роли с областью подразделения (её приносит
    // `structure.groups.view.unit` через граф `implies`). Такой роли — например
    // начальнику управления — раздел показывал бы пустые «Мои группы», поэтому
    // нужен ещё и факт кураторства. Поиск по группам, который жил здесь для
    // ролей выше куратора, полностью повторяет «Орг. структура → Учебные группы».
    canAccessCurator(): boolean {
      return this.curatesGroups && this.hasAny([...BROADCAST_CREATE, GROUP_VIEW_CURATED])
    },
    // «Мои студенты» строится по справочнику людей (`profiles.view.*`), а не по
    // составу группы, поэтому одного входа в раздел мало. Куратор-студент сюда
    // не попадает намеренно: справочник людей ему не открыт вовсе, и вкладка
    // показывала бы ему пустую таблицу. Его сценарий — «Мои группы» и состав
    // группы, который открывает `structure.groups.view.curated`.
    canViewCuratedStudents(): boolean {
      return this.canAccessCurator && this.canViewStudents
    },
    // Шире куратора: видит не только свои группы, но и поиск по подразделению/институту.
    isAboveCurator(): boolean {
      return this.hasAny(['broadcasts.create.unit', 'broadcasts.create.global', ...PROFILE_VIEW])
    },

    // --- Администрирование ---
    canAccessAdmin(): boolean {
      return this.hasAny(ADMIN_SECTION)
    },
    canViewRoles(): boolean {
      return this.can('access.roles.view.global')
    },
    canEditRolePermissions(): boolean {
      return this.can('access.roles.permissions.update.global')
    },
    canViewBots(): boolean {
      return this.hasAny(['bots.view.global', 'bots.manage.global'])
    },
    // Ручная отправка отчёта в MAX и изменение настроек бота.
    canManageBots(): boolean {
      return this.can('bots.manage.global')
    },
    canViewLogs(): boolean {
      return this.can('audit.actions.view.global')
    },
    canViewBotHooks(): boolean {
      return this.can('audit.bot_hooks.view.global')
    },
    canManageIntegrations(): boolean {
      return this.can('integrations.manage.global')
    },
    canManageFiles(): boolean {
      return this.can('files.manage.global')
    },
    canManageSystemSettings(): boolean {
      return this.can('system.settings.manage.global')
    },
  },
  actions: {
    _apply(identity: {
      user_id: number
      username: string
      profile_id?: number | null
      full_name?: string
      surname?: string
      first_name?: string
      patronymic?: string
      roles: string[]
      highest_role: string | null
      highest_role_name?: string | null
      curates_groups?: boolean
      permissions: string[]
      avatar_url?: string | null
    }) {
      this.userId = identity.user_id
      this.username = identity.username
      this.profileId = identity.profile_id ?? null
      this.fullName = identity.full_name ?? null
      this.surname = identity.surname ?? null
      this.firstName = identity.first_name ?? null
      this.patronymic = identity.patronymic ?? null
      this.roles = identity.roles
      this.highestRole = identity.highest_role
      this.highestRoleName = identity.highest_role_name ?? null
      this.curatesGroups = identity.curates_groups ?? false
      this.permissions = identity.permissions
      this.avatarUrl = identity.avatar_url ?? null
      this.curatorWorkAllowed = false
      this.curatorWorkAccessVersion++
    },
    async refreshCuratorWorkAccess(): Promise<void> {
      const version = this.curatorWorkAccessVersion
      const pending = curatorAccessRequests.get(this)
      if (pending?.version === version) return pending.promise
      const promise = (async () => {
        let allowed = false
        let timer: ReturnType<typeof setTimeout> | undefined
        try {
          const result = await Promise.race([
            getJson<{ allowed: boolean }>('/api/users/event-curator-work/access', { skipServerErrorRedirect: true }),
            new Promise<never>((_, reject) => { timer = setTimeout(() => reject(new Error('Access lookup timed out')), 2000) }),
          ])
          allowed = result.allowed === true
        } catch { /* An optional report gate must never clear the signed-in identity. */ }
        finally { clearTimeout(timer) }
        if (version === this.curatorWorkAccessVersion && this.authenticated) this.curatorWorkAllowed = allowed
      })()
      curatorAccessRequests.set(this, { version, promise })
      try { await promise } finally { if (curatorAccessRequests.get(this)?.promise === promise) curatorAccessRequests.delete(this) }
    },
    // Меняется, когда пользователь загрузил или удалил свой аватар: страница уже
    // получила обновлённый профиль, шапке достаточно новой ссылки.
    setAvatarUrl(url: string | null) {
      this.avatarUrl = url
    },
    _clear() {
      this.userId = null
      this.username = null
      this.profileId = null
      this.fullName = null
      this.surname = null
      this.firstName = null
      this.patronymic = null
      this.roles = []
      this.highestRole = null
      this.highestRoleName = null
      this.curatesGroups = false
      this.permissions = []
      this.curatorWorkAllowed = false
      this.curatorWorkAccessVersion++
      this.avatarUrl = null
    },
    async hydrate() {
      this.loading = true
      this.error = null
      try {
        this._apply(await apiMe())
        await this.refreshCuratorWorkAccess()
        // Личность установлена — можно подтянуть её цветовую схему из профиля.
        // Не ждём: до ответа работает значение из localStorage.
        void useScheme().syncSchemeFromProfile()
      } catch {
        this._clear()
      } finally {
        this.hydrated = true
        this.loading = false
      }
    },
    // Перечитать свою личность после изменения прав роли — новый набор permissions
    // применяется к следующим запросам без повторного входа.
    async refreshPermissions() {
      try {
        this._apply(await apiMe())
        await this.refreshCuratorWorkAccess()
      } catch {
        // Сессия могла истечь; охранники маршрутов разберутся при следующем переходе.
      }
    },
    async login(payload: LoginPayload): Promise<boolean> {
      this.loading = true
      this.error = null
      try {
        this._apply(await apiLogin(payload))
        await this.refreshCuratorWorkAccess()
        this.hydrated = true
        // Схема — у каждого своя, поэтому перечитываем её и при смене пользователя.
        void useScheme().syncSchemeFromProfile()
        return true
      } catch {
        this._clear()
        this.hydrated = true
        this.error = 'Неверный логин или пароль'
        return false
      } finally {
        this.loading = false
      }
    },
    async logout() {
      this.loading = true
      this.error = null
      try {
        await apiLogout()
      } catch {
        // ignore logout errors, still clear local state below
      } finally {
        this._clear()
        // Личности мало: в остальных сторах остаются справочники, рассылки,
        // переписки и статистика прежнего пользователя, а их флаги «уже
        // загружено» не дают перечитать данные. Следующий вход в этой же
        // вкладке показал бы чужое, поэтому кэш сбрасываем целиком.
        resetAllStores(['auth'])
        useScheme().resetScheme()
        this.loading = false
      }
    },
  },
})
