import type { Subdivision } from '@/api/subdivisions'

type DirectoryItem = Pick<Subdivision, 'id' | 'name' | 'short_name' | 'slug' | 'type' | 'parent_id'>

// These subdivisions are promoted to the first level regardless of their parent.
function mainRank(item: DirectoryItem): number | undefined {
  if (item.slug === 'administratsiya' || item.name === 'Администрация сайта') return 0
  if (item.slug === 'direktorat' || item.name === 'Директорат') return 1
  if (item.slug === 'uchebnyy-otdel' || item.name === 'Учебный отдел') return 2
  if (/^канцелярия(?:\s|$)/iu.test(item.name)) return 3
  if (item.short_name === 'ИДО' || item.name === 'Институт дополнительного образования') return 4
  if (item.short_name === 'ИРИП' || item.name === 'Институт радиоэлектроники и индустриального программирования') return 5
  if (item.type === 'department') return 6
}

export interface DirectoryNode<T> {
  item: T
  children: DirectoryNode<T>[]
}

export function buildSubdivisionDirectory<T extends DirectoryItem>(items: T[]): DirectoryNode<T>[] {
  const nodes = new Map(items.map((item) => [item.id, { item, children: [] } as DirectoryNode<T>]))
  const roots: DirectoryNode<T>[] = []
  const institute = items.find((item) => mainRank(item) === 5)
  for (const item of items) {
    const node = nodes.get(item.id)!
    if (mainRank(item) !== undefined) {
      roots.push(node)
    } else {
      const parentId = item.type === 'base_department' && institute ? institute.id : item.parent_id
      if (parentId !== null && parentId !== item.id) nodes.get(parentId)?.children.push(node)
    }
  }
  const alphabetical = (a: DirectoryNode<T>, b: DirectoryNode<T>) =>
    a.item.name.localeCompare(b.item.name, 'ru') || a.item.id - b.item.id
  roots.sort((a, b) => mainRank(a.item)! - mainRank(b.item)! || alphabetical(a, b))
  for (const node of nodes.values()) node.children.sort(alphabetical)
  return roots
}

export type DirectoryRow<T> = T & { depth: number; hasChildren: boolean }

export function visibleSubdivisionRows<T extends DirectoryItem>(
  roots: DirectoryNode<T>[], expanded: ReadonlySet<number>,
): DirectoryRow<T>[] {
  const rows: DirectoryRow<T>[] = []
  const seen = new Set<number>()
  function visit(node: DirectoryNode<T>, depth: number) {
    if (seen.has(node.item.id)) return
    seen.add(node.item.id)
    rows.push({ ...node.item, depth, hasChildren: node.children.length > 0 })
    if (expanded.has(node.item.id)) {
      for (const child of node.children) visit(child, depth + 1)
    }
  }
  for (const root of roots) visit(root, 0)
  return rows
}
