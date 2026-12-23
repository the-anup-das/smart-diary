import { afterEach, describe, expect, it, vi } from "vitest"
import { diffPreferences, patchPreferences, savePreferences } from "./preferences"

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

describe("the time limit of a save", () => {
  afterEach(() => vi.restoreAllMocks())

  it("ends it after 20 seconds, as a lost answer", async () => {
    const limit = new AbortController()
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(limit.signal)
    const hanging = ((_url: string, init: RequestInit) =>
      new Promise((_resolve, reject) => init.signal!.addEventListener("abort", () => reject(init.signal!.reason)))) as unknown as typeof fetch
    const saves = [savePreferences({ set: { a: 1 }, unset: [] }, hanging), patchPreferences({ set: { a: 1 } }, hanging)]
    limit.abort()
    expect(await Promise.all(saves)).toEqual([{ outcome: "lost" }, false])
    expect(timeout.mock.calls).toEqual([[20_000], [20_000]])
  })
})

describe("savePreferences", () => {
  const save = (body: string, status = 200) => savePreferences({ set: { a: 1 }, unset: [] }, (async () => new Response(body, { status })) as unknown as typeof fetch)

  it("returns the preferences the server has now", async () =>
    expect(await save('{"success":true,"preferences":{"a":1,"b":2}}')).toEqual({ outcome: "saved", preferences: { a: 1, b: 2 } }))

  it("tells a refusal from an answer that says nothing about the outcome", async () => {
    expect(await save('{"detail":"no"}', 422)).toEqual({ outcome: "refused" })
    for (const [body, status] of [["<html>", 200], ['{"success":true}', 200], ["<html>", 413], ['{"detail":"x"}', 500]] as const) {
      expect(await save(body, status)).toEqual({ outcome: "lost" })
    }
    const down = (async () => {
      throw new TypeError("fetch failed")
    }) as unknown as typeof fetch
    expect(await savePreferences({ set: {}, unset: [] }, down)).toEqual({ outcome: "lost" })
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
