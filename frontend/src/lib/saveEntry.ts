export type SaveResult =
  | { status: "saved"; id: string; version: number }
  | { status: "conflict"; id: string; version: number; content: string }
  | { status: "unauthorized" }
  | { status: "failed"; reason: string }

/** `userId`: whose text it is. The server refuses it when someone else has signed in since. */
export type SaveInput = { content: string; day: string; baseVersion: number | null; userId?: string | null }

/** Saves a day's entry. Never throws: every outcome is a SaveResult. */
export async function saveEntry(
  input: SaveInput,
  fetchImpl: typeof fetch = fetch,
): Promise<SaveResult> {
  let res: Response
  try {
    res = await fetchImpl("/api/entries", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: input.content, date: input.day, base_version: input.baseVersion,
        user_id: input.userId ?? undefined }),
      // Saves wait for each other, so one that hangs would hold back all the later ones.
      signal: AbortSignal.timeout?.(20_000),
    })
  } catch {
    return { status: "failed", reason: "network" }
  }

  if (res.status === 401) return { status: "unauthorized" }

  // A proxy or a crashed server may answer with something that is not JSON.
  const body = await res.json().catch(() => null)

  if (res.ok) {
    if (typeof body?.id === "string" && typeof body.version === "number") {
      return { status: "saved", id: body.id, version: body.version }
    }
    // Servers from before entries had versions answer like this, and have replaced the day.
    return { status: "failed", reason: typeof body?.id === "string" ? "outdated_server" : "bad_response" }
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
