import { readFileSync } from "node:fs"
import { fileURLToPath } from "node:url"
import { afterEach, describe, expect, it, vi } from "vitest"
import { clearOfflineCache, dropFreshCopies, OFFLINE_CACHE, VOCABULARY_KEY } from "./offlineCache"

type UrlPattern = (args: { url: URL; request: { method: string } }) => boolean
type Step = "handlerWillStart" | "cacheWillUpdate" | "cacheDidUpdate"
type Plugin = Record<Step, (event: object) => Promise<unknown>>
type Route = { urlPattern: UrlPattern; options: { plugins: Plugin[] } }

const pwa = vi.hoisted(() => ({ options: undefined as { workboxOptions: { runtimeCaching: Route[] } } | undefined }))

vi.mock("@ducanh2912/next-pwa", () => ({
  default: (options: typeof pwa.options) => {
    pwa.options = options
    return (nextConfig: unknown) => nextConfig
  },
}))

const config = readFileSync(fileURLToPath(new URL("../../next.config.ts", import.meta.url)), "utf8")

/** Whether the service worker keeps a GET of this path. Rebuilt from text, as the worker gets it. */
async function isCached(path: string) {
  await import("../../next.config")
  const source = pwa.options!.workboxOptions.runtimeCaching[0].urlPattern.toString()
  const urlPattern: UrlPattern = new Function(`return (${source})`)()
  return urlPattern({ url: new URL(path, "http://app.test"), request: { method: "GET" } })
}

describe("the offline cache", () => {
  it.each(["/api/entries/by-date", "/api/entries/today", "/api/users/me", "/api/server/settings", "/api/auth/"])(
    "never holds %s, which would be an old copy when the server is slow",
    (path) => {
      expect(config).toContain(`"${path}"`)
    },
  )

  it("never holds the earlier versions of an entry, which a restore changes", async () => {
    expect(await isCached("/api/entries/0f8b2c1e-7a4d/revisions")).toBe(false)
  })

  it.each(["/api/ai/egress", "/api/ai/config", "/api/memory/status"])("never holds %s: an old copy would say the wrong thing about where the diary goes", async (path) => {
    expect(await isCached(path)).toBe(false)
  })

  it("keeps History, so that it can be read offline", async () => {
    expect(await isCached("/api/entries/history?skip=0&limit=50")).toBe(true)
  })
})

describe("an answer that comes after the cache was cleared", () => {
  /** The browser's caches, with text for what a real one holds. */
  function fakeCaches() {
    const all = new Map<string, Map<string, Response>>()
    const open = async (name: string) => {
      const cache = all.get(name) ?? new Map<string, Response>()
      all.set(name, cache)
      return { put: async (key: string, value: Response) => void cache.set(key, value), delete: async (key: string) => cache.delete(key) }
    }
    return {
      all, open,
      delete: async (name: string) => all.delete(name),
      match: async (key: string, { cacheName }: { cacheName: string }) => all.get(cacheName)?.get(key)?.clone(),
    }
  }

  /** One request through the service worker's route for the API, with `during` in the middle of a step. */
  async function request(caches: ReturnType<typeof fakeCaches>, during: { waiting?: () => Promise<void>; writing?: () => Promise<void> } = {}) {
    await import("../../next.config")
    const [plugin] = pwa.options!.workboxOptions.runtimeCaching[0].options.plugins
    // Rebuilt from text, as the worker gets it.
    const run = (step: Step, event: object) => new Function(`return (${plugin[step]})`)()({ state, cacheName: OFFLINE_CACHE, request: "/api/insights", ...event })
    const state = {}
    await run("handlerWillStart", {})
    await during.waiting?.()
    const response = await run("cacheWillUpdate", { response: new Response("private") })
    if (response) {
      await during.writing?.()
      await (await caches.open(OFFLINE_CACHE)).put("/api/insights", response)
      await run("cacheDidUpdate", {})
    }
    return caches.all.get(OFFLINE_CACHE)?.has("/api/insights") ?? false
  }

  afterEach(() => vi.unstubAllGlobals())

  it("is not kept, however far its request had come", async () => {
    const caches = fakeCaches()
    vi.stubGlobal("caches", caches)
    expect(await request(caches)).toBe(true)
    expect(await request(caches, { waiting: clearOfflineCache })).toBe(false)
    expect(await request(caches)).toBe(true)
    expect(await request(caches, { writing: clearOfflineCache })).toBe(false)
    expect(await request(caches)).toBe(true)
  })
})

