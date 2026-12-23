import { describe, expect, it } from "vitest"
import { fetchFresh } from "./fetcher"

describe("fetchFresh", () => {
  it("asks the server, never the browser's own copy", async () => {
    const calls: [string, RequestInit][] = []
    const impl = (async (url: string, init: RequestInit) => {
      calls.push([url, init])
      return new Response(JSON.stringify({ a: 1 }))
    }) as unknown as typeof fetch
    expect(await fetchFresh("/api/x", impl)).toEqual({ a: 1 })
    expect(calls[0][0]).toBe("/api/x")
    expect(calls[0][1].cache).toBe("no-store")
    expect(calls[0][1].signal).toBeInstanceOf(AbortSignal)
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
