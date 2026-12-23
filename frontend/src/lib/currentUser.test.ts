import { afterEach, describe, expect, it, vi } from "vitest"
import { deletedUser, forgetUser, identifyUser, isSignedOut, rememberedUser, rememberUser } from "./currentUser"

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

describe("a session that is over", () => {
  it("is known from the server's 401, and everything kept for the person is deleted", async () => {
    const deleted: string[] = []
    vi.stubGlobal("caches", { delete: async (name: string) => (deleted.push(name), true) })
    const store = memoryStore()
    await rememberUser("A", store)
    deleted.length = 0
    expect(await identifyUser(answer(401, { detail: "Unauthorized" }), store)).toBeNull()
    expect(isSignedOut(store)).toBe(true)
    expect(deleted).toEqual(["api-cache"])
    vi.unstubAllGlobals()
  })

  it.each([["cannot be reached", down], ["fails", answer(500, {})], ["is starting", answer(502, {})], ["answers nonsense", answer(200, "hello")]])(
    "is not taken from a server that %s",
    async (_, fetchImpl) => {
      const store = memoryStore()
      expect([await identifyUser(fetchImpl, store), isSignedOut(store)]).toEqual([null, false])
      await rememberUser("A", store)
      expect([await identifyUser(fetchImpl, store), isSignedOut(store)]).toEqual(["A", false])
    },
  )

  it("is not taken from an answer that is older than a sign-in", async () => {
    const store = memoryStore()
    await rememberUser("A", store)
    const slow = (async () => {
      await rememberUser("A", store)
      return new Response("{}", { status: 401 })
    }) as unknown as typeof fetch
    expect(await identifyUser(slow, store)).toBe("A")
  })

  it("ends with the next sign-in, also where nothing can be stored", async () => {
    for (const store of [memoryStore(), memoryStore({ full: true })]) {
      await forgetUser(store)
      expect(isSignedOut(store)).toBe(true)
      expect(await identifyUser(down, store)).toBeNull()
      expect(isSignedOut(store)).toBe(true)
      await identifyUser(answer(200, { id: "B" }), store)
      expect([rememberedUser(store), isSignedOut(store)]).toEqual(["B", false])
    }
  })

  it("names the account that was deleted, for the other tabs", async () => {
    const store = memoryStore()
    await rememberUser("A", store)
    await forgetUser(store, "A")
    expect(deletedUser(store)).toBe("A")
    await identifyUser(answer(401, {}), store) // another tab asks as well
    expect(deletedUser(store)).toBe("A")
    await rememberUser("B", store)
    expect(deletedUser(store)).toBeNull()
    await forgetUser(store)
    expect(deletedUser(store)).toBeNull()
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
