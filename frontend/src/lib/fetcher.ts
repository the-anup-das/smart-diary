import { dropFreshCopies } from "./offlineCache"

/** For useSWR. `fetchImpl`: see sendAs. */
export const fetcherWith = (fetchImpl: typeof fetch) => async (url: string) => {
  const res = await fetchImpl(url)
  if (!res.ok) {
    const error = new Error('An error occurred while fetching the data.')
    // Attach extra info to the error object.
    const info = await res.json().catch(() => ({}))
    ;(error as any).info = info
    ;(error as any).status = res.status
    throw error
  }
  return res.json()
}

let asked = 0
let clearing: ReturnType<typeof setTimeout> | undefined

/** Not at once: the old service worker stores an answer only after it has passed it on. */
function clearLater() {
  if (!globalThis.caches) return
  clearTimeout(clearing)
  clearing = setTimeout(dropFreshCopies, 2_000)
}

/**
 * The server's answer of this moment, or null without one. The address is a new one each time: a service worker from
 * before an update answers a slow request from its own copy, which it finds by the address. The copies it makes of
 * these answers are deleted again, because it keeps only so many and would give up pages kept for reading offline.
 */
export async function fetchFresh<T>(url: string, fetchImpl: typeof fetch): Promise<T | null> {
  try {
    const res = await fetchImpl(`${url}${url.includes("?") ? "&" : "?"}fresh=${Date.now()}-${++asked}`, { cache: "no-store", signal: AbortSignal.timeout?.(10_000) })
    return res.ok ? await res.json() : null
  } catch {
    return null
  } finally {
    clearLater()
  }
}
