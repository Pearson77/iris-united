import { computed, onActivated, onBeforeUnmount, onDeactivated, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import type { CuratorCapabilities, CuratorOptions, CuratorQuery, CuratorResult } from '@/api/curator'
export function currentCuratorAcademicYear(now = new Date()): string {
  const date = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Moscow', year: 'numeric', month: '2-digit', day: '2-digit' }).format(now)
  const start = Number(date.slice(0, 4)) - (Number(date.slice(5, 7)) < 9 ? 1 : 0)
  return `${start}/${start + 1}`
}
export function useCuratorQuery<T>(query: (body: CuratorQuery) => Promise<CuratorResult<T>>, initialSort: string, work = false, allowed?: () => boolean) {
  const auth = useAuthStore(), route = useRoute(), router = useRouter()
  const permitted = () => auth.canAccessCurator && (allowed?.() ?? true)
  const ownerRoute = route.name
  const allowedSorts = work ? ['date', 'title', 'event_type', 'level_title', 'group_title', 'participant_count', 'confirmation_count'] : initialSort === 'title' ? ['title'] : ['full_name', 'group', 'attendance_percent', 'average_brs', 'initiative_points']
  const routeNumber = (value: unknown, fallback: number, allowed?: number[]) => typeof value === 'string' && /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value)) && Number(value) <= 100000 && (!allowed || allowed.includes(Number(value))) ? Number(value) : fallback
  const scope = computed<'curated' | 'all'>(() => route.query.scope === 'all' ? 'all' : 'curated')
  const filters = reactive({ search: typeof route.query.q === 'string' ? route.query.q.slice(0, 200) : '', programs: null as number[] | null, courses: null as string[] | null, groups: null as number[] | null, academicYear: currentCuratorAcademicYear() })
  const rows = ref<T[]>([]), total = ref(0), page = ref(routeNumber(route.query.page, 1)), pageSize = ref(routeNumber(route.query.size, 25, [10, 25, 50, 100]))
  const sort = ref(typeof route.query.sort === 'string' && allowedSorts.includes(route.query.sort) ? route.query.sort : initialSort), order = ref<'asc' | 'desc'>(route.query.dir === 'asc' || route.query.dir === 'desc' ? route.query.dir : work ? 'desc' : 'asc')
  const options = ref<CuratorOptions>({ programs: [], courses: [], groups: [], academic_years: [] })
  const capabilities = ref<CuratorCapabilities>({ can_view_all_students: false, can_view_all_groups: false })
  const loading = ref(false), error = ref('')
  let request = 0, active = true, timer: ReturnType<typeof setTimeout> | undefined
  function body(): CuratorQuery { return { scope: scope.value, search: filters.search.trim(), program_ids: filters.programs, courses: filters.courses, group_ids: filters.groups, sort: sort.value, order: order.value, page: page.value, page_size: pageSize.value, ...(work ? { academic_year: filters.academicYear } : {}) } }
  async function load() {
    if (!active || !permitted()) return
    const token = ++request, identity = `${auth.userId}:${auth.profileId}`, snapshot = JSON.stringify(body())
    loading.value = true; error.value = ''
    try {
      const result = await query(body())
      if (token !== request || !active || identity !== `${auth.userId}:${auth.profileId}` || snapshot !== JSON.stringify(body()) || !permitted()) return
      rows.value = result.items as typeof rows.value; total.value = result.total
      options.value = result.options; capabilities.value = result.capabilities
    } catch (cause) { if (token === request && active && identity === `${auth.userId}:${auth.profileId}` && snapshot === JSON.stringify(body()) && permitted()) { rows.value = []; total.value = 0; error.value = cause instanceof Error ? cause.message : 'Не удалось загрузить данные.' } }
    finally { if (token === request) loading.value = false }
  }
  function schedule(delay = 0) { request++; clearTimeout(timer); timer = setTimeout(() => { void load() }, delay) }
  function updateFilter(key: 'programs' | 'courses' | 'groups', value: (string | number)[] | null) {
    if (key === 'courses') filters.courses = value === null ? null : value.map(String)
    else filters[key] = value === null ? null : value.map(Number)
    if (key === 'programs') { filters.courses = null; filters.groups = null }
    if (key === 'courses') filters.groups = null
    page.value = 1
  }
  function onSort(key: string) { if (!allowedSorts.includes(key)) return; if (sort.value === key) order.value = order.value === 'asc' ? 'desc' : 'asc'; else { sort.value = key; order.value = 'asc' }; page.value = 1 }
  watch(() => JSON.stringify([filters.programs, filters.courses, filters.groups, filters.academicYear, scope.value, sort.value, order.value, pageSize.value]), () => { page.value = 1; schedule() })
  watch(() => filters.search, () => { page.value = 1; schedule(250) })
  watch(page, () => schedule())
  watch([sort, order, page, pageSize, () => filters.search], () => {
    if (route.name !== ownerRoute) return
    void router.replace({ query: { ...route.query, sort: sort.value, dir: order.value, page: String(page.value), size: String(pageSize.value), q: filters.search || undefined } }).catch(() => {})
  })
  watch(() => [auth.userId, auth.profileId], () => { rows.value = []; total.value = 0; options.value = { programs: [], courses: [], groups: [], academic_years: [] }; capabilities.value = { can_view_all_students: false, can_view_all_groups: false }; filters.search = ''; filters.programs = null; filters.courses = null; filters.groups = null; page.value = 1; schedule() }, { flush: 'sync' })
  watch(() => filters.academicYear, () => { if (work) { filters.programs = null; filters.courses = null; filters.groups = null; page.value = 1 } }, { flush: 'sync' })
  watch(scope, () => { filters.programs = null; filters.courses = null; filters.groups = null; page.value = 1 }, { flush: 'sync' })
  watch(permitted, allowed => { if (!allowed) { request++; clearTimeout(timer); loading.value = false; error.value = ''; rows.value = []; total.value = 0; options.value = { programs: [], courses: [], groups: [], academic_years: [] }; capabilities.value = { can_view_all_students: false, can_view_all_groups: false } } else schedule() })
  onDeactivated(() => { active = false; request++; clearTimeout(timer); loading.value = false })
  onActivated(() => { if (!active) { active = true; schedule() } })
  onBeforeUnmount(() => { active = false; request++; clearTimeout(timer) })
  schedule()
  return { scope, filters, rows, total, page, pageSize, sort, order, options, capabilities, loading, error, load, updateFilter, onSort }
}
