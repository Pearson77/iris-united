import { useAuthStore } from '@/stores/auth'

// Централизованная action-policy фронтенда: каждая проверка здесь соответствует ровно
// одному backend-guard'у, чтобы шаблоны не собирали доступ из разрозненных геттеров.
//
// Фронтенд НИЧЕГО не защищает. Скрытая кнопка — это удобство, а не ограничение:
// окончательное решение всегда принимает бэкенд, и на 403 страница должна показывать
// понятное состояние, а не выглядеть сломанной.
//
// Про object scope: точную область пользователя (его подразделения) фронт не знает и
// знать не должен — она приходит вместе с объектом. Там, где бэкенд считает `can_*` для
// конкретной записи (рассылки), используем именно их; в остальных случаях показываем
// действие носителю соответствующего права и полагаемся на 403.
export function useCan() {
  const auth = useAuthStore()

  return {
    // --- Профили людей ---
    canViewProfile: () => auth.canViewProfiles,
    canViewStudents: () => auth.canViewStudents,
    canViewAllEmployees: () => auth.canViewAllEmployees,
    canEditEmployee: () => auth.canEditProfiles,
    canEditStudent: () => auth.canEditProfiles,
    // Выгрузка справочника и технических идентификаторов — отдельные решения:
    // первое доступно тому, кто людьми управляет, второе только администратору.
    canExportProfiles: () => auth.canExportProfiles,
    canExportMessengerIds: () => auth.canExportMessengerIds,
    // Сброс паролей выгружаемых сотрудников — только администратору.
    canResetProfilePasswords: () => auth.canResetProfilePasswords,
    canManageAccount: () => auth.canManageAccounts,
    canManageMemberships: () => auth.canManageMemberships,
    canAssignRoles: () => auth.canAssignRoles,
    // MAX/Telegram ID — технические привязки, их эндпоинт доступен только
    // системному администратору (не любому глобальному редактору профилей).
    canManageMessengerBindings: () => auth.isSuperuser,
    // Вкладка «Доступ»: логин, роли и эффективные права человека.
    canSeeAccountDetails: () => auth.canViewAccessTab,
    // Одноразовая ссылка регистрации в боте: выдать её — значит открыть вход в
    // чужой профиль, поэтому право то же, что и на управление учётной записью
    // (`accounts.manage.*`), а не на просмотр профиля.
    canIssueRegistrationInvite: () => auth.canManageAccounts,
    // Одобрить заявку из бота — значит создать профиль студента и выдать ему
    // роль, поэтому право то же, что и на управление учётной записью, а не на
    // просмотр профилей.
    canDecideRegistrationRequest: () => auth.canManageAccounts,

    // --- Своя учётная запись ---
    canEditOwnAvatar: () => auth.canEditOwnAvatar,
    canEditOwnContacts: () => auth.canEditOwnContacts,
    canManageOwnAccount: () => auth.canManageOwnAccount,

    // --- Организационная структура ---
    canViewStructure: () => auth.canViewStructure,
    canManageSubdivisions: () => auth.canManageSubdivisions,
    canCreateSubdivisions: () => auth.canCreateSubdivisions,
    canManageDirections: () => auth.canManageDirections,
    canManageGroups: () => auth.canManageGroups,
    canManageStructure: () => auth.canManageStructure,

    // --- Рассылки ---
    canViewBroadcasts: () => auth.canViewBroadcasts,
    // Чужие рассылки: `broadcasts.view.unit|global`, то есть зам. заведующего и
    // выше. Отличается от `canViewBroadcasts`, которому хватает права создавать
    // свои — им обладает и куратор.
    canViewAllBroadcasts: () => auth.canViewAllBroadcasts,
    canCreateBroadcast: () => auth.canCreateBroadcast,
    canCreateUnitBroadcasts: () => auth.canCreateUnitBroadcasts,
    canSendBroadcast: () => auth.canSendBroadcast,
    // Действия над КОНКРЕТНОЙ рассылкой берутся из `can_*`, посчитанных бэкендом для
    // этой записи: только он знает, чья она и к каким подразделениям привязана.
    canEditBroadcast: (broadcast?: { can_edit?: boolean } | null) => broadcast?.can_edit === true,
    canDeleteBroadcast: (broadcast?: { can_delete?: boolean } | null) => broadcast?.can_delete === true,
    canDispatchBroadcast: (broadcast?: { can_send?: boolean } | null) => broadcast?.can_send === true,
    canCancelBroadcast: (broadcast?: { can_cancel?: boolean } | null) => broadcast?.can_cancel === true,
    canExportBroadcast: (broadcast?: { can_export?: boolean } | null) => broadcast?.can_export === true,

    // --- Переписка с ботом ---
    // Раздел открывает dialogs.*; отвечать может тот же, кто видит, но право
    // проверяется отдельно — для конкретной переписки его считает бэкенд.
    canViewDialogs: () => auth.canViewDialogs,
    canWriteDialogs: () => auth.canWriteDialogs,
    canWriteInDialog: (dialog?: { can_write?: boolean } | null) => dialog?.can_write === true,

    // --- Чаты (отдельный ресурс, не часть управления рассылками) ---
    canViewChats: () => auth.canViewChats,
    canManageChats: () => auth.canManageChats,
    canExportChats: () => auth.canExportChats,

    // --- Мероприятия института ---
    // Действия над КОНКРЕТНЫМ мероприятием берутся из `can_*`, посчитанных
    // бэкендом для этой записи: только он знает, к какой кафедре она относится
    // и входит ли эта кафедра в подразделения человека.
    canAccessEvents: () => auth.canAccessEvents,
    canManageEvents: () => auth.canManageEvents,
    canManageEvent: (event?: { can_manage?: boolean } | null) => event?.can_manage === true,
    canManageEventPlan: () => auth.canManageEventPlan,
    canReviewEvents: () => auth.canReviewEvents,
    canReviewEvent: (event?: { can_review?: boolean } | null) => event?.can_review === true,
    canViewEventReports: () => auth.canViewEventReports,

    // --- Заявки ---
    // Отозвать или рассмотреть КОНКРЕТНУЮ заявку решает бэкенд (`can_*` записи).
    canAccessRequests: () => auth.canAccessRequests,
    canReviewAppeals: () => auth.canReviewAppeals,
    canManageRequests: () => auth.canManageRequests,
    canReviewPrizeRequests: () => auth.canReviewPrizeRequests,

    // --- Инициативный студент ---
    canAccessProactive: () => auth.canAccessProactive,
    canEarnPoints: () => auth.canEarnPoints,
    canReviewAchievements: () => auth.canReviewAchievements,
    canViewProactiveReports: () => auth.canViewProactiveReports,
    canManageProactive: () => auth.canManageProactive,

    // --- Приёмная кампания ---
    canAccessStats: () => auth.canAccessStats,
    canExportStats: () => auth.canDownloadStats,
    canManageAdmissionData: () => auth.canManageAdmissionData,

    // --- Администрирование ---
    canAccessAdmin: () => auth.canAccessAdmin,
    canViewRoles: () => auth.canViewRoles,
    canEditRolePermissions: () => auth.canEditRolePermissions,
    canViewBots: () => auth.canViewBots,
    canManageBots: () => auth.canManageBots,
    canViewLogs: () => auth.canViewLogs,
    canViewBotHooks: () => auth.canViewBotHooks,
    canManageIntegrations: () => auth.canManageIntegrations,
    canManageFiles: () => auth.canManageFiles,
  }
}
