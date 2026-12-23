export type SaveResult =
  | { status: "saved"; id: string; version: number }
  | { status: "conflict"; id: string; version: number; content: string }
  | { status: "unauthorized" }
  | { status: "failed"; reason: string }

/** Saves a day's entry. Never throws: every outcome is a SaveResult. */
export async function saveEntry(
  input: { content: string; day: string; baseVersion: number | null },
  fetchImpl: typeof fetch = fetch,
): Promise<SaveResult> {
  let res: Response
  try {
    res = await fetchImpl("/api/entries", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: input.content, date: input.day, base_version: input.baseVersion }),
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
  return { status: "failed", reason: `http_${res.status}` }
}
