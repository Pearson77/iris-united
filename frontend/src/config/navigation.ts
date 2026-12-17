// Единая типизированная конфигурация маршрутов и навигации. Это единственный
// источник правды: из него собираются vue-router-маршруты, редиректы со старых
// URL, вкладки хедера, сайдбар раздела, заголовок страницы и хлебные крошки.
//
// Модель навигации: полноширинный хедер с вкладками-разделами (section). У части
// разделов есть свой сайдбар (structure, admission, communications, curator), у
// остальных — нет. Разделы гейтятся правами (access): «Рассылки» —
// canAccessCommunications, «Куратору» — canAccessCurator (куратор-студент, куратор
// и выше; сотрудники без курируемых групп вкладку не видят и на маршруты не
// проходят).
// «Инициативный студент» — canAccessProactive: студенты, преподаватели (итоги),
// проверяющие и администраторы раздела.
// Механика locked (вкладка видна, но неактивна) сохранена для будущих разделов.

import type { Component } from 'vue'

// Разделы приложения (вкладки хедера + служебные).
export type Section =
  | 'home'
  | 'structure'
  | 'events'
  | 'requests'
  | 'proactive'
  | 'science'
  | 'admission'
  | 'communications'
  | 'dialogs'
  | 'curator'
  | 'admin'
  | 'account'

// Ключи геттеров auth-store, которыми гейтятся маршруты и пункты меню.
export type AccessKey =
  | 'canAccessEvents'
  | 'canManageEvents'
  | 'canManageEventPlan'
  | 'canReviewEvents'
  | 'canViewEventReports'
  | 'canViewCuratorWork'
  | 'canAccessRequests'
  | 'canReviewAppeals'
  | 'canManageRequests'
  | 'canReviewPrizeRequests'
  | 'canAccessProactive'
  | 'canEarnPoints'
  | 'canReviewAchievements'
  | 'canViewProactiveReports'
  | 'canManageProactive'
  | 'canAccessScience'
  | 'canViewAllPublications'
  | 'canRunPublicationSearch'
  | 'canAccessStats'
  | 'canManageAdmissionData'
  | 'canAccessCommunications'
  | 'canViewBroadcasts'
  | 'canViewAllBroadcasts'
  | 'canCreateBroadcast'
  | 'canViewChats'
  | 'canViewDialogs'
  | 'canViewEmployees'
  | 'canViewStudents'
  | 'canViewStructure'
  | 'canManageStructure'
  | 'canManagePeople'
  | 'canManageAccounts'
  | 'canEditProfiles'
  | 'canManageIntegrations'
  | 'canAccessCurator'
  | 'canViewCuratedStudents'
  | 'canViewRoles'
  | 'canEditRolePermissions'
  | 'canViewBots'
  | 'canViewLogs'
  | 'canViewBotHooks'
  | 'canManageSystemSettings'
  | 'canAccessAdmin'
  | 'isSuperuser'

type Lazy = () => Promise<Component>

export interface RouteNode {
  /** Уникальное имя маршрута (route name). */
  name: string
  /** Абсолютный путь. */
  path: string
  /** Заголовок страницы и подпись пункта меню. */
  title: string
  /** Раздел, к которому относится маршрут. */
  section: Section
  /** Компонент страницы (ленивый импорт). */
  component: Lazy
  /** Иконка пункта меню сайдбара. */
  icon?: string
  /** Требуемое право на просмотр (геттер auth-store). */
  access?: AccessKey
  /** Название группы в сайдбаре. Узлы без группы — плоский список. */
  group?: string
  /** Имя родительского маршрута — для хлебных крошек и активной вкладки. */
  parent?: string
  /** Показывать ли узел как пункт сайдбара (карточки/детали — false). */
  menu?: boolean
  /**
   * Добавляет ли узел собственную крошку. false — когда маршрут лишь уточняет
   * состояние родительского экрана (выбранный тред в диалогах), а не открывает
   * новую страницу: крошки заканчиваются на родителе.
   */
  breadcrumb?: boolean
  /**
   * На телефоне экран занимает всю высоту: нижний таб-бар скрыт. Для переписки и
   * редакторов, где экранная клавиатура и липкие кнопки не должны делить экран с
   * навигацией. Уйти с такого экрана можно кнопкой «назад» в шапке.
   */
  immersive?: boolean
  /**
   * Рабочий экран на всю видимую высоту: оболочка отдаёт странице ровно место под
   * шапкой, а прокрутка живёт внутри её колонок (список, лента), а не у документа.
   * Действует на компьютере; узкие раскладки такие страницы задают себе сами.
   */
  fullHeight?: boolean
  /** Дополнительный vue-router meta (eduLevel, tab и т.п.). */
  meta?: Record<string, unknown>
  /** Старые пути, которые должны редиректить на этот маршрут. */
  redirectFrom?: string[]
}

