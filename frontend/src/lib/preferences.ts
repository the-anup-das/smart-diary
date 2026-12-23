export type Preferences = Record<string, unknown>
export type PreferenceChange = { set: Preferences; unset: string[] }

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

export const sameValue = (a: unknown, b: unknown) => canonical(a) === canonical(b)

/** The top-level preferences the browser changed or removed. */
export function diffPreferences(
  before: Record<string, unknown>,
  after: Record<string, unknown>,
): PreferenceChange {
  const set = Object.fromEntries(
    Object.entries(after).filter(
      ([key, value]) => !isServerOwned(key) && value !== undefined && !sameValue(value, before[key]),
    ),
  )
  const unset = Object.keys(before).filter((key) => !isServerOwned(key) && after[key] === undefined)
  return { set, unset }
}

const send = (change: { set?: Preferences; unset?: string[] }, fetchImpl: typeof fetch) =>
  fetchImpl("/api/users/me/preferences", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ set: change.set ?? {}, unset: change.unset ?? [] }),
    // After it nobody knows whether the server took the change.
    signal: AbortSignal.timeout?.(20_000),
  })

/** Returns true when the server accepted the change. */
export async function patchPreferences(
  change: { set?: Record<string, unknown>; unset?: string[] },
  fetchImpl: typeof fetch = fetch,
): Promise<boolean> {
  try {
    return (await send(change, fetchImpl)).ok
  } catch {
    return false
  }
}

/**
 * Saves a change and returns all preferences as the server has them now. "refused" when it took nothing of the change,
 * "lost" when that is not known: no answer, or one that does not say.
 */
export async function savePreferences(
  change: PreferenceChange,
  fetchImpl: typeof fetch = fetch,
): Promise<{ outcome: "saved"; preferences: Preferences } | { outcome: "refused" | "lost" }> {
  try {
    const res = await send(change, fetchImpl)
    const body = await res.json()
    if (res.ok && body?.preferences) return { outcome: "saved", preferences: body.preferences }
    return { outcome: res.status >= 400 && res.status < 500 && body?.detail ? "refused" : "lost" }
  } catch {
    return { outcome: "lost" }
  }
}
