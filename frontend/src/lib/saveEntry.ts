export type SaveResult =
  | { status: "saved"; id: string; version: number }
  | { status: "conflict"; id: string; version: number; content: string }
  | { status: "unauthorized" }
  | { status: "failed"; reason: string }

/**
 * `userId`: whose text it is. The server refuses it when someone else has signed in since.
 * `leaving`: the page may be gone before the answer comes.
 */
export type SaveInput = { content: string; day: string; baseVersion: number | null; userId?: string | null; leaving?: boolean }

// Servers from before entries had versions replace a day without asking. They do not have this address.
const ADDRESS = "/api/entries/versioned"

// Browsers refuse to finish a request with more than 64 KB for a page that is gone.
const MAX_KEPT_ALIVE_BYTES = 60_000

/** Saves a day's entry. Never throws: every outcome is a SaveResult. */
export async function saveEntry(
  input: SaveInput,
  fetchImpl: typeof fetch = fetch,
): Promise<SaveResult> {
  const sent = JSON.stringify({ content: input.content, date: input.day, base_version: input.baseVersion,
    user_id: input.userId ?? undefined })
  const keepalive = !!input.leaving && new TextEncoder().encode(sent).length <= MAX_KEPT_ALIVE_BYTES
  let res: Response
  try {
    res = await fetchImpl(ADDRESS, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: sent,
      keepalive,
      // Saves wait for each other, so one that hangs would hold back all the later ones.
      signal: AbortSignal.timeout?.(20_000),
    })
  } catch {
    return { status: "failed", reason: "network" }
  }

  if (res.status === 401) return { status: "unauthorized" }
  if (res.status === 404 || res.status === 405) return { status: "failed", reason: "outdated_server" }

  // A proxy or a crashed server may answer with something that is not JSON.
  const body = await res.json().catch(() => null)

  if (res.ok) {
    if (typeof body?.id === "string" && typeof body.version === "number") {
      return { status: "saved", id: body.id, version: body.version }
    }
    return { status: "failed", reason: "bad_response" }
  }

  const detail = body?.detail
  if (
    res.status === 409 &&
    detail?.code === "stale_entry" &&
    typeof detail.id === "string" &&
    typeof detail.version === "number" &&
    typeof detail.content === "string"
  ) {
    return { status: "conflict", id: detail.id, version: detail.version, content: detail.content }
  }
  if (res.status === 422 && /too long/i.test(String(detail))) return { status: "failed", reason: "too_long" }
  return { status: "failed", reason: `http_${res.status}` }
}