// Ленивые импорты страниц.
const P = {
  home: () => import('@/views/HomeView.vue'),
  miniAppUnavailable: () => import('@/views/MiniAppUnavailableView.vue'),

  // Орг. структура (просмотр + редактирование в одном разделе)
  structureSubdivisions: () => import('@/views/structure/SubdivisionsView.vue'),
  structureSubdivisionDetail: () => import('@/views/structure/SubdivisionDetailView.vue'),
  structureSubdivisionMap: () => import('@/views/structure/SubdivisionMapView.vue'),
  structureDirections: () => import('@/views/structure/DirectionsView.vue'),
  structureDirectionDetail: () => import('@/views/structure/DirectionDetailView.vue'),
  structureProfiles: () => import('@/views/structure/DirectionProfilesView.vue'),
  structureGroups: () => import('@/views/structure/GroupsView.vue'),
  structureGroupDetail: () => import('@/views/structure/GroupDetailView.vue'),
  structureEmployees: () => import('@/views/structure/EmployeesView.vue'),
  employeeProfile: () => import('@/views/directory/EmployeeProfileView.vue'),
  employeeEdit: () => import('@/views/structure/EmployeeEditView.vue'),
  structureStudents: () => import('@/views/structure/StudentsView.vue'),
  studentProfile: () => import('@/views/directory/StudentProfileView.vue'),
  studentEdit: () => import('@/views/structure/StudentEditView.vue'),

  // Мероприятия института
  events: () => import('@/views/events/EventsListView.vue'),
  eventDetail: () => import('@/views/events/EventDetailView.vue'),
  eventCreate: () => import('@/views/events/EventCreateView.vue'),
  eventsOverview: () => import('@/views/events/EventsOverviewView.vue'),
  eventsCuratorWork: () => import('@/views/events/InstituteCuratorWorkView.vue'),
  eventsCuratorWorkCard: () => import('@/views/events/InstituteCuratorWorkCard.vue'),
  eventsStudents: () => import('@/views/events/EventsStudentsView.vue'),
  eventsMonitoring: () => import('@/views/events/EventsMonitoringView.vue'),
  eventsPlan: () => import('@/views/events/EventsPlanView.vue'),

  // Заявки
  requests: () => import('@/views/requests/MyRequestsView.vue'),
  requestsReviewAppeals: () => import('@/views/requests/AppealReviewView.vue'),
  requestsReviewNews: () => import('@/views/requests/NewsReviewView.vue'),
  requestsReviewPrizes: () => import('@/views/requests/PrizeReviewView.vue'),
  requestCreate: () => import('@/views/requests/RequestCreateView.vue'),
  requestDetail: () => import('@/views/requests/RequestDetailView.vue'),

  // Инициативный студент
  proactiveHome: () => import('@/views/proactive/ProactiveHomeView.vue'),
  proactiveRating: () => import('@/views/proactive/RatingView.vue'),
  proactiveAchievements: () => import('@/views/proactive/AchievementsView.vue'),
  proactiveAchievementCreate: () => import('@/views/proactive/AchievementCreateView.vue'),
  proactiveAchievementDetail: () => import('@/views/proactive/AchievementDetailView.vue'),
  proactiveCatalog: () => import('@/views/proactive/CatalogView.vue'),
  proactiveReview: () => import('@/views/proactive/ReviewView.vue'),
  proactiveReport: () => import('@/views/proactive/ReportView.vue'),
  proactiveStudent: () => import('@/views/proactive/StudentPointsRedirect.vue'),
  proactiveSettings: () => import('@/views/proactive/SettingsView.vue'),

  // Наука
  scienceMine: () => import('@/views/science/MyPublicationsView.vue'),
  scienceAdd: () => import('@/views/science/PublicationAddView.vue'),
  scienceFound: () => import('@/views/science/FoundPublicationsView.vue'),
  scienceAll: () => import('@/views/science/AllPublicationsView.vue'),
  scienceSearch: () => import('@/views/science/PublicationSearchView.vue'),
  sciencePublication: () => import('@/views/science/PublicationDetailView.vue'),

  // Приёмная кампания (бывш. stats)
  admissionOverview: () => import('@/views/admission/AdmissionOverview.vue'),
  daily: () => import('@/views/stats/DailyStatsView.vue'),
  directionDetail: () => import('@/views/stats/DirectionDetailView.vue'),
  comparison: () => import('@/views/stats/HistoricalComparisonView.vue'),
  admissionData: () => import('@/views/admission/AdmissionData.vue'),
  admissionEntrants: () => import('@/views/admission/EntrantsView.vue'),

  // Коммуникации (бывш. sender)
  broadcasts: () => import('@/views/sender/BroadcastsView.vue'),
  broadcastCreate: () => import('@/views/sender/BroadcastCreateView.vue'),
  broadcastDetail: () => import('@/views/sender/BroadcastDetailView.vue'),
  dialogs: () => import('@/views/sender/DialogsView.vue'),
  templates: () => import('@/views/sender/TemplatesView.vue'),
  templateCreate: () => import('@/views/sender/TemplateCreateView.vue'),
  conversations: () => import('@/views/sender/ConversationsView.vue'),

  // Куратору
  meSubdivision: () => import('@/views/me/MySubdivisionView.vue'),
  meGroups: () => import('@/views/me/MyGroupsView.vue'),
  meStudents: () => import('@/views/me/MyStudentsView.vue'),
  meCuratorWork: () => import('@/views/me/MyCuratorWorkView.vue'),
  meBroadcasts: () => import('@/views/me/MyBroadcastsView.vue'),

  // Аккаунт (профиль + личные настройки — из меню пользователя)
  me: () => import('@/views/me/MyProfileView.vue'),
  preferences: () => import('@/views/me/PreferencesView.vue'),

  // Админ-панель — закрыто (маршруты сохранены)
  managementHome: () => import('@/views/management/ManagementHome.vue'),
  accounts: () => import('@/views/admin/AdminUsersView.vue'),
  adminEmployees: () => import('@/views/sender/EmployeesView.vue'),
  roles: () => import('@/views/management/RolesPermissionsView.vue'),
  invites: () => import('@/views/management/InvitesView.vue'),
  registrationRequests: () => import('@/views/management/RegistrationRequestsView.vue'),
  roleEdit: () => import('@/views/management/RoleEditView.vue'),
  botSettings: () => import('@/views/stats/BotSettingsView.vue'),
  telegramBot: () => import('@/views/stats/TelegramBotView.vue'),
  sources: () => import('@/views/stats/SourcesView.vue'),
  sync: () => import('@/views/stats/SiteUpdatesView.vue'),
  actionLogs: () => import('@/views/system/ActionLogView.vue'),
  botLogs: () => import('@/views/system/BotLogsView.vue'),
  settings: () => import('@/views/system/SettingsView.vue'),
}

// ---------------------------------------------------------------------------
// Главная (без сайдбара)
// ---------------------------------------------------------------------------
const homeNodes: RouteNode[] = [
  { name: 'home', path: '/', title: 'Главная', section: 'home', component: P.home, menu: false },
  // Заглушка мини-приложения: сюда router ведёт с экранов, которые внутри
  // Telegram/MAX не открываются (см. MINI_APP_SECTIONS ниже).
  {
    name: 'mini-app-unavailable', path: '/mini-app/unavailable', title: 'Полная версия',
    section: 'home', component: P.miniAppUnavailable, menu: false,
  },
]

