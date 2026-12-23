import { afterEach, describe, expect, it } from "vitest"
import { forgetUser, identifyUser, rememberedUser } from "./currentUser"

function memoryStore({ full = false } = {}) {
  const map = new Map<string, string>()
  return {
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => {
      if (full) throw new Error("QuotaExceededError")
      map.set(key, value)
    },
    removeItem: (key: string) => void map.delete(key),
  }
}

const answer = (status: number, body: unknown) =>
  (async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch
const down = (async () => {
  throw new TypeError("fetch failed")
}) as unknown as typeof fetch

afterEach(() => forgetUser(memoryStore()))

describe("identifyUser", () => {
  it("remembers who is signed in for when the server cannot be reached", async () => {
    const store = memoryStore()
    expect(await identifyUser(down, store)).toBeNull()
    expect(await identifyUser(answer(200, { id: "A" }), store)).toBe("A")
    expect(await identifyUser(down, store)).toBe("A")
    expect(await identifyUser(answer(502, {}), store)).toBe("A")
    expect(await identifyUser(answer(200, { id: "B" }), store)).toBe("B")
    expect(rememberedUser(store)).toBe("B")
  })

  it("knows nobody from a sign-in until the server says who it is", async () => {
    const store = memoryStore()
    await identifyUser(answer(200, { id: "A" }), store)
    forgetUser(store)
    expect(await identifyUser(down, store)).toBeNull()
  })

  it("still tells people apart when nothing can be stored", async () => {
    const store = memoryStore({ full: true })
    expect(await identifyUser(answer(200, { id: "A" }), store)).toBe("A")
    expect(await identifyUser(answer(200, { id: "B" }), store)).toBe("B")
  })
})
