import { readFileSync } from "node:fs"
import { fileURLToPath } from "node:url"
import { afterEach, describe, expect, it, vi } from "vitest"
import { clearOfflineCache, OFFLINE_CACHE } from "./offlineCache"

type UrlPattern = (args: { url: URL; request: { method: string } }) => boolean

const pwa = vi.hoisted(() => ({ options: undefined as { workboxOptions: { runtimeCaching: { urlPattern: UrlPattern }[] } } | undefined }))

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

describe("clearOfflineCache", () => {
  afterEach(() => vi.unstubAllGlobals())

  it("deletes the cache the service worker writes to", async () => {
    const deleted: string[] = []
    vi.stubGlobal("caches", { delete: async (name: string) => (deleted.push(name), true) })
    await clearOfflineCache()
    expect(deleted).toEqual([OFFLINE_CACHE])
    expect(config).toContain(`cacheName: "${OFFLINE_CACHE}"`)
  })

  it("does nothing where the browser has no cache or refuses access to it", async () => {
    vi.stubGlobal("caches", undefined)
    await clearOfflineCache()
    vi.stubGlobal("caches", { delete: () => Promise.reject(new Error("SecurityError")) })
    await clearOfflineCache()
  })
})