// ---------------------------------------------------------------------------
// Орг. структура
// ---------------------------------------------------------------------------
const structureNodes: RouteNode[] = [
  {
    name: 'structure-subdivisions', path: '/structure/subdivisions', title: 'Подразделения', icon: 'building',
    section: 'structure', component: P.structureSubdivisions, access: 'canViewStructure', menu: true,
    redirectFrom: ['/directory/subdivisions', '/management/structure/subdivisions', '/admin/subdivisions'],
  },
  {
    name: 'structure-subdivision-map', path: '/structure/subdivisions/map', title: 'Карта подразделений',
    section: 'structure', component: P.structureSubdivisionMap, access: 'canViewStructure',
    parent: 'structure-subdivisions', menu: false,
  },
  {
    name: 'structure-subdivision-detail', path: '/structure/subdivisions/:id', title: 'Подразделение',
    section: 'structure', component: P.structureSubdivisionDetail, access: 'canViewStructure',
    parent: 'structure-subdivisions', menu: false,
  },
  {
    name: 'structure-directions', path: '/structure/directions', title: 'Направления', icon: 'sitemap',
    section: 'structure', component: P.structureDirections, access: 'canViewStructure', menu: true,
    redirectFrom: ['/directory/directions', '/management/structure/directions', '/admin/directions'],
  },
  {
    name: 'structure-direction-detail', path: '/structure/directions/:id', title: 'Направление',
    section: 'structure', component: P.structureDirectionDetail, access: 'canViewStructure',
    parent: 'structure-directions', menu: false,
  },
  {
    name: 'structure-profiles', path: '/structure/profiles', title: 'Профили', icon: 'graduation',
    section: 'structure', component: P.structureProfiles, access: 'canViewStructure', menu: true,
  },
  {
    name: 'structure-groups', path: '/structure/groups', title: 'Учебные группы', icon: 'graduation',
    section: 'structure', component: P.structureGroups, access: 'canViewStructure', menu: true,
    redirectFrom: ['/directory/groups', '/management/structure/groups', '/admin/groups'],
  },
  {
    name: 'structure-group-detail', path: '/structure/groups/:id', title: 'Учебная группа',
    section: 'structure', component: P.structureGroupDetail, access: 'canViewStructure',
    parent: 'structure-groups', menu: false,
  },
  {
    name: 'structure-employees', path: '/structure/employees', title: 'Сотрудники', icon: 'users',
    section: 'structure', component: P.structureEmployees, access: 'canViewEmployees', menu: true,
    redirectFrom: ['/directory/employees', '/sender/employees'],
  },
  // `new` объявлен до `:id`, иначе путь попадёт в параметр детали.
  {
    name: 'structure-employee-create', path: '/structure/employees/new', title: 'Новый сотрудник',
    section: 'structure', component: P.employeeEdit, access: 'canEditProfiles',
    parent: 'structure-employees', menu: false,
  },
  {
    name: 'structure-employee-detail', path: '/structure/employees/:id', title: 'Профиль сотрудника',
    section: 'structure', component: P.employeeProfile, access: 'canViewEmployees',
    parent: 'structure-employees', menu: false,
    redirectFrom: ['/directory/employees/:id', '/sender/employees/:id'],
  },
  {
    name: 'structure-employee-edit', path: '/structure/employees/:id/edit', title: 'Редактирование сотрудника',
    section: 'structure', component: P.employeeEdit, access: 'canEditProfiles',
    parent: 'structure-employee-detail', menu: false,
  },
  {
    name: 'structure-students', path: '/structure/students', title: 'Студенты', icon: 'graduation',
    section: 'structure', component: P.structureStudents, access: 'canViewStudents', menu: true,
    redirectFrom: ['/directory/students', '/management/access/students', '/admin/students'],
  },
  // `new` объявлен до `:id`, иначе путь попадёт в параметр детали.
  {
    name: 'structure-student-create', path: '/structure/students/new', title: 'Новый студент',
    section: 'structure', component: P.studentEdit, access: 'canEditProfiles',
    parent: 'structure-students', menu: false,
  },
  {
    name: 'structure-student-detail', path: '/structure/students/:id', title: 'Профиль студента',
    section: 'structure', component: P.studentProfile, access: 'canViewStudents',
    parent: 'structure-students', menu: false,
    redirectFrom: ['/directory/students/:id'],
  },
  {
    name: 'structure-student-edit', path: '/structure/students/:id/edit', title: 'Редактирование студента',
    section: 'structure', component: P.studentEdit, access: 'canEditProfiles',
    parent: 'structure-student-detail', menu: false,
  },
]

// ---------------------------------------------------------------------------
// Мероприятия института
//
// Заведующий кафедрой ведёт свои мероприятия, дирекция смотрит институт целиком.
// Пункты сайдбара гейтятся правами по отдельности: «Сводка института»,
// «Уникальные студенты» и «План» дирекции, список и мониторинг — всем.
// ---------------------------------------------------------------------------
const eventsNodes: RouteNode[] = [
  {
    name: 'events', path: '/events', title: 'Мероприятия', icon: 'calendar',
    section: 'events', component: P.events, access: 'canAccessEvents', menu: true,
  },
  // Статические пути объявлены до `:id`: иначе `/events/plan` попал бы в
  // параметр детали — тем же порядком живут `structure/employees/new` и её соседи.
  {
    name: 'events-overview', path: '/events/reports/overview', title: 'Сводка института', icon: 'chart',
    section: 'events', component: P.eventsOverview, access: 'canViewEventReports', menu: true,
  },
  {
    name: 'events-curator-work', path: '/events/reports/curator-work', title: 'Кураторская работа', icon: 'users',
    section: 'events', component: P.eventsCuratorWork, access: 'canViewCuratorWork', menu: true,
  },
  {
    name: 'events-curator-work-card', path: '/events/reports/curator-work/:kind/:id', title: 'Сведения о кураторской работе',
    section: 'events', component: P.eventsCuratorWorkCard, access: 'canViewCuratorWork', parent: 'events-curator-work', menu: false,
  },
  {
    name: 'events-students', path: '/events/reports/students', title: 'Уникальные студенты', icon: 'graduation',
    section: 'events', component: P.eventsStudents, access: 'canViewEventReports', menu: true,
  },
  {
    name: 'events-monitoring', path: '/events/monitoring', title: 'Мониторинг документов', icon: 'bell',
    section: 'events', component: P.eventsMonitoring, access: 'canAccessEvents', menu: true,
  },
  {
    name: 'events-plan', path: '/events/plan', title: 'План мероприятий', icon: 'upload',
    section: 'events', component: P.eventsPlan, access: 'canManageEventPlan', menu: true,
  },
  {
    name: 'event-create', path: '/events/new', title: 'Добавить мероприятие',
    section: 'events', component: P.eventCreate, access: 'canManageEvents',
    parent: 'events', menu: false,
  },
  {
    name: 'event-detail', path: '/events/:id', title: 'Мероприятие',
    section: 'events', component: P.eventDetail, access: 'canAccessEvents',
    parent: 'events', menu: false,
  },
]

