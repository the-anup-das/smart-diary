import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import type { EgressReport, Flow } from "./egress"
import { type MemoryStatus, type Rebuild, canRebuild, hasNoModel, isSwitchedOff, loadMemoryStatus, memoryLine, pollRebuild, rebuildLine, startRebuild, withRebuild } from "./memoryRebuild"

const rebuild = (over: Partial<Rebuild> = {}): Rebuild => ({ state: "idle", done: 0, total: 0, error: null, failed_entries: 0, ...over })
const status = (over: Partial<Rebuild> = {}): MemoryStatus => ({
  embedding_model: "text-embedding-3-small",
  embedding_host: "api.openai.com",
  memories: 42,
  analysed_entries: 12,
  rebuild: rebuild(over),
})
const answering = (body: unknown, code = 200) => {
  const calls: [string, RequestInit | undefined][] = []
  const impl = (async (url: string, init?: RequestInit) => {
    calls.push([url, init])
    return new Response(typeof body === "string" ? body : JSON.stringify(body), { status: code })
  }) as unknown as typeof fetch
  return { calls, impl }
}
const down = (async () => {
  throw new TypeError("fetch failed")
}) as unknown as typeof fetch

describe("the memory card's text", () => {
  it("says what the memory holds", () =>
    expect(memoryLine(status())).toBe("Long-term memory: 42 facts from 12 analysed entries, indexed with text-embedding-3-small."))

  it("gives no counts while the memory cannot be reached, and offers no rebuild", () => {
    const away = { ...status(), memories: 0, available: false }
    expect(memoryLine(away)).toBe("Your long-term memory cannot be reached right now.")
    expect(canRebuild(away)).toBe(false)
  })

  it("tells a memory that is switched off from one that cannot be reached", () => {
    const off = { ...status(), memories: 0, available: false, enabled: false }
    expect(memoryLine(off)).toBe("Long-term memory is switched off on this server.")
    expect(isSwitchedOff(off)).toBe(true)
    const away = { ...off, enabled: true }
    expect(memoryLine(away)).toBe("Your long-term memory cannot be reached right now.")
    expect([isSwitchedOff(away), isSwitchedOff(status())]).toEqual([false, false])
  })

  it("says when nothing is indexed because there is no model for it", () => {
    const flow = (id: string): Flow => ({ id, label: "x", host: "h", leaves: false })
    const none: EgressReport = { all_local: true, flows: [flow("reflection")] }
    const empty = { ...status(), memories: 0 }
    expect(hasNoModel(empty, none)).toBe(true)
    expect(memoryLine(empty, true)).toBe("Nothing is indexed, because no model for it is set up.")
    expect(canRebuild(empty, true)).toBe(false)
    // It holds something from before, the model is there, or it is not known.
    expect(hasNoModel(status(), none)).toBe(false)
    expect(hasNoModel(empty, { ...none, flows: [flow("memory_embeddings")] })).toBe(false)
    expect(hasNoModel(empty, null)).toBe(false)
    const away = { ...empty, available: false }
    expect(memoryLine(away, hasNoModel(away, none))).toBe("Your long-term memory cannot be reached right now.")
  })

  it("offers a rebuild when none is running, also on a server that does not say whether the memory can be reached", () => {
    for (const reachable of [status(), { ...status(), available: true }]) {
      expect(memoryLine(reachable)).toMatch(/^Long-term memory: 42 facts/)
      expect(canRebuild(reachable)).toBe(true)
    }
    expect(canRebuild(status({ state: "running" }))).toBe(false)
    expect(canRebuild(status({ state: "failed" }))).toBe(true)
  })

  it("says how a rebuild goes", () => {
    expect(rebuildLine(rebuild())).toBeNull()
    expect(rebuildLine(rebuild({ state: "running", done: 3, total: 12 }))).toEqual({ ok: true, text: "Rebuilding: 3 of 12" })
    expect(rebuildLine(rebuild({ state: "done", done: 12, total: 12 }))).toEqual({ ok: true, text: "Rebuilt." })
    expect(rebuildLine(rebuild({ state: "done", failed_entries: 2 }))).toEqual({ ok: false, text: "Rebuilt, but 2 entries could not be stored. Start the rebuild again." })
    expect(rebuildLine(rebuild({ state: "done", failed_entries: 1 }))?.text).toBe("Rebuilt, but 1 entry could not be stored. Start the rebuild again.")
    expect(rebuildLine(rebuild({ state: "failed", error: "the embedder did not answer" }))).toEqual({
      ok: false,
      text: "The rebuild stopped: the embedder did not answer",
    })
    expect(rebuildLine(rebuild({ state: "failed" }))).toEqual({ ok: false, text: "The rebuild stopped: no reason given" })
  })
})

