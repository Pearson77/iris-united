import assert from 'node:assert/strict'
import { test } from 'node:test'
import { buildSubdivisionDirectory, visibleSubdivisionRows } from '../src/views/structure/subdivisionDirectory.ts'

const unit = (id, name, parent_id = null, extra = {}) => ({
  id, name, parent_id, short_name: '', slug: `unit-${id}`, type: 'unit', ...extra,
})
const items = [
  unit(9, 'Учебная лаборатория', 7),
  unit(7, 'Кафедра индустриального программирования', 6, { type: 'department' }),
  unit(6, 'Институт радиоэлектроники и индустриального программирования', 2, { short_name: 'ИРИП' }),
  unit(5, 'Институт дополнительного образования', null, { short_name: 'ИДО' }),
  unit(4, 'Канцелярия Института радиоэлектроники и индустриального программирования', 2),
  unit(3, 'Учебный отдел', 2),
  unit(2, 'Директорат', 1),
  unit(1, 'Администрация сайта'),
  unit(8, 'Научно-учебная лаборатория индустриального программирования', 7),
  unit(10, 'Космоцентр', 6),
  unit(11, 'Отдел Космоцентра', 10),
  unit(12, 'Сектор учебного отдела', 3),
  unit(13, 'Студия дизайна «ДизОлл»', 6),
  unit(14, 'Кафедра высшей математики', 6, { type: 'department' }),
  unit(15, 'Прочее подразделение без родителя'),
]

test('only main units and all departments are roots in the requested order', () => {
  const roots = buildSubdivisionDirectory(items)
  assert.deepEqual(roots.map((n) => n.item.id), [1, 2, 3, 4, 5, 6, 14, 7])
  assert.deepEqual(visibleSubdivisionRows(roots, new Set()).map((r) => r.id), [1, 2, 3, 4, 5, 6, 14, 7])
  assert.deepEqual(roots.find((n) => n.item.id === 6).children.map((n) => n.item.id), [10, 13])
  assert.equal(roots.find((n) => n.item.id === 2).children.length, 0)
})

test('departments expand independently and children stay with their paged root', () => {
  const roots = buildSubdivisionDirectory(items)
  const rows = visibleSubdivisionRows(roots.slice(-1), new Set([7]))
  assert.deepEqual(rows.map((r) => [r.id, r.depth]), [[7, 0], [8, 1], [9, 1]])
  assert.deepEqual(visibleSubdivisionRows(roots.slice(-1), new Set()).map((r) => r.id), [7])
})

test('nested units expand recursively without duplicating promoted departments', () => {
  const roots = buildSubdivisionDirectory(items)
  const rows = visibleSubdivisionRows(roots, new Set([6, 10, 7, 3]))
  assert.equal(rows.length, new Set(rows.map((r) => r.id)).size)
  assert.equal(rows.find((r) => r.id === 11).depth, 2)
  assert.equal(rows.find((r) => r.id === 12).depth, 1)
  assert.equal(rows.find((r) => r.id === 7).depth, 0)
  assert.equal(rows.find((r) => r.id === 14).depth, 0)
})

test('a malformed cycle cannot hang expansion', () => {
  const roots = buildSubdivisionDirectory([
    unit(1, 'ИРИП', 2, { short_name: 'ИРИП' }),
    unit(2, 'Лаборатория', 1),
  ])
  assert.deepEqual(visibleSubdivisionRows(roots, new Set([1, 2])).map((r) => r.id), [1, 2])
})


test('base departments are visible only inside the expanded institute, with their own laboratories', () => {
  const roots = buildSubdivisionDirectory([
    ...items,
    unit(20, 'Базовая кафедра № 130', null, { type: 'base_department' }),
    unit(21, 'Учебная лаборатория базовой кафедры', 20, { type: 'laboratory' }),
  ])
  assert.ok(!visibleSubdivisionRows(roots, new Set()).some((r) => r.id === 20))
  const opened = visibleSubdivisionRows(roots, new Set([6]))
  assert.equal(opened.find((r) => r.id === 20).depth, 1)
  assert.ok(!opened.some((r) => r.id === 21))
  const nested = visibleSubdivisionRows(roots, new Set([6, 20]))
  assert.equal(nested.find((r) => r.id === 21).depth, 2)
  assert.equal(nested.filter((r) => r.id === 20).length, 1)
})