// ---------------------------------------------------------------------------
// Заявки
//
// Студенты и сотрудники подают заявки должностным лицам. Раздел открывается на
// «Моих заявках» — они есть у каждого. Тем, кто рассматривает заявки, в сайдбаре
// добавляется по пункту на каждый вид рассматриваемых заявок (пока — новости).
// ---------------------------------------------------------------------------
const requestsNodes: RouteNode[] = [
  {
    name: 'requests', path: '/requests', title: 'Мои заявки', icon: 'clipboard',
    section: 'requests', component: P.requests, access: 'canAccessRequests', menu: true,
  },
  // Статические пути объявлены до `:id`, чтобы не попасть в параметр карточки.
  {
    name: 'requests-review-appeals', path: '/requests/review/appeals', title: 'Обращения студентов', icon: 'clipboard',
    section: 'requests', component: P.requestsReviewAppeals, access: 'canReviewAppeals',
    group: 'Рассмотрение', menu: true,
  },
  {
    name: 'requests-review-news', path: '/requests/review/news', title: 'Новости на сайт', icon: 'megaphone',
    section: 'requests', component: P.requestsReviewNews, access: 'canManageRequests',
    group: 'Рассмотрение', menu: true,
  },
  {
    name: 'requests-review-prizes', path: '/requests/review/prizes', title: 'Обмен баллов на призы', icon: 'gift',
    section: 'requests', component: P.requestsReviewPrizes, access: 'canReviewPrizeRequests',
    group: 'Рассмотрение', menu: true,
  },
  {
    name: 'request-create', path: '/requests/new', title: 'Новая заявка',
    section: 'requests', component: P.requestCreate, access: 'canAccessRequests',
    parent: 'requests', menu: false,
  },
  {
    name: 'request-detail', path: '/requests/:id', title: 'Заявка',
    section: 'requests', component: P.requestDetail, access: 'canAccessRequests',
    parent: 'requests', menu: false,
  },
]

// ---------------------------------------------------------------------------
// Инициативный студент
//
// Студент открывает раздел на своих баллах; рейтинг и каталог видны всем, у
// кого есть раздел. Преподавателям — итоги семестра, проверяющим — очередь
// достижений, администратору раздела — настройки.
// ---------------------------------------------------------------------------
const proactiveNodes: RouteNode[] = [
  {
    name: 'proactive', path: '/proactive', title: 'Мои баллы', icon: 'star',
    section: 'proactive', component: P.proactiveHome, access: 'canAccessProactive', menu: true,
  },
  {
    name: 'proactive-rating', path: '/proactive/rating', title: 'Рейтинг', icon: 'trophy',
    section: 'proactive', component: P.proactiveRating, access: 'canAccessProactive', menu: true,
  },
  {
    name: 'proactive-achievements', path: '/proactive/achievements', title: 'Мои достижения', icon: 'award',
    section: 'proactive', component: P.proactiveAchievements, access: 'canEarnPoints', menu: true,
  },
  {
    name: 'proactive-catalog', path: '/proactive/catalog', title: 'Каталог призов', icon: 'gift',
    section: 'proactive', component: P.proactiveCatalog, access: 'canAccessProactive', menu: true,
  },
  {
    name: 'proactive-review', path: '/proactive/review', title: 'Проверка достижений', icon: 'check-circle',
    section: 'proactive', component: P.proactiveReview, access: 'canReviewAchievements',
    group: 'Работа с баллами', menu: true,
  },
  {
    name: 'proactive-report', path: '/proactive/report', title: 'Итоги семестра', icon: 'chart',
    section: 'proactive', component: P.proactiveReport, access: 'canViewProactiveReports',
    group: 'Работа с баллами', menu: true,
  },
  {
    name: 'proactive-settings', path: '/proactive/settings', title: 'Настройки раздела', icon: 'settings',
    section: 'proactive', component: P.proactiveSettings, access: 'canManageProactive',
    group: 'Работа с баллами', menu: true,
  },
  // Статические пути объявлены до `:id`, чтобы не попасть в параметр карточки.
  {
    name: 'proactive-achievement-create', path: '/proactive/achievements/new', title: 'Новое достижение',
    section: 'proactive', component: P.proactiveAchievementCreate, access: 'canEarnPoints',
    parent: 'proactive-achievements', menu: false,
  },
  {
    name: 'proactive-achievement-detail', path: '/proactive/achievements/:id', title: 'Достижение',
    section: 'proactive', component: P.proactiveAchievementDetail, access: 'canAccessProactive',
    parent: 'proactive-achievements', menu: false,
  },
  {
    name: 'proactive-student', path: '/proactive/students/:id', title: 'Баллы студента',
    section: 'proactive', component: P.proactiveStudent, access: 'canViewProactiveReports',
    parent: 'proactive-report', menu: false,
  },
]

// ---------------------------------------------------------------------------
// Наука
//
// Научные статьи сотрудников (science-service). Каждый сотрудник ведёт свои
// статьи и подтверждает найденные поиском; руководство подразделений и дирекция
// дополнительно видят все статьи своей области и запускают поиск статей.
// ---------------------------------------------------------------------------
const scienceNodes: RouteNode[] = [
  {
    name: 'science-mine', path: '/science', title: 'Мои статьи', icon: 'file',
    section: 'science', component: P.scienceMine, access: 'canAccessScience', menu: true,
  },
  // Статические пути объявлены до `:id`, чтобы не попасть в параметр карточки.
  {
    name: 'science-add', path: '/science/new', title: 'Добавить статью',
    section: 'science', component: P.scienceAdd, access: 'canAccessScience',
    parent: 'science-mine', menu: false,
  },
  {
    name: 'science-found', path: '/science/found', title: 'Найденные статьи', icon: 'check-circle',
    section: 'science', component: P.scienceFound, access: 'canAccessScience', menu: true,
  },
  {
    name: 'science-all', path: '/science/all', title: 'Все статьи', icon: 'list',
    section: 'science', component: P.scienceAll, access: 'canViewAllPublications', menu: true,
  },
  {
    name: 'science-search', path: '/science/search', title: 'Поиск статей', icon: 'search',
    section: 'science', component: P.scienceSearch, access: 'canRunPublicationSearch', menu: true,
  },
  {
    name: 'science-publication', path: '/science/publications/:id', title: 'Статья',
    section: 'science', component: P.sciencePublication, access: 'canAccessScience',
    parent: 'science-mine', menu: false,
  },
  // Та же карточка, открытая из «Всех статей»: крошки и активный пункт сайдбара
  // остаются на «Всех статьях».
  {
    name: 'science-all-publication', path: '/science/all/:id', title: 'Статья',
    section: 'science', component: P.sciencePublication, access: 'canViewAllPublications',
    parent: 'science-all', menu: false,
  },
]