describe("loadMemoryStatus", () => {
  it("reads the status, or nothing from a server that has none", async () => {
    const { calls, impl } = answering(status())
    expect(await loadMemoryStatus(impl)).toEqual(status())
    expect(calls[0][0].split("?")[0]).toBe("/api/memory/status")
    expect(await loadMemoryStatus(answering({ detail: "Not Found" }, 404).impl)).toBeNull()
    expect(await loadMemoryStatus(answering({ ok: true }).impl)).toBeNull()
    expect(await loadMemoryStatus(down)).toBeNull()
  })
})

describe("startRebuild", () => {
  it("starts one", async () => {
    const { calls, impl } = answering({ started: true, total: 12 }, 202)
    expect(await startRebuild(impl)).toEqual({ started: true, total: 12 })
    expect(calls[0][0]).toBe("/api/memory/rebuild")
    expect(calls[0][1]?.method).toBe("POST")
  })

  it("passes on why it did not start", async () => {
    expect(await startRebuild(answering({ detail: "A rebuild is already running." }, 409).impl)).toEqual({ started: false, error: "A rebuild is already running." })
    expect(await startRebuild(answering({ detail: "Too many requests." }, 429).impl)).toEqual({ started: false, error: "Too many requests." })
  })

  it("does not claim that it failed when the answer was lost", async () => {
    const lost = { started: false, error: "No answer from the server." }
    expect(await startRebuild(down)).toEqual(lost)
    expect(await startRebuild(answering("<html>", 502).impl)).toEqual(lost)
  })
})

describe("withRebuild", () => {
  it("shows a rebuild that vanished as stopped: the server was restarted", () => {
    const running = status({ state: "running", done: 3, total: 12 })
    expect(withRebuild(running, status()).rebuild).toMatchObject({ state: "failed", error: "the server was restarted. Your memory may be incomplete. Start the rebuild again." })
    expect(rebuildLine(withRebuild(running, status()).rebuild)).toEqual({
      ok: false,
      text: "The rebuild stopped: the server was restarted. Your memory may be incomplete. Start the rebuild again.",
    })
    expect(withRebuild(running, status({ state: "done" }))).toEqual(status({ state: "done" }))
    expect(withRebuild(status(), status())).toEqual(status())
    expect(withRebuild(null, status())).toEqual(status())
  })
})

describe("pollRebuild", () => {
  beforeEach(() => void vi.useFakeTimers())
  afterEach(() => void vi.useRealTimers())

  it("asks every 5 seconds until the rebuild is over, also after a missed answer", async () => {
    const running = status({ state: "running", done: 1, total: 2 })
    const answers = [running, null, status({ state: "done" }), running]
    const load = vi.fn(async () => answers.shift() ?? null)
    const seen: MemoryStatus[] = []
    const onSilent = vi.fn()
    pollRebuild((next) => seen.push(next), onSilent, load)
    await vi.advanceTimersByTimeAsync(4_999)
    expect(load).toHaveBeenCalledTimes(0)
    await vi.advanceTimersByTimeAsync(1)
    expect(seen).toEqual([running])
    await vi.advanceTimersByTimeAsync(60_000)
    expect(seen).toEqual([running, status({ state: "done" })])
    expect(load).toHaveBeenCalledTimes(3)
    expect(onSilent).not.toHaveBeenCalled()
  })

  it("says so after three missed answers in a row, and goes on asking", async () => {
    const running = status({ state: "running", done: 1, total: 2 })
    const answers = [null, null, running, null, null, null, null, running]
    const events: string[] = []
    pollRebuild(() => events.push("answer"), () => events.push("silent"), async () => (answers.length ? answers.shift()! : running))
    await vi.advanceTimersByTimeAsync(25_000)
    expect(events).toEqual(["answer"])
    await vi.advanceTimersByTimeAsync(5_000)
    expect(events).toEqual(["answer", "silent"])
    await vi.advanceTimersByTimeAsync(10_000)
    expect(events).toEqual(["answer", "silent", "silent", "answer"])
  })

  it("stops when the page is left, also while an answer is on its way", async () => {
    let answer: (status: MemoryStatus) => void = () => {}
    const load = vi.fn(() => new Promise<MemoryStatus>((resolve) => (answer = resolve)))
    const onStatus = vi.fn()
    const stop = pollRebuild(onStatus, vi.fn(), load)
    await vi.advanceTimersByTimeAsync(5_000)
    stop()
    answer(status({ state: "running" }))
    await vi.advanceTimersByTimeAsync(60_000)
    expect(load).toHaveBeenCalledTimes(1)
    expect(onStatus).not.toHaveBeenCalled()
  })
})
