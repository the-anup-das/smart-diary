/** `owner`: whose entry it is. Older servers do not say. */
export type LoadResult =
  | { status: "loaded"; id: string | null; version: number; content: string; owner?: string }
  /** The server is from before entries had versions, so it would replace a day without asking. */
  | { status: "outdated"; id: string | null; content: string; owner?: string }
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
    if (!res.ok || typeof body?.content !== "string") return { status: "failed" }
    const { id = null, content, version } = body
    const owner = typeof body.user_id === "string" ? { owner: body.user_id } : {}
    return typeof version === "number"
      ? { status: "loaded", id, version, content, ...owner }
      : { status: "outdated", id, content, ...owner }
  } catch {
    return { status: "failed" }
  }
}
