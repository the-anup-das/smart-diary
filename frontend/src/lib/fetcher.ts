export const fetcher = async (url: string) => {
  const res = await fetch(url)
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

/** The server's answer of this moment, or null without one. */
export async function fetchFresh<T>(url: string, fetchImpl: typeof fetch = fetch): Promise<T | null> {
  try {
    const res = await fetchImpl(url, { cache: "no-store", signal: AbortSignal.timeout?.(10_000) })
    return res.ok ? await res.json() : null
  } catch {
    return null
  }
}
