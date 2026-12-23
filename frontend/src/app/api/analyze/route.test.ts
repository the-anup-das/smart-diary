import { NextRequest } from "next/server"
import { afterEach, expect, it, vi } from "vitest"
import { POST } from "./route"

afterEach(() => vi.unstubAllGlobals())

async function forwarded(headers: Record<string, string>) {
  const asked = vi.fn(async (_url: string, _init: RequestInit) => new Response("{}"))
  vi.stubGlobal("fetch", asked)
  await POST(new NextRequest("http://diary.test/api/analyze", { method: "POST", headers, body: '{"date":"2026-12-23"}' }))
  return new Headers(asked.mock.calls[0][1].headers)
}

it("passes on whose page asks, so that the server can refuse it when somebody else is signed in", async () => {
  const headers = await forwarded({ cookie: "session=s", "X-Diary-User": "A" })
  expect([headers.get("X-Diary-User"), headers.get("Cookie")]).toEqual(["A", "session=s"])
  expect((await forwarded({ cookie: "session=s" })).has("X-Diary-User")).toBe(false)
})
