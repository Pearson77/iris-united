import { defineStore } from 'pinia'
import { ref, type Ref } from 'vue'
import {
  createSubdivision,
  fetchSubdivisions,
  updateSubdivision,
  type Subdivision,
  type SubdivisionPayload,
} from '@/api/subdivisions'
import {
  createDirection,
  fetchDirections,
  updateDirection,
  type Direction,
  type DirectionPayload,
} from '@/api/directions'
import {
  createStudyGroup,
  fetchStudyGroups,
  updateStudyGroup,
  type StudyGroup,
  type StudyGroupPayload,
} from '@/api/studyGroups'
import { fetchProfiles, type Profile } from '@/api/profiles'
import { fetchDirectionProfiles, type DirectionProfile } from '@/api/directionProfiles'

// A tiny cached loader: dedupes in-flight requests and caches until `force`.
function makeLoader<T>(fetcher: () => Promise<{ items: T[] }>) {
  const items = ref<T[]>([]) as Ref<T[]>
  const loaded = ref(false)
  const loading = ref(false)
  let promise: Promise<void> | null = null

  async function ensure(force = false) {
    if (promise && !force) return promise
    if (loaded.value && !force) return
    const p = (async () => {
      loading.value = true
      try {
        items.value = (await fetcher()).items
        loaded.value = true
      } finally {
        loading.value = false
      }
    })()
    promise = p
    try {
      await p
    } finally {
      if (promise === p) promise = null
    }
  }

  return { items, loaded, loading, ensure }
}

export const useStructureStore = defineStore('structure', () => {
  const subs = makeLoader<Subdivision>(fetchSubdivisions)
  const dirs = makeLoader<Direction>(() => fetchDirections())
  const directionProfiles = makeLoader<DirectionProfile>(fetchDirectionProfiles)
  const groups = makeLoader<StudyGroup>(() => fetchStudyGroups())
  const curators = makeLoader<Profile>(() => fetchProfiles({ role: 'curator' }))
  // Кураторы-студенты — отдельный справочник: в поле «Куратор» их предлагать
  // нельзя, у них своё поле и своя роль.
  const studentCurators = makeLoader<Profile>(() =>
    fetchProfiles({ role: 'student_curator' }),
  )

  // -- subdivisions --
  async function saveSubdivision(id: number | null, payload: SubdivisionPayload) {
    if (id !== null) await updateSubdivision(id, payload)
    else await createSubdivision(payload)
    await subs.ensure(true)
    if (dirs.loaded.value) await dirs.ensure(true)
  }

  // -- directions --
  async function saveDirection(id: number | null, payload: DirectionPayload | Partial<DirectionPayload>) {
    if (id !== null) await updateDirection(id, payload)
    else await createDirection(payload as DirectionPayload)
    await dirs.ensure(true)
    if (groups.loaded.value) await groups.ensure(true)
  }

  // -- study groups --
  async function saveStudyGroup(id: number | null, payload: StudyGroupPayload | Partial<StudyGroupPayload>) {
    if (id !== null) await updateStudyGroup(id, payload)
    else await createStudyGroup(payload as StudyGroupPayload)
    await groups.ensure(true)
  }

  return {
    subdivisions: subs.items,
    hasLoadedSubdivisions: subs.loaded,
    subdivisionsLoading: subs.loading,
    ensureSubdivisionsLoaded: subs.ensure,
    saveSubdivision,

    directions: dirs.items,
    hasLoadedDirections: dirs.loaded,
    directionsLoading: dirs.loading,
    ensureDirectionsLoaded: dirs.ensure,
    saveDirection,

    directionProfiles: directionProfiles.items,
    hasLoadedDirectionProfiles: directionProfiles.loaded,
    directionProfilesLoading: directionProfiles.loading,
    ensureDirectionProfilesLoaded: directionProfiles.ensure,

    studyGroups: groups.items,
    hasLoadedStudyGroups: groups.loaded,
    studyGroupsLoading: groups.loading,
    ensureStudyGroupsLoaded: groups.ensure,
    saveStudyGroup,

    curators: curators.items,
    hasLoadedCurators: curators.loaded,
    curatorsLoading: curators.loading,
    ensureCuratorsLoaded: curators.ensure,

    studentCurators: studentCurators.items,
    hasLoadedStudentCurators: studentCurators.loaded,
    studentCuratorsLoading: studentCurators.loading,
    ensureStudentCuratorsLoaded: studentCurators.ensure,
  }
})
