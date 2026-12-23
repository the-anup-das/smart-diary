import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { forgetUser, rememberUser } from "./currentUser"
import { VOCABULARY_KEY } from "./offlineCache"
import { loadVocabulary } from "./wordCompletion"

describe("loadVocabulary", () => {
  const stored = new Map<string, string>()
  let words: string[]
  let asked: number
  let answer: Promise<void>

  beforeEach(async () => {
    stored.clear()
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => stored.get(key) ?? null, setItem: (key: string, value: string) => void stored.set(key, value), removeItem: (key: string) => void stored.delete(key),
    })
    asked = 0
    answer = Promise.resolve()
    vi.stubGlobal("fetch", async () => {
      asked++
      const body = JSON.stringify({ words: words.map((w) => ({ w, n: 3 })) })
      await answer
      return new Response(body)
    })
    await rememberUser("A")
    words = ["zebrafish"]
  })
  afterEach(async () => {
    await rememberUser(null)
    vi.unstubAllGlobals()
  })

  it("asks once and then uses the words this device kept for the person", async () => {
    expect((await loadVocabulary({ id: "A" }, fetch)).complete("zebr")).toBe("zebrafish")
    expect((await loadVocabulary({ id: "A" }, fetch)).complete("zebr")).toBe("zebrafish")
    expect(asked).toBe(1)
  })

  it("ignores words kept for somebody else, or from before it was noted whose they are", async () => {
    await loadVocabulary({ id: "A" }, fetch)
    words = ["kangaroo"]
    await rememberUser("B")
    for (const kept of [{ ts: Date.now(), user: "A", words: [{ w: "zebrafish", n: 3 }] }, { ts: Date.now(), words: [{ w: "zebrafish", n: 3 }] }]) {
      stored.set(VOCABULARY_KEY, JSON.stringify(kept))
      const index = await loadVocabulary({ id: "B" }, fetch)
      expect([index.complete("zebr"), index.complete("kang")]).toEqual([null, "kangaroo"])
    }
  })

  it.each([
    ["somebody else has signed in", () => rememberUser("B")],
    ["the person has signed out", () => forgetUser()],
  ])("neither keeps nor uses an answer that comes after %s", async (_, change) => {
    let arrive = () => {}
    answer = new Promise((resolve) => (arrive = resolve))
    const loading = loadVocabulary({ id: "A" }, fetch)
    await change()
    arrive()
    expect((await loading).complete("zebr")).toBeNull()
    expect(stored.has(VOCABULARY_KEY)).toBe(false)
  })

  it("keeps nothing while it is not known whose words they are", async () => {
    expect((await loadVocabulary({ id: null }, fetch)).complete("zebr")).toBe("zebrafish")
    expect(stored.has(VOCABULARY_KEY)).toBe(false)
  })
})
