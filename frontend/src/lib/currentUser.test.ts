import { afterEach, describe, expect, it, vi } from "vitest"
import { identifyUser, rememberedUser, rememberUser } from "./currentUser"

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

afterEach(() => rememberUser(null, memoryStore()))

describe("pages kept for reading offline", () => {
  it("are deleted when someone else is signed in, and only then", async () => {
    const deleted: string[] = []
    vi.stubGlobal("caches", { delete: async (name: string) => (deleted.push(name), true) })
    const store = memoryStore()
    await rememberUser("A", store)
    expect(deleted).toEqual(["api-cache"])
    await rememberUser("A", store)
    await identifyUser(answer(200, { id: "A" }), store)
    expect(deleted).toHaveLength(1)
    await identifyUser(answer(200, { id: "B" }), store)
    expect(deleted).toHaveLength(2)
    await rememberUser(null, store)
    await rememberUser("A", store)
    expect(deleted).toHaveLength(3)
    vi.unstubAllGlobals()
  })
})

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

  it("takes the person a sign-in names before the server is asked again", async () => {
    const store = memoryStore()
    await identifyUser(answer(200, { id: "A" }), store)
    rememberUser("B", store)
    expect(await identifyUser(down, store)).toBe("B")
    rememberUser(null, store)
    expect(await identifyUser(down, store)).toBeNull()
  })

  it("ignores an answer from before someone else signed in", async () => {
    const store = memoryStore()
    rememberUser("A", store)
    const slow = (async () => {
      rememberUser("B", store)
      return new Response(JSON.stringify({ id: "A" }))
    }) as unknown as typeof fetch
    expect(await identifyUser(slow, store)).toBe("B")
    const slower = (async () => {
      rememberUser("A", store)
      rememberUser("B", store)
      return new Response(JSON.stringify({ id: "A" }))
    }) as unknown as typeof fetch
    expect(await identifyUser(slower, store)).toBe("B")
  })

  it("still tells people apart when nothing can be stored", async () => {
    const store = memoryStore({ full: true })
    expect(await identifyUser(answer(200, { id: "A" }), store)).toBe("A")
    expect(await identifyUser(answer(200, { id: "B" }), store)).toBe("B")
  })
})
