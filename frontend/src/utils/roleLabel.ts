// Русские названия ролей по их коду (слагу). Словарь соответствует seed
// бэкенда (users-service `db/models.py`, кортеж ROLES). Нужен там, где на экран
// попадает `highest_role` — это код роли, а не её человекочитаемое название.

export const ROLE_LABELS: Record<string, string> = {
  student: 'Студент',
  student_curator: 'Куратор-студент',
  employee: 'Сотрудник',
  teacher: 'Преподаватель',
  laboratory_head: 'Заведующий лабораторией',
  deputy_laboratory_head: 'Зам. заведующего лабораторией',
  engineer: 'Инженер',
  laboratory_assistant: 'Лаборант',
  curator: 'Куратор-преподаватель',
  deputy_department_head: 'Зам. заведующего кафедрой',
  department_head: 'Заведующий кафедрой',
  academic_office: 'Сотрудник УО',
  academic_office_head: 'Начальник УО',
  deputy_director: 'Заместитель директора',
  director: 'Директор института',
  admin: 'Администратор',
}

// Уровни ролей по коду — иерархия «старшинства», зеркало поля level из seed
// бэкенда (users-service `db/models.py`, кортеж ROLES). Нужны для сортировки
// сотрудников по роли от высшей к низшей.
// ВНИМАНИЕ: порядок отображения, а не уровень доступа. Используется только для
// сортировки списков людей «от старших к младшим» и подписи роли в шапке. Ни один
// guard не имеет права на него опираться — доступ выводится только из permissions.
export const ROLE_LEVELS: Record<string, number> = {
  student: 10,
  student_curator: 15,
  employee: 20,
  laboratory_assistant: 21,
  engineer: 22,
  teacher: 25,
  deputy_laboratory_head: 37,
  laboratory_head: 38,
  curator: 30,
  deputy_department_head: 39,
  department_head: 40,
  academic_office: 50,
  academic_office_head: 51,
  deputy_director: 59,
  director: 60,
  admin: 70,
}

// Числовой уровень роли по коду (0 для неизвестных/кастомных ролей, чтобы они
// уходили в конец при сортировке от высшей к низшей).
export function roleLevel(code: string | null | undefined): number {
  if (!code) return 0
  return ROLE_LEVELS[code] ?? 0
}

// Вернуть русское название роли по коду. Если передан список ролей объекта
// (`{ code, name }`) — сначала ищем название в нём (так резолвятся и кастомные
// роли), затем в статическом словаре, иначе возвращаем сам код.
export function roleLabel(
  code: string | null | undefined,
  roles?: { code: string; name: string }[],
): string {
  if (!code) return ''
  return roles?.find((r) => r.code === code)?.name ?? ROLE_LABELS[code] ?? code
}
