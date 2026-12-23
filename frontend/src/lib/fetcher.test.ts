import { describe, expect, it, vi } from "vitest"
import { fetchFresh } from "./fetcher"

describe("fetchFresh", () => {
  it("asks the server, never the browser's own copy", async () => {
    const calls: [string, RequestInit][] = []
    const impl = (async (url: string, init: RequestInit) => {
      calls.push([url, init])
      return new Response(JSON.stringify({ a: 1 }))
    }) as unknown as typeof fetch
    expect(await fetchFresh("/api/x", impl)).toEqual({ a: 1 })
    expect(calls[0][0].split("?")[0]).toBe("/api/x")
    expect(calls[0][1].cache).toBe("no-store")
    expect(calls[0][1].signal).toBeInstanceOf(AbortSignal)
  })

  it("never asks for the same address twice: an old service worker could answer from its own copy", async () => {
    const urls: string[] = []
    const impl = (async (url: string) => (urls.push(url), new Response("{}"))) as unknown as typeof fetch
    for (const url of ["/api/x", "/api/x", "/api/x?day=1"]) await fetchFresh(url, impl)
    expect(new Set(urls).size).toBe(3)
    expect(new URL(urls[2], "http://app.test").searchParams.get("day")).toBe("1")
  })

  it("clears up after itself once, without waiting for it", async () => {
    vi.useFakeTimers()
    const has = vi.fn(async () => false)
    vi.stubGlobal("caches", { has })
    const impl = (async () => new Response("{}")) as unknown as typeof fetch
    await Promise.all([fetchFresh("/api/x", impl), fetchFresh("/api/y", impl)])
    expect(has).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(2_000)
    expect(has).toHaveBeenCalledTimes(1)
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it("is null without a usable answer", async () => {
    const answering = (body: string, status: number) => (async () => new Response(body, { status })) as unknown as typeof fetch
    expect(await fetchFresh("/api/x", answering('{"detail":"Not Found"}', 404))).toBeNull()
    expect(await fetchFresh("/api/x", answering("<html>", 200))).toBeNull()
    const down = (async () => {
      throw new TypeError("fetch failed")
    }) as unknown as typeof fetch
    expect(await fetchFresh("/api/x", down)).toBeNull()
  })
})