// ---------------------------------------------------------------------------
// Приёмная кампания
// ---------------------------------------------------------------------------
const admissionNodes: RouteNode[] = [
  {
    name: 'admission-overview', path: '/admission', title: 'Обзор', icon: 'chart',
    section: 'admission', component: P.admissionOverview, access: 'canAccessStats', menu: true,
  },
  {
    name: 'admission-bachelor', path: '/admission/bachelor', title: 'Бакалавриат', icon: 'calendar',
    section: 'admission', component: P.daily, access: 'canAccessStats', menu: true,
    redirectFrom: ['/stats/daily'],
  },
  {
    name: 'admission-master', path: '/admission/master', title: 'Магистратура', icon: 'graduation',
    section: 'admission', component: P.daily, access: 'canAccessStats', meta: { eduLevel: 5 }, menu: true,
    redirectFrom: ['/stats/master/daily'],
  },
  {
    name: 'admission-comparison', path: '/admission/comparison', title: 'Сравнение по годам', icon: 'compare',
    section: 'admission', component: P.comparison, access: 'canAccessStats', menu: true,
    redirectFrom: ['/stats/comparison'],
  },
  {
    // Абитуриенты, запустившие бота по QR-коду со стенда приёмной комиссии.
    name: 'admission-entrants', path: '/admission/entrants', title: 'Абитуриенты', icon: 'users',
    section: 'admission', component: P.admissionEntrants, access: 'canAccessStats', menu: true,
  },
  {
    name: 'admission-data', path: '/admission/data', title: 'Данные', icon: 'database',
    section: 'admission', component: P.admissionData, access: 'canManageAdmissionData', menu: true,
  },
  {
    name: 'direction-detail', path: '/admission/directions/:id', title: 'Направление',
    section: 'admission', component: P.directionDetail, access: 'canAccessStats',
    parent: 'admission-bachelor', menu: false,
    redirectFrom: ['/stats/directions/:id'],
  },
]

// ---------------------------------------------------------------------------
// Коммуникации (рассылки)
// ---------------------------------------------------------------------------
const communicationsNodes: RouteNode[] = [
  {
    name: 'broadcasts', path: '/communications/broadcasts', title: 'Рассылки', icon: 'megaphone',
    section: 'communications', component: P.broadcasts, access: 'canViewBroadcasts', menu: true,
    redirectFrom: ['/sender/broadcasts'],
  },
  {
    name: 'broadcast-create', path: '/communications/broadcasts/new', title: 'Новая рассылка',
    section: 'communications', component: P.broadcastCreate, access: 'canCreateBroadcast',
    parent: 'broadcasts', menu: false, immersive: true, redirectFrom: ['/sender/broadcasts/new'],
  },
  {
    name: 'broadcast-detail', path: '/communications/broadcasts/:id', title: 'Карточка рассылки',
    section: 'communications', component: P.broadcastDetail, access: 'canViewBroadcasts',
    parent: 'broadcasts', menu: false, redirectFrom: ['/sender/broadcasts/:id'],
  },
  {
    name: 'templates', path: '/communications/templates', title: 'Шаблоны', icon: 'calendar',
    section: 'communications', component: P.templates, access: 'canViewBroadcasts', menu: true,
  },
  {
    name: 'template-create', path: '/communications/templates/new', title: 'Новый шаблон',
    section: 'communications', component: P.templateCreate, access: 'canCreateBroadcast',
    parent: 'templates', menu: false, immersive: true,
  },
  {
    name: 'conversations', path: '/communications/conversations', title: 'Чаты', icon: 'message-circle',
    section: 'communications', component: P.conversations, access: 'canViewChats', menu: true,
    redirectFrom: ['/sender/conversations'],
  },
]

// ---------------------------------------------------------------------------
// Диалоги (переписка с ботом)
// ---------------------------------------------------------------------------
// Отдельный раздел, а не пункт «Рассылок»: переписка не рассылка -- у неё своя
// лента, свои таблицы и своя область видимости (по собеседнику), и заходят в неё
// не «когда собрались рассылать», а когда человек написал. Сайдбара у раздела нет:
// список и открытая переписка -- один экран, поэтому `:id` лишь выбирает тред.
const dialogNodes: RouteNode[] = [
  {
    name: 'dialogs', path: '/dialogs', title: 'Диалоги', icon: 'mail',
    section: 'dialogs', component: P.dialogs, access: 'canViewDialogs', menu: true, fullHeight: true,
    redirectFrom: ['/communications/dialogs'],
  },
  {
    name: 'dialog-detail', path: '/dialogs/:id', title: 'Диалог',
    section: 'dialogs', component: P.dialogs, access: 'canViewDialogs',
    parent: 'dialogs', menu: false, breadcrumb: false, immersive: true, fullHeight: true,
    redirectFrom: ['/communications/dialogs/:id'],
  },
]

// ---------------------------------------------------------------------------
// Куратору (роль куратора и выше)
// ---------------------------------------------------------------------------
// «Мои группы» объявлены первыми: это точка входа раздела (на них ведёт вкладка
// хедера).
const curatorNodes: RouteNode[] = [
  {
    name: 'me-groups', path: '/curator/groups', title: 'Мои группы', icon: 'graduation',
    section: 'curator', component: P.meGroups, access: 'canAccessCurator', menu: true,
    redirectFrom: ['/me/groups'],
  },
  {
    name: 'me-students', path: '/curator/students', title: 'Мои студенты', icon: 'users',
    section: 'curator', component: P.meStudents, access: 'canViewCuratedStudents', menu: true,
  },
  {
    name: 'me-curator-work', path: '/curator/work', title: 'Кураторская работа', icon: 'clipboard',
    section: 'curator', component: P.meCuratorWork, access: 'canAccessCurator', menu: true,
  },
  {
    name: 'me-subdivision', path: '/curator/subdivision', title: 'Моё подразделение', icon: 'building',
    section: 'curator', component: P.meSubdivision, access: 'canAccessCurator', menu: false,
    redirectFrom: ['/me/subdivision'],
  },
  {
    name: 'me-broadcasts', path: '/curator/broadcasts', title: 'Мои рассылки', icon: 'megaphone',
    section: 'curator', component: P.meBroadcasts, access: 'canViewBroadcasts', menu: false,
    redirectFrom: ['/me/broadcasts'],
  },
]

// ---------------------------------------------------------------------------
// Аккаунт (меню пользователя, без сайдбара)
// ---------------------------------------------------------------------------
const accountNodes: RouteNode[] = [
  { name: 'me', path: '/me', title: 'Мой профиль', section: 'account', component: P.me, menu: false },
  {
    name: 'preferences', path: '/settings', title: 'Настройки', section: 'account',
    component: P.preferences, menu: false, redirectFrom: ['/admin/settings-personal'],
  },
]

