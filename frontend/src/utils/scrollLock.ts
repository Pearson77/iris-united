// Блокировка прокрутки страницы под открытым листом или окном. Счётчик, а не флаг:
// лист выбора может открыться поверх листа фильтров, и закрытие верхнего не должно
// разблокировать страницу под нижним.
let locks = 0
let previousOverflow = ''

export function lockScroll(): void {
  if (locks === 0) {
    previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
  }
  locks += 1
}

export function unlockScroll(): void {
  if (locks === 0) return
  locks -= 1
  if (locks === 0) document.body.style.overflow = previousOverflow
}
