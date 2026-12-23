import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { askJournal } from "./chatAnswer"

const NO_ANSWER = "No answer. Your question is still here; try again."
const META = { conversation_id: "c", sources: [] }
const encode = (text: string) => new TextEncoder().encode(text)

/** An answer that arrives in these pieces, and then ends, breaks off or says nothing more. */
function streaming(pieces: string[], then: "ends" | "breaks" | "hangs" = "ends") {
  return (async (_url: string, init: RequestInit) => new Response(new ReadableStream({
    start(controller) {
      init.signal!.addEventListener("abort", () => controller.error(new Error("aborted")))
      pieces.forEach((piece) => controller.enqueue(encode(piece)))
      if (then === "ends") controller.close()
    },
    pull(controller) {
      if (then === "breaks") controller.error(new TypeError("network error"))
    },
  }))) as unknown as typeof fetch
}
async function ask(send: typeof fetch) {
  const seen: unknown[] = []
  const { error } = await askJournal({ question: "q", conversation_id: null, date: "2026-12-23" }, send, { onStart: (meta) => seen.push(meta), onText: (text) => seen.push(text) })
  return { error, seen }
}

describe("askJournal", () => {
  it("passes on where the answer comes from, and the answer as it grows", async () => {
    const pieces = [JSON.stringify(META).slice(0, 9), JSON.stringify(META).slice(9) + "\nOne", " two"]
    expect(await ask(streaming(pieces))).toEqual({ error: null, seen: [META, "One", "One two"] })
  })

  it("says that there was no answer when it is empty, breaks off or never begins", async () => {
    const start = JSON.stringify(META) + "\n"
    for (const send of [streaming([start]), streaming([start, " \n"]), streaming([]), streaming(["<html>"]), streaming([start, "One"], "breaks"), streaming([], "breaks")]) {
      expect((await ask(send)).error).toBe(NO_ANSWER)
    }
    const down = (async () => {
      throw new TypeError("fetch failed")
    }) as unknown as typeof fetch
    expect((await ask(down)).error).toBe(NO_ANSWER)
  })

  it("says what the server says", async () => {
    const answering = (body: string, status: number) => (async () => new Response(body, { status })) as unknown as typeof fetch
    expect((await ask(answering('{"detail":"No AI model is set up."}', 503))).error).toBe("No AI model is set up.")
    expect((await ask(answering("Internal Server Error", 500))).error).toBe(NO_ANSWER)
    expect((await ask(answering('{"detail":"Too many requests"}', 429))).error).toMatch(/give it a minute/)
  })

  describe("with a slow model", () => {
    beforeEach(() => void vi.useFakeTimers())
    afterEach(() => void vi.useRealTimers())

    it("waits longer than the proxy does, and gives up a connection that stays silent", async () => {
      let done: Awaited<ReturnType<typeof ask>> | null = null
      void ask(streaming([JSON.stringify(META) + "\n"], "hangs")).then((result) => (done = result))
      await vi.advanceTimersByTimeAsync(15 * 60_000 + 30_000)
      expect(done).toBeNull()
      await vi.advanceTimersByTimeAsync(60_000)
      expect(done).toMatchObject({ error: NO_ANSWER })
    })
  })
})