// ---------------------------------------------------------------------------
// Админ-панель (закрыто; маршруты сохранены для будущего включения)
// ---------------------------------------------------------------------------
const adminNodes: RouteNode[] = [
  {
    name: 'management-home', path: '/management', title: 'Обзор', icon: 'home',
    section: 'admin', component: P.managementHome, access: 'canAccessAdmin', menu: false,
  },
  // Управление учётками/профилями людей вынесено в раздел «Орг. структура»
  // (редактирование сотрудника прямо из профиля), поэтому в админ-панели эти
  // пункты скрыты (menu: false); маршруты сохранены для обратной совместимости.
  {
    name: 'mgmt-accounts', path: '/management/access/accounts', title: 'Учётные записи', icon: 'user-shield',
    section: 'admin', component: P.accounts, access: 'canManageAccounts',
    group: 'Пользователи и доступ', menu: false, redirectFrom: ['/admin/users'],
  },
  {
    name: 'mgmt-employees', path: '/management/access/employees', title: 'Профили сотрудников', icon: 'users',
    section: 'admin', component: P.adminEmployees, access: 'canManagePeople',
    group: 'Пользователи и доступ', menu: false,
  },
  {
    name: 'mgmt-roles', path: '/management/access/roles', title: 'Роли и разрешения', icon: 'user-shield',
    section: 'admin', component: P.roles, access: 'canViewRoles',
    group: 'Доступ', menu: true,
  },
  // `new` объявлен до `:id/edit`, чтобы путь не разбирался как параметр.
  {
    name: 'mgmt-role-create', path: '/management/access/roles/new', title: 'Новая роль',
    section: 'admin', component: P.roleEdit, access: 'canEditRolePermissions',
    parent: 'mgmt-roles', menu: false,
  },
  {
    name: 'mgmt-role-edit', path: '/management/access/roles/:id/edit', title: 'Редактирование роли',
    section: 'admin', component: P.roleEdit, access: 'canViewRoles',
    parent: 'mgmt-roles', menu: false,
  },
  {
    // Журнал выдач: сами ссылки выдаются в карточке человека и в карточке группы,
    // а здесь видно, кому они выданы и что с ними стало, и отсюда же отзываются.
    name: 'mgmt-invites', path: '/management/access/invites', title: 'Ссылки регистрации', icon: 'link',
    section: 'admin', component: P.invites, access: 'canManageAccounts',
    group: 'Доступ', menu: true,
  },
  {
    // Заявки от тех, кого бот не нашёл по ФИО, — почти всегда магистры, которых не
    // успели завести. Одобрение создаёт профиль студента, поэтому право то же, что и
    // на управление учётной записью.
    name: 'mgmt-registration-requests', path: '/management/access/registration-requests',
    title: 'Заявки на регистрацию', icon: 'user-shield',
    section: 'admin', component: P.registrationRequests, access: 'canManageAccounts',
    group: 'Доступ', menu: true,
  },
  {
    name: 'mgmt-bot', path: '/management/integrations/bot', title: 'MAX-бот', icon: 'bot',
    section: 'admin', component: P.botSettings, access: 'canViewBots',
    group: 'Боты', menu: true, redirectFrom: ['/stats/bot'],
  },
  {
    name: 'mgmt-telegram-bot', path: '/management/integrations/telegram', title: 'Telegram-бот', icon: 'bot',
    section: 'admin', component: P.telegramBot, access: 'canViewBots',
    group: 'Боты', menu: true,
  },
  {
    // Общие для обоих ботов: и MAX-вебхуки, и Telegram-апдейты пишутся в одну таблицу.
    name: 'mgmt-bot-hooks', path: '/management/audit/bot-hooks', title: 'Вебхуки ботов', icon: 'list',
    section: 'admin', component: P.botLogs, access: 'canViewBotHooks',
    group: 'Боты', menu: true, redirectFrom: ['/admin/bot-logs'],
  },
  {
    name: 'mgmt-sources', path: '/management/integrations/sources', title: 'Источники статистики', icon: 'database',
    section: 'admin', component: P.sources, access: 'canManageIntegrations',
    group: 'Бот MAX', menu: false,
  },
  {
    name: 'mgmt-sync', path: '/management/integrations/sync', title: 'Синхронизация', icon: 'download',
    section: 'admin', component: P.sync, access: 'canManageAdmissionData',
    group: 'Бот MAX', menu: false,
  },
  {
    name: 'mgmt-actions', path: '/management/audit/actions', title: 'Журнал действий', icon: 'list',
    section: 'admin', component: P.actionLogs, access: 'canViewLogs',
    group: 'Аудит', menu: true, redirectFrom: ['/admin/logs'],
  },
  {
    // Страница целиком про настройки MAX-бота и ходит в /api/priem/bot/settings, а тот
    // проверяет bots.view.global / bots.manage.global. С `canManageSystemSettings`
    // страница открывалась, но и загрузка, и сохранение отвечали 403.
    name: 'mgmt-settings', path: '/management/settings', title: 'Настройки системы', icon: 'settings',
    section: 'admin', component: P.settings, access: 'canViewBots',
    group: 'Настройки', menu: true, redirectFrom: ['/admin/settings'],
  },
]

export const routeNodes: RouteNode[] = [
  ...homeNodes,
  ...structureNodes,
  ...eventsNodes,
  ...requestsNodes,
  ...proactiveNodes,
  ...scienceNodes,
  ...admissionNodes,
  ...communicationsNodes,
  ...dialogNodes,
  ...curatorNodes,
  ...accountNodes,
  ...adminNodes,
]

const nodeByName = new Map(routeNodes.map((n) => [n.name, n]))

// --- Вкладки хедера ---

export interface HeaderTab {
  key: Section
  label: string
  /** Подпись под иконкой в нижнем таб-баре телефона: там на пункт ~70px. */
  shortLabel: string
  /** Иконка таб-бара (имя из Icon.vue). */
  icon: string
  /**
   * Место в таб-баре телефона: меньше — левее. Порядок — по тому, что открывают
   * с телефона, а не по хедеру: переписка и рассылки важнее отчётов приёма.
   * Что не поместилось, уходит в «Ещё».
   */
  mobileOrder: number
  /** Куда ведёт вкладка (первый маршрут раздела). */
  to: string
  /** Требуемое право (если раздел гейтится). */
  access?: AccessKey
  /** Раздел закрыт: вкладка видна, но неактивна. */
  locked?: boolean
}

