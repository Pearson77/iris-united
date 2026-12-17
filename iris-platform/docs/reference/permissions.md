# Каталог прав и ролей

Сводка. Механика — в [«Модели доступа»](../architecture/security.md), исходник —
`users-service/src/permissions/catalog.py` и `roles.py`, проверяется при старте
сервиса и отдаётся фронтенду через `GET /api/users/permissions`.

## Роли

Ранг `level` — **только порядок отображения**. Ни один guard на него не опирается.

| `code` | Название | `level` | Обязанности |
|---|---|---:|---|
| `student` | Студент | 10 | обучающийся: взаимодействует только с ботом |
| `student_curator` | Куратор-студент | 15 | «младший» куратор группы: просмотр своих групп и их состава |
| `employee` | Сотрудник | 20 | статистика приёмной комиссии, минимальная информация |
| `curator` | Куратор-преподаватель | 30 | контроль успеваемости и опросы своих групп |
| `deputy_department_head` | Зам. заведующего кафедрой | 39 | управление кураторами и рассылки по кафедре |
| `department_head` | Заведующий кафедрой | 40 | то же плюс назначение заместителей |
| `academic_office` | Сотрудник УО | 50 | вся статистика и рассылки по институту |
| `academic_office_head` | Начальник УО | 51 | вся статистика и рассылки по институту |
| `deputy_director` | Заместитель директора | 59 | управление всеми пользователями и структурой |
| `director` | Директор института | 60 | то же плюс назначение заместителей |
| `admin` | Администратор | 70 | полный доступ |

Пользователю можно назначить несколько ролей; эффективные права — объединение.

!!! note "Два вида кураторов — одна связь"
    `curator` и `student_curator` одинаково связаны с группами через
    `curator_groups` и одинаково получают область `curated`. Различаются они
    только правами в ней: у преподавателя — рассылки и переписка, у студента —
    единственное `structure.groups.view.curated`, просмотр. В выдаче учебной
    группы они идут разными списками (`curators` и `student_curators`), чтобы
    студент не занимал в интерфейсе место преподавателя.

!!! note "Заместитель и руководитель равны по правам"
    `deputy_department_head` и `department_head` держат один набор; то же у
    `deputy_director` и `director`. Различается только порядок отображения.
    Назначить заместителя может любой, у кого есть `access.roles.assign.*`,
    дотягивающееся до этого человека — сравнения рангов в системе нет.

## Структура кода права

```
profiles . view . unit
   ↑        ↑      ↑
ресурс   действие область
```

| Область | Что попадает |
|---|---|
| `self` | только собственный профиль или аккаунт |
| `own` | только созданный самим пользователем объект |
| `curated` | только курируемые группы |
| `unit` | подразделения, в которых пользователь состоит на момент запроса |
| `global` | все объекты системы |

## Персональные

| Код | Описание | Включает |
|---|---|---|
| `profiles.avatar.update.self` | свой аватар | — |
| `profiles.contacts.update.self` | свои контакты | — |
| `accounts.manage.self` | пароль и свои сессии | оба предыдущих |

## Люди и доступ

| Код (`.unit` / `.global`) | Описание | Включает |
|---|---|---|
| `profiles.view.*` | просмотр пользователей | — |
| `profiles.update.*` | редактирование профилей | `profiles.view.*` |
| `accounts.manage.*` | логины, пароли, сессии | `profiles.update.*` |
| `profiles.memberships.manage.*` | принадлежность к подразделениям | `profiles.view.*` |
| `access.roles.assign.*` | назначение ролей | `profiles.view.*` |

## Оргструктура

| Код (`.unit` / `.global`) | Описание | Включает |
|---|---|---|
| `structure.subdivisions.view.*` | просмотр подразделений | — |
| `structure.subdivisions.manage.*` | изменение подразделений | предыдущее |
| `structure.directions.view.*` | направления | `structure.subdivisions.view.*` |
| `structure.directions.manage.*` | управление направлениями | предыдущее |
| `structure.groups.view.curated` | только курируемые группы и их состав | — |
| `structure.groups.view.*` | учебные группы | `structure.directions.view.*`, `structure.groups.view.curated` |
| `structure.groups.manage.*` | группы, кураторы, старосты | предыдущее |

`structure.groups.view.curated` — весь доступ куратора-студента: список своих
групп (`GET /api/users/study-groups`) и их состав
(`GET /api/users/study-groups/{id}/students`, срезанный профиль без учётных
данных). Ни справочника людей, ни карточек студентов оно не открывает — за них
отвечает `profiles.view.*`, которого у роли нет.

Создать или удалить подразделение может только держатель
`structure.subdivisions.manage.global`; удаление требует `confirm=true` после
`GET /api/users/subdivisions/{id}/deletion-preview`.

## Рассылки, переписка и чаты

