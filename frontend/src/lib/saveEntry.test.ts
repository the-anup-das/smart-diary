import { describe, expect, it } from "vitest"
import { saveEntry } from "./saveEntry"

const respond = (status: number, body: unknown) =>
  (async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch

const input = { content: "<p>a</p>", day: "2026-12-24", baseVersion: 1 }

describe("saveEntry", () => {
  it("reports saved with the new version", async () => {
    expect(await saveEntry({ ...input, baseVersion: 0 }, respond(200, { success: true, id: "e1", version: 1 })))
      .toEqual({ status: "saved", id: "e1", version: 1 })
  })

  it("reports a conflict with the server's text", async () => {
    const result = await saveEntry(
      input,
      respond(409, { detail: { code: "stale_entry", id: "e1", version: 3, content: "<p>theirs</p>" } }),
    )
    expect(result).toEqual({ status: "conflict", id: "e1", version: 3, content: "<p>theirs</p>" })
  })

  it("reports failed for a 409 that does not carry the other text", async () => {
    for (const body of [{ detail: "Conflict" }, { detail: { code: "stale_entry", id: "e1", version: 3 } }, null]) {
      expect((await saveEntry(input, respond(409, body))).status).toBe("failed")
    }
  })

  it("reports unauthorized when the session has expired", async () => {
    expect((await saveEntry(input, respond(401, { detail: "Unauthorized" }))).status).toBe("unauthorized")
  })

  it("names the person whose text it is, when that is known", async () => {
    const bodies: unknown[] = []
    const fetchImpl = (async (_url: string, init: RequestInit) => {
      bodies.push(JSON.parse(init.body as string))
      return new Response("{}")
    }) as unknown as typeof fetch
    await saveEntry({ ...input, userId: "A" }, fetchImpl)
    await saveEntry({ ...input, userId: null }, fetchImpl)
    const body = { content: "<p>a</p>", date: "2026-12-24", base_version: 1 }
    expect(bodies).toEqual([{ ...body, user_id: "A" }, body])
  })

  it("lets the browser finish the request after the page is gone, when the browser takes one of that size", async () => {
    const kept: unknown[] = []
    const fetchImpl = (async (_url: string, init: RequestInit) => {
      kept.push(init.keepalive)
      return new Response("{}")
    }) as unknown as typeof fetch
    await saveEntry({ ...input, leaving: true }, fetchImpl)
    await saveEntry(input, fetchImpl)
    // Three bytes a letter: the browser counts bytes.
    await saveEntry({ ...input, content: "क".repeat(19_000), leaving: true }, fetchImpl)
    await saveEntry({ ...input, content: "क".repeat(21_000), leaving: true }, fetchImpl)
    expect(kept).toEqual([true, false, true, false])
  })

  it("does not wait for ever for an answer", async () => {
    let signal: AbortSignal | null | undefined
    await saveEntry(input, (async (_url: string, init: RequestInit) => {
      signal = init.signal
      return new Response("{}")
    }) as unknown as typeof fetch)
    expect(signal).toBeInstanceOf(AbortSignal)
  })

  it.each([404, 405])("recognises a server from before entries had versions, which does not have the address, by its %i", async (status) => {
    expect(await saveEntry(input, respond(status, { detail: "Method Not Allowed" }))).toEqual({ status: "failed", reason: "outdated_server" })
  })

  it("tells an entry that is too long from another refusal", async () => {
    expect(await saveEntry(input, respond(422, { detail: "Entry is too long to save." }))).toEqual({ status: "failed", reason: "too_long" })
    expect(await saveEntry(input, respond(422, { detail: "date must be a YYYY-MM-DD date." }))).toEqual({ status: "failed", reason: "http_422" })
  })

  it("reports failed for a server error and for a network error", async () => {
    expect(await saveEntry(input, respond(502, {}))).toEqual({ status: "failed", reason: "http_502" })
    const down = (async () => {
      throw new TypeError("fetch failed")
    }) as unknown as typeof fetch
    expect(await saveEntry(input, down)).toEqual({ status: "failed", reason: "network" })
  })

  it("reports failed when a success response is not the saved entry", async () => {
    const page = (async () => new Response("<html></html>", { status: 200 })) as unknown as typeof fetch
    expect(await saveEntry(input, page)).toEqual({ status: "failed", reason: "bad_response" })
    expect((await saveEntry(input, respond(200, { success: true }))).status).toBe("failed")
  })

  it("sends the day and the base version", async () => {
    const calls: [string, RequestInit][] = []
    const capture = (async (url: string, init: RequestInit) => {
      calls.push([url, init])
      return new Response(JSON.stringify({ success: true, id: "e1", version: 2 }))
    }) as unknown as typeof fetch
    await saveEntry(input, capture)
    const [url, init] = calls[0]
    expect(url).toBe("/api/entries/versioned")
    expect(init.method).toBe("POST")
    expect(init.headers).toEqual({ "Content-Type": "application/json" })
    expect(JSON.parse(init.body as string)).toEqual({ content: "<p>a</p>", date: "2026-12-24", base_version: 1 })
  })
})