export const headerTabs: HeaderTab[] = [
  {
    key: 'structure', label: 'Структура института', shortLabel: 'Структура', icon: 'building', mobileOrder: 4,
    to: '/structure/subdivisions', access: 'canViewStructure',
  },
  {
    key: 'communications', label: 'Рассылки', shortLabel: 'Рассылки', icon: 'megaphone', mobileOrder: 2,
    to: '/communications/broadcasts', access: 'canAccessCommunications',
  },
  {
    key: 'dialogs', label: 'Диалоги', shortLabel: 'Диалоги', icon: 'message-circle', mobileOrder: 1,
    to: '/dialogs', access: 'canViewDialogs',
  },
  {
    key: 'curator', label: 'Куратору', shortLabel: 'Куратору', icon: 'graduation', mobileOrder: 3,
    to: '/curator/groups', access: 'canAccessCurator',
  },
  {
    key: 'events', label: 'Мероприятия', shortLabel: 'События', icon: 'calendar', mobileOrder: 5,
    to: '/events', access: 'canAccessEvents',
  },
  {
    key: 'requests', label: 'Заявки и обращения', shortLabel: 'Заявки', icon: 'clipboard', mobileOrder: 5.5,
    to: '/requests', access: 'canAccessRequests',
  },
  {
    key: 'proactive', label: 'Инициативный студент', shortLabel: 'Баллы', icon: 'star', mobileOrder: 5.2,
    to: '/proactive', access: 'canAccessProactive',
  },
  {
    key: 'science', label: 'Научные публикации', shortLabel: 'Наука', icon: 'file', mobileOrder: 5.4,
    to: '/science', access: 'canAccessScience',
  },
  {
    key: 'admission', label: 'Приёмная кампания', shortLabel: 'Приём', icon: 'chart', mobileOrder: 6,
    to: '/admission', access: 'canAccessStats',
  },
  {
    key: 'admin', label: 'Админ-панель', shortLabel: 'Админка', icon: 'shield', mobileOrder: 7,
    to: '/management', access: 'canAccessAdmin',
  },
]

// Видимые пользователю вкладки: закрытые показываем всегда (disabled), открытые —
// только при наличии права.
export function visibleHeaderTabs(can: (key: AccessKey) => boolean): HeaderTab[] {
  return headerTabs.filter((tab) => tab.locked || !tab.access || can(tab.access))
}

// Меню сервисов использует адреса и права существующих разделов.
const serviceLabels: Partial<Record<Section, string>> = {
  communications: 'Отправка рассылок',
  dialogs: 'Диалоги бота с пользователями',
  events: 'Мероприятия института',
  admission: 'Приёмная кампания',
  curator: 'Куратору',
  proactive: 'Инициативный студент',
  science: 'Научные публикации',
}

export function isServiceSection(section: Section): boolean {
  return section in serviceLabels
}

// Раскладка выпадающего меню «Сервисы»: колонки, в колонке — разделы (жирная
// ссылка на раздел) с подразделами. Подписи подразделов короче или понятнее
// заголовков страниц, поэтому заданы здесь, а адрес и право берутся из узла.
interface ServiceMenuEntry {
  section: Section
  links: { route: string; label: string }[]
}

const serviceMenuColumns: ServiceMenuEntry[][] = [
  [
    {
      section: 'structure',
      links: [
        { route: 'structure-subdivisions', label: 'Подразделения' },
        { route: 'structure-directions', label: 'Направления' },
        { route: 'structure-profiles', label: 'Профили' },
        { route: 'structure-employees', label: 'Сотрудники' },
        { route: 'structure-students', label: 'Студенты' },
      ],
    },
  ],
  [
    { section: 'communications', links: [] },
    { section: 'dialogs', links: [] },
    { section: 'curator', links: [] },
  ],
  [
    {
      section: 'events',
      links: [
        { route: 'events-overview', label: 'Отчёты' },
        { route: 'events-students', label: 'Уникальные студенты' },
      ],
    },
  ],
  [
    {
      section: 'admission',
      links: [
        { route: 'admission-bachelor', label: 'Бакалавриат и специалитет' },
        { route: 'admission-master', label: 'Магистратура' },
        { route: 'admission-comparison', label: 'Сравнение по годам' },
        { route: 'admission-entrants', label: 'Абитуриенты' },
      ],
    },
  ],
  [
    {
      section: 'proactive',
      links: [
        { route: 'proactive-rating', label: 'Рейтинг студентов' },
        { route: 'proactive-review', label: 'Проверка достижений' },
        { route: 'proactive-report', label: 'Итоги семестра' },
      ],
    },
  ],
  [
    {
      section: 'science',
      links: [
        { route: 'science-found', label: 'Найденные статьи' },
        { route: 'science-all', label: 'Все статьи' },
      ],
    },
  ],
]

export interface ServiceMenuLink {
  name: string
  label: string
  to: string
}

export interface ServiceMenuGroup {
  key: Section
  label: string
  to: string
  links: ServiceMenuLink[]
}

// Колонки меню с учётом прав: раздел виден, если видна его вкладка, подраздел —
// если пользователь проходит на маршрут. Пустые колонки выпадают.
export function serviceMenuFor(tabs: HeaderTab[], can: (key: AccessKey) => boolean): ServiceMenuGroup[][] {
  return serviceMenuColumns
    .map((column) => column.flatMap((entry) => {
      const tab = tabs.find((item) => item.key === entry.section)
      if (!tab) return []
      const links = entry.links.flatMap(({ route, label }) => {
        const node = nodeByName.get(route)
        return node && (!node.access || can(node.access)) ? [{ name: node.name, label, to: node.path }] : []
      })
      return [{ key: tab.key, label: serviceLabels[tab.key] ?? tab.label, to: tab.to, links }]
    }))
    .filter((column) => column.length > 0)
}

// --- Производные структуры для сайдбара ---

export interface NavItem {
  name: string
  label: string
  to: string
  icon?: string
  access?: AccessKey
}

export interface NavSection {
  title: string | null
  items: NavItem[]
}

// Разделы, у которых есть боковое меню.
const SECTIONS_WITH_SIDEBAR: ReadonlySet<Section> = new Set<Section>([
  'structure',
  'events',
  'requests',
  'proactive',
  'science',
  'admission',
  'communications',
  'curator',
  'admin',
])

export function sectionHasSidebar(section: Section | null | undefined): boolean {
  return section != null && SECTIONS_WITH_SIDEBAR.has(section)
}

// Собрать секции сайдбара для раздела в порядке объявления узлов.
export function sidebarSectionsFor(section: Section): NavSection[] {
  const sections: NavSection[] = []
  const index = new Map<string, NavSection>()
  for (const node of routeNodes) {
    if (node.section !== section || node.menu === false) continue
    const key = node.group ?? '__top__'
    let group = index.get(key)
    if (!group) {
      group = { title: node.group ?? null, items: [] }
      index.set(key, group)
      sections.push(group)
    }
    group.items.push({ name: node.name, label: node.title, to: node.path, icon: node.icon, access: node.access })
  }
  return sections
}

// Отфильтровать секции и пункты по правам.
export function visibleSections(sections: NavSection[], can: (key: AccessKey) => boolean): NavSection[] {
  return sections
    .map((section) => ({ ...section, items: section.items.filter((item) => !item.access || can(item.access)) }))
    .filter((section) => section.items.length > 0)
}

// Главная админ-панели берёт отсюда подписи и иконки для своей плашки быстрых
// переходов (полная карта разделов — в сайдбаре).
export const managementSections = sidebarSectionsFor('admin')

