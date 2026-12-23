import { describe, expect, it } from "vitest"
import { diffPreferences, patchPreferences, withServerValues } from "./preferences"

describe("diffPreferences", () => {
  it("reports only changed and removed keys", () =>
    expect(diffPreferences({ a: 1, b: { x: 1 }, c: 3 }, { a: 1, b: { x: 2 } })).toEqual({
      set: { b: { x: 2 } },
      unset: ["c"],
    }))

  it("reports added keys and treats undefined as removed", () =>
    expect(diffPreferences({ a: 1 }, { a: undefined, b: null })).toEqual({ set: { b: null }, unset: ["a"] }))

  it("ignores the order of keys inside a value", () =>
    expect(diffPreferences({ a: { x: 1, y: [2] } }, { a: { y: [2], x: 1 } })).toEqual({ set: {}, unset: [] }))

  it("never reports server-owned keys", () => {
    const owned = {
      arrival_moods: { d: 1 },
      mind_guide: { d: 1 },
      weekly_review_cache: { d: 1 },
      "energy_micro_actions_2026-12-24": ["a"],
      "daily_intentions_2026-12-24": ["b"],
    }
    const changed = Object.fromEntries(Object.keys(owned).map((key) => [key, "new"]))
    expect(diffPreferences(owned, {})).toEqual({ set: {}, unset: [] })
    expect(diffPreferences({}, owned)).toEqual({ set: {}, unset: [] })
    expect(diffPreferences(owned, changed)).toEqual({ set: {}, unset: [] })
  })
})

describe("withServerValues", () => {
  it("takes the server's values for the keys of a failed save, and only for those", () => {
    const known = { ai_mode: "local", persona: "old", other: 1 }
    const change = diffPreferences(known, { ai_mode: "cloud", other: 1 })
    // The save took effect although it seemed to fail. Meanwhile another page changed `other` and added `added`.
    const now = withServerValues(known, change, { ai_mode: "cloud", other: 2, added: true })
    expect(now).toEqual({ ai_mode: "cloud", other: 1 })
    // Choosing the old value again is a change now, and what the other page wrote is left alone.
    expect(diffPreferences(now, { ai_mode: "local", other: 1 })).toEqual({ set: { ai_mode: "local" }, unset: [] })
  })
})

describe("patchPreferences", () => {
  it("sends the change and reports success", async () => {
    const calls: [string, RequestInit][] = []
    const capture = (async (url: string, init: RequestInit) => {
      calls.push([url, init])
      return new Response(JSON.stringify({ success: true, preferences: {} }))
    }) as unknown as typeof fetch
    expect(await patchPreferences({ set: { a: 1 }, unset: ["c"] }, capture)).toBe(true)
    const [url, init] = calls[0]
    expect(url).toBe("/api/users/me/preferences")
    expect(init.method).toBe("PATCH")
    expect(init.headers).toEqual({ "Content-Type": "application/json" })
    expect(JSON.parse(init.body as string)).toEqual({ set: { a: 1 }, unset: ["c"] })
  })

  it("sends both fields when the change has only one", async () => {
    const bodies: unknown[] = []
    const capture = (async (_url: string, init: RequestInit) => {
      bodies.push(JSON.parse(init.body as string))
      return new Response("{}")
    }) as unknown as typeof fetch
    await patchPreferences({ set: { a: 1 } }, capture)
    await patchPreferences({ unset: ["c"] }, capture)
    expect(bodies).toEqual([
      { set: { a: 1 }, unset: [] },
      { set: {}, unset: ["c"] },
    ])
  })

  it("reports failure for an error response and for a network error", async () => {
    const refused = (async () => new Response("{}", { status: 500 })) as unknown as typeof fetch
    const down = (async () => {
      throw new TypeError("fetch failed")
    }) as unknown as typeof fetch
    expect(await patchPreferences({ set: { a: 1 } }, refused)).toBe(false)
    expect(await patchPreferences({ set: { a: 1 } }, down)).toBe(false)
  })
})
