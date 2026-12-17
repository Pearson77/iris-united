// Форматирование имени человека для компактных мест (шапка, списки):
// «Иванов Иван Иванович» → «Иванов И.И.».

interface NameParts {
  surname?: string | null
  first_name?: string | null
  patronymic?: string | null
  full_name?: string | null
}

function resolveNameParts(parts: NameParts) {
  let surname = (parts.surname ?? '').trim()
  let first = (parts.first_name ?? '').trim()
  let patronymic = (parts.patronymic ?? '').trim()
  const words = (parts.full_name ?? '').trim().split(/\s+/).filter(Boolean)

  if (!surname) surname = words[0] ?? ''
  if (!first) first = words[1] ?? ''
  if (!patronymic) patronymic = words[2] ?? ''

  return { surname, first, patronymic }
}

function initial(part: string): string {
  return `${part[0].toLocaleUpperCase('ru')}.`
}

// Инициалы для пустого аватара: «Алехин Михаил Алексеевич» → «МА».
export function personInitials(parts: NameParts): string {
  const { surname, first, patronymic } = resolveNameParts(parts)
  const initials = [first, patronymic]
    .filter(Boolean)
    .map((part) => part[0].toLocaleUpperCase('ru'))
    .join('')
  return initials || surname.slice(0, 1).toLocaleUpperCase('ru')
}

// Имя для персонального приветствия: «Алехин Михаил Алексеевич» → «Михаил Алексеевич».
export function firstAndPatronymic(parts: NameParts): string {
  const { first, patronymic } = resolveNameParts(parts)
  return [first, patronymic].filter(Boolean).join(' ')
}

// «Фамилия И.О.» из структурированных частей, а если их нет — разбираем
// full_name по словам («Фамилия Имя Отчество»). Пустой результат — если совсем
// нет данных; вызывающий сам подставляет запасной вариант (логин).
export function shortName(parts: NameParts): string {
  const { surname, first, patronymic } = resolveNameParts(parts)

  if (!surname && !first && !patronymic) return ''

  const initials = [first, patronymic].filter(Boolean).map(initial).join('')
  if (!surname) return initials
  return initials ? `${surname} ${initials}` : surname
}