// Раздел текущего маршрута.
export function sectionForRoute(name: string | null | undefined): Section {
  return (name ? nodeByName.get(name)?.section : undefined) ?? 'home'
}

// Заголовок страницы по имени маршрута.
export function titleForRoute(name: string | null | undefined): string {
  if (!name) return 'ИРИС'
  return nodeByName.get(name)?.title ?? 'ИРИС'
}

// Активный пункт сайдбара — ближайший menu-предок текущего маршрута. Так на
// подстранице (карточке) подсвечивается её вкладка, но соседние вкладки не
// «залипают» (это и был баг с активной вкладкой).
export function activeMenuName(routeName: string | null | undefined): string | null {
  let current = routeName ? nodeByName.get(routeName) : undefined
  const seen = new Set<string>()
  while (current && !seen.has(current.name)) {
    if (current.menu !== false) return current.name
    seen.add(current.name)
    current = current.parent ? nodeByName.get(current.parent) : undefined
  }
  return null
}

export interface Breadcrumb {
  label: string
  to?: string
  /** Уровень без отдельной страницы: раскрывает меню сервисов в хедере. */
  action?: 'services'
}

function pathWithParams(path: string, params: Record<string, unknown>): string {
  return path.replace(/:([^/]+)/g, (placeholder, key: string) => {
    const raw = params[key]
    const value = Array.isArray(raw) ? raw[0] : raw
    return value == null ? placeholder : encodeURIComponent(String(value))
  })
}

// Хлебные крошки: от корня раздела вниз по цепочке parent к текущему узлу.
// Параметры текущего маршрута подставляются в ссылки на динамических родителей.
export function breadcrumbsFor(
  name: string | null | undefined,
  params: Record<string, unknown> = {},
  currentTitle?: string,
): Breadcrumb[] {
  const node = name ? nodeByName.get(name) : undefined
  if (!node) return [{ label: 'Главная', to: '/' }]

  if (node.name === 'home') return [{ label: 'Главная' }]

  const chain: RouteNode[] = []
  let current: RouteNode | undefined = node
  const seen = new Set<string>()
  while (current && !seen.has(current.name)) {
    seen.add(current.name)
    chain.unshift(current)
    current = current.parent ? nodeByName.get(current.parent) : undefined
  }

  // Узлы с breadcrumb: false своей крошки не дают — цепочка заканчивается на
  // родителе. Его подпись берётся из конфига: динамический заголовок принадлежит
  // скрытому узлу и на родительском экране не к месту.
  const visible = chain.filter((n) => n.breadcrumb !== false)
  const useCurrentTitle = node.breadcrumb !== false

  const crumbs: Breadcrumb[] = [{ label: 'Главная', to: '/' }]
  const serviceLabel = serviceLabels[node.section]
  if (serviceLabel) crumbs.push({ label: 'Сервисы', action: 'services' })

  const sectionTab = headerTabs.find((tab) => tab.key === node.section)
  if (sectionTab) crumbs.push({ label: serviceLabel ?? sectionTab.label, to: sectionTab.to })

  visible.forEach((n, i) => {
    const isLast = i === visible.length - 1
    const label = isLast && useCurrentTitle && currentTitle?.trim() ? currentTitle.trim() : n.title
    crumbs.push(isLast ? { label } : { label, to: pathWithParams(n.path, params) })
  })
  return crumbs
}

export function parentRouteOf(name: string | null | undefined): RouteNode | undefined {
  const node = name ? nodeByName.get(name) : undefined
  return node?.parent ? nodeByName.get(node.parent) : undefined
}

export function getNode(name: string | null | undefined): RouteNode | undefined {
  return name ? nodeByName.get(name) : undefined
}

// --- Навигация на телефоне ---

// Пунктов в нижнем таб-баре вместе с «Главной». Больше пяти на экране 360px не
// помещаются с читаемой подписью.
const TAB_BAR_SLOTS = 5

export interface TabBarLayout {
  /** Вкладки, стоящие в таб-баре сразу после «Главной». */
  primary: HeaderTab[]
  /** Вкладки, ушедшие в лист «Ещё». Пусто — пункта «Ещё» нет. */
  overflow: HeaderTab[]
}

// Раскладка таб-бара: «Главная» всегда первая, дальше доступные вкладки по
// mobileOrder. Если все не помещаются, последний слот отдаётся под «Ещё».
export function tabBarLayout(tabs: HeaderTab[]): TabBarLayout {
  const sorted = tabs.filter((tab) => !tab.locked).sort((a, b) => a.mobileOrder - b.mobileOrder)
  const room = TAB_BAR_SLOTS - 1
  if (sorted.length <= room) return { primary: sorted, overflow: [] }
  return { primary: sorted.slice(0, room - 1), overflow: sorted.slice(room - 1) }
}

// Подпись раздела в компактной шапке телефона: вкладки хедера там нет, и шапка
// говорит, где пользователь находится.
export function sectionLabel(routeName: string | null | undefined): string {
  const node = getNode(routeName)
  if (!node || node.section === 'home') return 'ИРИС'
  return headerTabs.find((tab) => tab.key === node.section)?.label ?? node.title
}

export interface BackTarget {
  /** Заголовок родительского экрана — подпись у стрелки «назад». */
  label: string
  /** Адрес родителя с подставленными параметрами текущего маршрута. */
  to: string
  /** Имя маршрута родителя. */
  name: string
}

// Куда ведёт «назад» в компактной шапке и системная кнопка «Назад» мини-приложения:
// родитель по цепочке parent. У корневых экранов разделов его нет — туда
// приходят с таб-бара, и «назад» там не нужна.
export function backTargetFor(
  name: string | null | undefined,
  params: Record<string, unknown> = {},
): BackTarget | null {
  const parent = parentRouteOf(name)
  if (!parent) return null
  return { label: parent.title, to: pathWithParams(parent.path, params), name: parent.name }
}

// --- Мини-приложения мессенджеров ---

// Внутри Telegram/MAX открывается только часть интерфейса — то, чем удобно
// пользоваться с телефона не выходя из переписки. Остальные экраны показывают
// заглушку со ссылкой на полную версию. Это удобство, а не защита: доступ
// по-прежнему решает бэкенд, а заглушка лишь не пускает в неприспособленный экран.
const MINI_APP_SECTIONS: ReadonlySet<Section> = new Set<Section>(['home', 'communications', 'dialogs', 'proactive', 'requests'])

export function sectionInMiniApp(section: Section): boolean {
  return MINI_APP_SECTIONS.has(section)
}

export function routeInMiniApp(name: string | null | undefined): boolean {
  const node = getNode(name)
  return node ? sectionInMiniApp(node.section) : false
}
