import { describe, expect, it } from "vitest"
import { loadEntry } from "./loadEntry"

const respond = (status: number, body: unknown) =>
  (async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch

describe("loadEntry", () => {
  it("asks for the day and returns its text and version", async () => {
    const urls: string[] = []
    const fetchImpl = (async (url: string) => {
      urls.push(url)
      return new Response(JSON.stringify({ content: "<p>a</p>", id: "e1", version: 3, day: "2026-12-24" }))
    }) as unknown as typeof fetch
    expect(await loadEntry("2026-12-24", fetchImpl))
      .toEqual({ status: "loaded", id: "e1", version: 3, content: "<p>a</p>" })
    expect(urls).toEqual(["/api/entries/by-date?date=2026-12-24"])
  })

  it("says whose day it is when the server does", async () => {
    expect(await loadEntry("2026-12-24", respond(200, { content: "", id: null, version: 0, user_id: "A" })))
      .toEqual({ status: "loaded", id: null, version: 0, content: "", owner: "A" })
  })

  it("returns an empty day as loaded", async () => {
    expect(await loadEntry("2026-12-24", respond(200, { content: "", id: null, version: 0 })))
      .toEqual({ status: "loaded", id: null, version: 0, content: "" })
  })

  it("recognises a server from before entries had versions, and keeps its text", async () => {
    expect(await loadEntry("2026-12-24", respond(200, { content: "<p>a</p>", id: "e1" })))
      .toEqual({ status: "outdated", id: "e1", content: "<p>a</p>" })
    expect(await loadEntry("2026-12-24", respond(200, { content: "", id: null })))
      .toEqual({ status: "outdated", id: null, content: "" })
  })

  it("never takes an unreadable answer for an empty day", async () => {
    for (const body of [null, {}, { version: 1 }]) {
      expect(await loadEntry("2026-12-24", respond(200, body))).toEqual({ status: "failed" })
    }
  })

  it("tells a signed-out session from a failure", async () => {
    expect(await loadEntry("2026-12-24", respond(401, {}))).toEqual({ status: "unauthorized" })
    expect(await loadEntry("2026-12-24", respond(502, {}))).toEqual({ status: "failed" })
    const down = (async () => {
      throw new TypeError("fetch failed")
    }) as unknown as typeof fetch
    expect(await loadEntry("2026-12-24", down)).toEqual({ status: "failed" })
  })
})
