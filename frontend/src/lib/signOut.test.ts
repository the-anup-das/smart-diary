import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { isSignedOut, rememberedUser, rememberUser } from "./currentUser"
import { signOut } from "./signOut"

const memoryStore = () => {
  const map = new Map<string, string>()
  return {
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => void map.set(key, value),
    removeItem: (key: string) => void map.delete(key),
  }
}

describe("signOut", () => {
  let store: ReturnType<typeof memoryStore>
  let steps: string[]

  beforeEach(async () => {
    store = memoryStore()
    await rememberUser("A", store)
    steps = []
    vi.stubGlobal("caches", { delete: async (name: string) => (steps.push(`cleared ${name}`), true) })
  })
  afterEach(async () => {
    vi.unstubAllGlobals()
    await rememberUser(null, memoryStore())
  })

  function press({ everywhere = false, unsaved = false, agrees = true, status = 200 as number | null } = {}) {
    return signOut({
      everywhere,
      store,
      leave: () => void steps.push(`left, known: ${rememberedUser(store)}`),
      sendUnsaved: async () => (steps.push("sent"), unsaved),
      confirm: () => (steps.push("asked"), agrees),
      fetchImpl: (async (url: string, init: RequestInit) => {
        steps.push(`${init.method} ${url}, known: ${rememberedUser(store)}`)
        if (status === null) throw new TypeError("fetch failed")
        return new Response("{}", { status })
      }) as unknown as typeof fetch,
    })
  }

  it("sends what is unsaved, ends the session, forgets the person and then leaves", async () => {
    expect(await press()).toBe("signed_out")
    expect(steps).toEqual(["sent", "POST /api/auth/logout, known: A", "cleared api-cache", "left, known: null"])
    expect(isSignedOut(store)).toBe(true)
  })

  it("ends every session when asked to", async () => {
    expect(await press({ everywhere: true })).toBe("signed_out")
    expect(steps).toContain("POST /api/auth/logout-all, known: A")
  })

  it("asks only when something is still unsaved, and does nothing without a yes", async () => {
    expect(await press({ unsaved: true, agrees: false })).toBe("cancelled")
    expect(steps).toEqual(["sent", "asked"])
    expect(rememberedUser(store)).toBe("A")
    expect(await press({ unsaved: true })).toBe("signed_out")
  })

  it.each([
    [null, "unreachable"],
    [502, "failed"],
    [401, "session_ended"],
  ] as const)("changes nothing on this device when the server answers %s", async (status, outcome) => {
    expect(await press({ everywhere: true, status })).toBe(outcome)
    expect(rememberedUser(store)).toBe("A")
    expect(steps.at(-1)).toMatch(/^POST/)
  })
})
