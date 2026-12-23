// Written by the server, so a copy held by the browser may be out of date.
const SERVER_KEYS = ["arrival_moods", "mind_guide", "weekly_review_cache"]
const SERVER_PREFIXES = ["energy_micro_actions_", "daily_intentions_"]

const isServerOwned = (key: string) =>
  SERVER_KEYS.includes(key) || SERVER_PREFIXES.some((prefix) => key.startsWith(prefix))

/** JSON with object keys sorted, so that key order does not count as a change. */
const canonical = (value: unknown) =>
  JSON.stringify(value, (_key, v) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1)))
      : v,
  )

/** The top-level preferences the browser changed or removed. */
export function diffPreferences(
  before: Record<string, unknown>,
  after: Record<string, unknown>,
): { set: Record<string, unknown>; unset: string[] } {
  const set = Object.fromEntries(
    Object.entries(after).filter(
      ([key, value]) => !isServerOwned(key) && value !== undefined && canonical(value) !== canonical(before[key]),
    ),
  )
  const unset = Object.keys(before).filter((key) => !isServerOwned(key) && after[key] === undefined)
  return { set, unset }
}

/**
 * What this page knows of the saved preferences after a save that failed but may have taken effect: the server's
 * values for the keys it sent. The other keys stay, so that a later save does not undo what another page wrote.
 */
export function withServerValues(
  known: Record<string, unknown>,
  change: { set: Record<string, unknown>; unset: string[] },
  server: Record<string, unknown>,
): Record<string, unknown> {
  const next = { ...known }
  for (const key of [...Object.keys(change.set), ...change.unset]) {
    if (key in server) next[key] = server[key]
    else delete next[key]
  }
  return next
}

/** Returns true when the server accepted the change. */
export async function patchPreferences(
  change: { set?: Record<string, unknown>; unset?: string[] },
  fetchImpl: typeof fetch = fetch,
): Promise<boolean> {
  try {
    const res = await fetchImpl("/api/users/me/preferences", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ set: change.set ?? {}, unset: change.unset ?? [] }),
    })
    return res.ok
  } catch {
    return false
  }
}
