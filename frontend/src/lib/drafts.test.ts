import { afterEach, describe, expect, it, vi } from "vitest"
import { adoptUnownedDrafts, draftsOf, putDraft, readDrafts, removeDraft } from "./drafts"

function mapStore(initial: Record<string, string> = {}) {
  const map = new Map(Object.entries(initial))
  return {
    map,
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => void map.set(key, value),
    removeItem: (key: string) => void map.delete(key),
  }
}

/** A store that reads but refuses every write, like a full quota. */
function fullStore(initial: Record<string, string> = {}) {
  return {
    ...mapStore(initial),
    setItem: () => {
      throw new Error("QuotaExceededError")
    },
  }
}

const draft = (content: string) => ({ content, baseVersion: 2, savedAt: 1000 })

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe("drafts", () => {
  it("round-trips a draft per day", () => {
    const store = mapStore()
    expect(putDraft("2026-12-22", draft("<p>a</p>"), store)).toBe(true)
    expect(putDraft("2026-12-23", draft("<p>b</p>"), store)).toBe(true)
    expect(readDrafts(store)).toEqual({ "2026-12-22": draft("<p>a</p>"), "2026-12-23": draft("<p>b</p>") })
  })

  it("migrates the legacy single draft and the string-valued queue", () => {
    // 00:30 local on the 24th is still the 23rd in UTC.
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 11, 24, 0, 30))
    const store = mapStore({
      offline_draft: "<p>single</p>",
      offline_drafts: JSON.stringify({ "2026-12-20": "<p>queued</p>" }),
    })
    const expected = {
      "2026-12-20": { content: "<p>queued</p>", baseVersion: null, savedAt: Date.now() },
      "2026-12-24": { content: "<p>single</p>", baseVersion: null, savedAt: Date.now() },
    }
    expect(readDrafts(store)).toEqual(expected)
    expect(store.map.has("offline_draft")).toBe(false)
    expect(JSON.parse(store.map.get("offline_drafts")!)).toEqual(expected)
  })

  it("keeps both texts when today is already queued, queued text first", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 11, 24, 9, 0))
    const store = mapStore({
      offline_draft: "<p>single</p>",
      offline_drafts: JSON.stringify({ "2026-12-24": draft("<p>queued</p>") }),
    })
    expect(readDrafts(store)["2026-12-24"]).toEqual({
      content: "<p>queued</p><hr><p>single</p>",
      baseVersion: 2,
      savedAt: 1000,
    })
    // Reading again must not append the legacy text a second time.
    expect(readDrafts(store)["2026-12-24"].content).toBe("<p>queued</p><hr><p>single</p>")
  })

  it("keeps the legacy draft where it is when the migration cannot be stored", () => {
    const store = fullStore({ offline_draft: "<p>single</p>" })
    expect(Object.values(readDrafts(store)).map((d) => d.content)).toEqual(["<p>single</p>"])
    expect(store.map.get("offline_draft")).toBe("<p>single</p>")
  })

  it("returns an empty queue when the stored value is not valid JSON", () => {
    expect(readDrafts(mapStore({ offline_drafts: "{oops" }))).toEqual({})
    expect(readDrafts(mapStore({ offline_drafts: "null" }))).toEqual({})
    expect(readDrafts(mapStore({ offline_drafts: '["a"]' }))).toEqual({})
  })

  it("still reads the legacy draft when the queue is not valid JSON", () => {
    const store = mapStore({ offline_drafts: "{oops", offline_draft: "<p>single</p>" })
    expect(Object.values(readDrafts(store)).map((d) => d.content)).toEqual(["<p>single</p>"])
  })

  it("removing the last draft clears the stored key", () => {
    const store = mapStore()
    putDraft("2026-12-22", draft("<p>a</p>"), store)
    putDraft("2026-12-23", draft("<p>b</p>"), store)
    removeDraft("2026-12-22", store)
    expect(Object.keys(readDrafts(store))).toEqual(["2026-12-23"])
    removeDraft("2026-12-23", store)
    expect(store.map.has("offline_drafts")).toBe(false)
  })

  it("reports a refused write instead of throwing", () => {
    const store = fullStore({
      offline_drafts: JSON.stringify({ "2026-12-22": draft("<p>a</p>"), "2026-12-23": draft("<p>b</p>") }),
    })
    expect(putDraft("2026-12-24", draft("<p>c</p>"), store)).toBe(false)
    expect(() => removeDraft("2026-12-22", store)).not.toThrow()
  })

  it("returns an empty queue without a browser", () => {
    expect(readDrafts()).toEqual({})
    expect(putDraft("2026-12-24", draft("<p>a</p>"))).toBe(false)
    expect(() => removeDraft("2026-12-24")).not.toThrow()
  })

  it("does not throw when the browser blocks access to storage", () => {
    vi.stubGlobal("localStorage", {
      getItem: () => {
        throw new Error("SecurityError")
      },
    })
    expect(readDrafts()).toEqual({})
    expect(putDraft("2026-12-24", draft("<p>a</p>"))).toBe(false)
  })

  it("leaves an unread legacy draft alone when storing a draft", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 11, 24, 9, 0))
    const store = mapStore({ offline_draft: "<p>single</p>" })
    expect(putDraft("2026-12-24", draft("<p>new</p>"), store)).toBe(true)
    expect(store.map.get("offline_draft")).toBe("<p>single</p>")
    expect(readDrafts(store)["2026-12-24"].content).toBe("<p>new</p><hr><p>single</p>")
  })

  it("leaves an unread legacy draft alone when removing a draft", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 11, 24, 9, 0))
    const store = mapStore({
      offline_draft: "<p>single</p>",
      offline_drafts: JSON.stringify({ "2026-12-20": "<p>old</p>", "2026-12-24": draft("<p>queued</p>") }),
    })
    removeDraft("2026-12-24", store)
    expect(store.map.get("offline_draft")).toBe("<p>single</p>")
    const drafts = readDrafts(store)
    expect(drafts["2026-12-24"].content).toBe("<p>single</p>")
    expect(drafts["2026-12-20"].content).toBe("<p>old</p>")
  })
})