describe("clearOfflineCache", () => {
  afterEach(() => vi.unstubAllGlobals())

  it("deletes the cache the service worker writes to", async () => {
    const deleted: string[] = []
    vi.stubGlobal("caches", { delete: async (name: string) => (deleted.push(name), true) })
    await clearOfflineCache()
    expect(deleted).toEqual([OFFLINE_CACHE])
    expect(config).toContain(`cacheName: "${OFFLINE_CACHE}"`)
  })

  it("also deletes the words the editor suggests, which are the writer's own", async () => {
    const removed: string[] = []
    vi.stubGlobal("localStorage", { removeItem: (key: string) => void removed.push(key) })
    await clearOfflineCache()
    expect(removed).toEqual([VOCABULARY_KEY])
  })

  it("does nothing where the browser has no cache or refuses access to it", async () => {
    vi.stubGlobal("caches", undefined)
    await clearOfflineCache()
    vi.stubGlobal("caches", { delete: () => Promise.reject(new Error("SecurityError")) })
    await clearOfflineCache()
  })
})

describe("dropFreshCopies", () => {
  afterEach(() => vi.unstubAllGlobals())
  const page = "http://app.test/api/entries/history?skip=0"
  const copy = "http://app.test/api/ai/egress?fresh=1-1"

  /** The browser's stores as an old service worker fills them. `listed` is null where its database does not exist. */
  function stores(cached: string[], listed: string[] | null, hasTable = true) {
    const s = { cached: [...cached], listed: listed && [...listed], created: false }
    vi.stubGlobal("caches", {
      has: async () => true,
      open: async () => ({ keys: async () => s.cached.map((url) => ({ url })), delete: async ({ url }: { url: string }) => void (s.cached = s.cached.filter((u) => u !== url)) }),
    })
    vi.stubGlobal("indexedDB", {
      open: () => {
        const request: Record<string, unknown> = {}
        queueMicrotask(() => {
          if (s.listed === null) {
            s.created = true
            request.transaction = { abort: () => (s.created = false) }
            ;(request.onupgradeneeded as () => void)()
            ;(request.onerror as () => void)()
            return
          }
          const transaction: Record<string, unknown> = { objectStore: () => ({ delete: (id: string) => void (s.listed = s.listed!.filter((u) => `api-cache|${u}` !== id)) }) }
          request.result = { objectStoreNames: { contains: () => hasTable }, transaction: () => (queueMicrotask(() => (transaction.oncomplete as () => void)()), transaction), close: () => {} }
          ;(request.onsuccess as () => void)()
        })
        return request
      },
    })
    return s
  }

  it("takes the copies out of the cache and out of the worker's list, and leaves the pages", async () => {
    const s = stores([page, copy], [page, copy])
    await dropFreshCopies()
    expect([s.cached, s.listed]).toEqual([[page], [page]])
  })

  it("never creates the worker's database, which would then lack its tables", async () => {
    const s = stores([copy], null)
    await dropFreshCopies()
    expect([s.cached, s.created]).toEqual([[], false])
  })

  it("still clears the cache when the database has no such table", async () => {
    const s = stores([page, copy], [page, copy], false)
    await dropFreshCopies()
    expect([s.cached, s.listed]).toEqual([[page], [page, copy]])
  })

  it("does nothing where the browser has no cache or refuses access to it", async () => {
    vi.stubGlobal("caches", undefined)
    await dropFreshCopies()
    vi.stubGlobal("caches", { has: () => Promise.reject(new Error("SecurityError")) })
    await dropFreshCopies()
  })
})
