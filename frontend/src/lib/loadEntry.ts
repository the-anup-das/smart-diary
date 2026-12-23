export type LoadResult =
  | { status: "loaded"; id: string | null; version: number; content: string }
  | { status: "unauthorized" }
  | { status: "failed" }

/** Loads a day's entry. Never throws, and never reports an unreadable answer as an empty day. */
export async function loadEntry(day: string, fetchImpl: typeof fetch = fetch): Promise<LoadResult> {
  try {
    const res = await fetchImpl(`/api/entries/by-date?date=${day}`, {
      cache: "no-store",
      // The page cannot be written on until this ends, so a hung server must not hold it.
      signal: AbortSignal.timeout?.(10_000),
    })
    if (res.status === 401) return { status: "unauthorized" }
    const body = await res.json()
    if (!res.ok || typeof body?.content !== "string" || typeof body.version !== "number") return { status: "failed" }
    return { status: "loaded", id: body.id ?? null, version: body.version, content: body.content }
  } catch {
    return { status: "failed" }
  }
}