describe("a draft with the texts it grew from", () => {
  it("falls back to the text alone when the rest does not fit", () => {
    const store = mapStore()
    const small = { ...store, setItem: (key: string, value: string) => {
      if (value.length > 100) throw new Error("QuotaExceededError")
      store.setItem(key, value)
    } }
    expect(putDraft("2026-12-24", { ...draft("<p>a</p>"), base: "x".repeat(90), pending: ["y".repeat(90)] }, small)).toBe(true)
    expect(readDrafts(store)["2026-12-24"]).toEqual(draft("<p>a</p>"))
  })

  it("is removed only while it holds the text that was read", () => {
    const store = mapStore()
    putDraft("2026-12-24", draft("<p>newer</p>"), store)
    removeDraft("2026-12-24", store, "<p>read before</p>")
    expect(readDrafts(store)["2026-12-24"].content).toBe("<p>newer</p>")
    removeDraft("2026-12-24", store, "<p>newer</p>")
    expect(readDrafts(store)).toEqual({})
  })
})

describe("drafts and their owner", () => {
  const of = (id: string | null, store: ReturnType<typeof mapStore>) => draftsOf(() => id, store)

  it("keeps each person's drafts apart", () => {
    const store = mapStore()
    putDraft("2026-12-24", draft("<p>a</p>"), of("A", store))
    expect(readDrafts(of("B", store))).toEqual({})
    expect(readDrafts(of("A", store))["2026-12-24"].content).toBe("<p>a</p>")
    expect([...store.map.keys()]).toEqual(["offline_drafts:A"])
  })

  it("gives drafts without an owner to the next person, once", () => {
    const store = mapStore({
      offline_draft: "<p>single</p>",
      offline_drafts: JSON.stringify({ "2026-12-20": "<p>queued</p>" }),
    })
    adoptUnownedDrafts("A", store)
    adoptUnownedDrafts("B", store)
    expect(Object.values(readDrafts(of("A", store))).map((d) => d.content)).toEqual(["<p>queued</p>", "<p>single</p>"])
    expect(readDrafts(of("B", store))).toEqual({})
    expect([...store.map.keys()]).toEqual(["offline_drafts:A"])
  })

  it("forgets what they were written on, which may be someone else's entry", () => {
    const store = mapStore()
    putDraft("2026-12-20", { ...draft("<p>b</p>"), base: "<p>b's day</p>", pending: ["<p>b?</p>"] }, store)
    adoptUnownedDrafts("A", store)
    expect(readDrafts(of("A", store))["2026-12-20"]).toEqual({ content: "<p>b</p>", baseVersion: null, savedAt: 1000 })
  })

  it("combines them with a draft the person already has for the day", () => {
    const store = mapStore({ offline_drafts: JSON.stringify({ "2026-12-20": "<p>old</p>" }) })
    putDraft("2026-12-20", draft("<p>own</p>"), of("A", store))
    adoptUnownedDrafts("A", store)
    expect(readDrafts(of("A", store))["2026-12-20"]).toEqual(draft("<p>old</p><hr><p>own</p>"))
  })

  it("leaves them where they are when they cannot be stored", () => {
    const store = fullStore({ offline_drafts: JSON.stringify({ "2026-12-20": "<p>old</p>" }) })
    adoptUnownedDrafts("A", store)
    expect(store.map.has("offline_drafts")).toBe(true)
  })
})