| Код | Описание | Включает |
|---|---|---|
| `broadcasts.view.own` | свои рассылки | — |
| `broadcasts.manage.own` | управление своими | `broadcasts.view.own` |
| `broadcasts.view.unit` | рассылки своих подразделений | `broadcasts.view.own` |
| `broadcasts.create.curated` | рассылки по курируемым группам | `broadcasts.manage.own` |
| `broadcasts.create.unit` | рассылки по своим подразделениям | `broadcasts.manage.own` |
| `broadcasts.manage.unit` | чужие рассылки своих подразделений | `broadcasts.view.unit` |
| `broadcasts.view.global`, `broadcasts.create.global`, `broadcasts.manage.global` | то же без ограничения | — |
| `dialogs.view.curated` | переписка со студентами курируемых групп | — |
| `dialogs.write.curated` | ответы в ней от лица бота | `dialogs.view.curated` |
| `dialogs.view.unit` | переписка с людьми своих подразделений | `dialogs.view.curated` |
| `dialogs.write.unit` | ответы в ней | `dialogs.write.curated`, `dialogs.view.unit` |
| `dialogs.view.global` / `dialogs.write.global` | то же без ограничения | соответствующее `.unit` |
| `chats.view.unit` / `.global` | чаты | — |
| `chats.manage.unit` / `.global` | управление чатами | соответствующее `view` |

Чаты и переписка — **отдельные** наборы: право на рассылки не открывает ни то, ни
другое.

Область у рассылок и у переписки считается по-разному. У рассылки — **по автору**:
чья это запись и к каким подразделениям она привязана. У переписки — **по
собеседнику**: куратор ведёт разговоры со студентами своих групп, руководство
кафедры — с её людьми. Переписка с человеком без профиля не принадлежит ни группе,
ни подразделению и доступна только области `global`.

## Мероприятия института

Восемь кодов. Кафедра ведёт свои мероприятия, дирекция смотрит институт и
принимает работу.

| Код | Что открывает |
|---|---|
| `events.view.own` | мероприятия, где человек указан ответственным |
| `events.view.unit` | мероприятия своей кафедры; включает `events.view.own` |
| `events.manage.unit` | документы, участники и фактические даты кафедры; включает `events.view.unit` |
| `events.view.global` | все мероприятия института; включает `events.view.unit` |
| `events.manage.global` | правка любого мероприятия; включает `events.view.global` и `events.manage.unit` |
| `events.plan.manage.global` | импорт плана из XLSX и правка плановых полей |
| `events.review.global` | приёмка: принять или вернуть на доработку |
| `events.reports.view.global` | сводные отчёты, мониторинги и выгрузки по институту |

!!! note "Плановые поля отделены от фактических правом, а не типом"
    Кафедра видит целевую численность, период и уровень, но не правит их:
    иначе план подгонялся бы под факт, и метрика «план против факта» перестала
    бы что-либо значить. Правит их `events.plan.manage.global`.

!!! warning "Приёмка — не то же самое, что управление"
    `events.manage.global` у дирекции есть, чтобы поправить чужую опечатку в
    закрытом мероприятии, не заставляя кафедру его переоткрывать. Принять
    работу этим правом нельзя — для этого существует `events.review.global`.

## Инициативный студент

Пять кодов. Студенты копят баллы за мероприятия, опросы за баллы из рассылок и
подтверждённые достижения; баллы дают семестровый рейтинг, категорию активности и баланс для
обмена на призы.

| Код | Что открывает |
|---|---|
| `proactive.view.own` | свой баланс баллов, подачу достижений, рейтинг и каталог призов |
| `proactive.reports.view.global` | итоги семестра и категории активности студентов |
| `proactive.achievements.review.global` | проверку поданных достижений и ручное начисление баллов |
| `proactive.manage.global` | каталог призов, категории, пороги, семестры, тарифы мероприятий; включает `proactive.achievements.review.global` и `proactive.reports.view.global` |
| `proactive.prizes.issue.global` | обработку заявок на обмен баллов на призы |

Выдача приза — отдельное право, а не часть `manage.global`: настраивать каталог и
выдавать призы могут разные люди.

## Приёмная кампания

Ровно два гранта:

| Код | Что открывает |
|---|---|
| `admission.view` | все страницы раздела, кроме вкладки «Данные», и все скачивания |
| `admission.data.manage` | вкладку «Данные», историю обновлений и запуск синхронизации; включает `admission.view` |

!!! warning "Отдельных прав на экспорт и синхронизацию нет"
    И быть не должно. Смежное принадлежит другим владельцам: конфигурация
    источников — `integrations.manage.global`, ручная отправка отчёта в MAX —
    `bots.manage.global`. Ни то, ни другое в admission-гранты не входит.

## Административные

| Код | Что открывает |
|---|---|
| `access.roles.view.global` | каталог ролей и их прав (чтение) |
| `access.roles.permissions.update.global` | изменение состава прав роли |
| `bots.view.global` | раздел «Боты» в режиме чтения |
| `bots.manage.global` | настройки ботов и ручную отправку отчёта в MAX |
| `audit.actions.view.global` | журнал действий |
| `audit.bot_hooks.view.global` | хуки ботов и **полный** журнал действий |
| `integrations.manage.global` | конфигурацию источников и интеграционные операции |
| `files.manage.global` | файловое хранилище целиком |
| `system.settings.manage.global` | системные параметры |
| `system.admin` | всё: внутренний wildcard, выдаётся только миграцией |

Наличие **любого** из них открывает раздел «Администрирование»; каждый пункт
внутри проверяется отдельно.

## Матрица роль → права по умолчанию

| Роль | Что получает |
|---|---|
| `student` | `accounts.manage.self`, `proactive.view.own` |
| `student_curator` | `accounts.manage.self`, `structure.groups.view.curated`, `proactive.view.own` |
| `employee` | + `admission.view` |
| `teacher` | как `employee` + `proactive.reports.view.global` |
| `curator` | + `broadcasts.create.curated`, `dialogs.write.curated`, `events.view.unit`, `proactive.reports.view.global` |
| `deputy_department_head`, `department_head` | + права подразделения по людям, структуре и чатам, `broadcasts.create.unit`, `broadcasts.view.unit`, `dialogs.write.unit`, `events.manage.unit`, `proactive.reports.view.global` |
| `academic_office`, `academic_office_head` | `accounts.manage.self`, `admission.data.manage`, `profiles.view.global`, `broadcasts.create.global`, `broadcasts.view.global`, `dialogs.write.global`, `audit.actions.view.global`, `events.view.global`, `events.reports.view.global`, `proactive.reports.view.global` |
| `deputy_director`, `director` | глобальное управление людьми, структурой, рассылками, перепиской, чатами, файлами, ботами, интеграциями, системными настройками и мероприятиями (включая план, приёмку и отчёты), все `proactive.*` кроме `proactive.view.own`; **без** `access.roles.permissions.update.global` |
| `admin` | только `system.admin` |

Набор подразделения (`_UNIT_PEOPLE`): `profiles.view.unit`,
`profiles.update.unit`, `accounts.manage.unit`,
`profiles.memberships.manage.unit`, `access.roles.assign.unit`,
`structure.subdivisions.view.unit`, `structure.directions.view.unit`,
`structure.groups.manage.unit`, `chats.manage.unit`.

### Заявки на регистрацию из бота

Раздел `/management/access/registration-requests` в sender-service открывают
`profiles.update.*` и `accounts.manage.*`, а **решать** по заявкам может лишь тот, у
кого эти права глобальные (`accounts.manage.global` или `profiles.update.global`;
`system.admin` — как всегда). Область здесь не применяется принципиально: у заявки до
решения нет ни подразделения, ни учебной группы, а одобрение заводит человека в
системе и выдаёт ему роль «Студент».

!!! note "Матрица — стартовые значения"
    Дальше роль настраивается через `PUT /api/users/roles/{id}/permissions` под
    `access.roles.permissions.update.global`.

    Сидинг записывает дефолты **только** ролям без единого права, то есть при
    первой установке. Осознанно снятое право не возвращается после рестарта;
    исключение — `system.admin` у роли администратора, он восстанавливается
    всегда.

!!! danger "Новый домен на живой базе раздаётся миграцией"
    Из предыдущего следует: дописать коды в `ROLE_DEFAULT_PERMISSIONS`
    недостаточно — у ролей права уже настроены, и сидинг их не тронет. Новые
    коды встроенным ролям выдаёт alembic-миграция users-service. Так заведены
    `dialogs.*` (`0018`), `events.*` (`0026`), `requests.*` (`0034`) и
    `proactive.*` (`0035`).

## Кто какие права проверяет

| Сервис | Коды |
|---|---|
| users-service | `profiles.*`, `accounts.*`, `access.roles.*`, `structure.*` |
| priem-service | `admission.view`, `admission.data.manage`, `integrations.manage.global`, `bots.view.global`, `bots.manage.global` |
| sender-service | `broadcasts.*`, `dialogs.*`, `chats.*` |
| events-service | `events.*` |
| proactive-students | `proactive.*` |
| bot-service | `bots.view.global`, `bots.manage.global` |
| logs-service | `audit.actions.view.global`, `audit.bot_hooks.view.global` |
| files-service | `files.manage.global` + владение файлом |

`system.admin` подходит везде.

## Защита администратора

- `system.admin` нельзя ни выдать, ни снять через редактор прав;
- роль, дающую `system.admin`, нельзя назначить обычным `access.roles.assign.*`;
- нельзя удалить, отключить или лишить ролей последнего активного администратора;
- нельзя менять собственные роли;
- все изменения ролей и назначений журналируются с `before`/`after`.

Если доступ администратора всё-таки потерян —
[`manage_user_roles.py`](../operations/scripts.md#manage_user_rolespy).
