import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { analyseDecision } from "./decisionAnalysis"

const FAILED = { error: "The analysis did not work. Try again." }
const OLD = { summary: "old" }
const NEW = { summary: "new" }

/** `answer`: what the analysis is answered with, null without an answer. `stored`: what the server has afterwards. */
function server(answer: [string, number] | null, stored: unknown = OLD) {
  const calls: string[] = []
  const impl = (async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${url.split("?")[0]}`)
    if (url.startsWith("/api/entries/history")) return new Response('{"entries":[{"date":"2026-12-22","preview":"words"}]}')
    if (init?.method !== "POST") return new Response(JSON.stringify({ framework: "swarm", analysis_result: stored }))
    calls.push(init.body as string)
    if (!answer) throw new TypeError("fetch failed")
    return new Response(answer[0], { status: answer[1] })
  }) as unknown as typeof fetch
  return { calls, impl }
}

describe("analyseDecision", () => {
  beforeEach(() => void vi.useFakeTimers())
  afterEach(() => void vi.useRealTimers())

  it("sends the latest entries along and returns the result", async () => {
    const { calls, impl } = server([JSON.stringify({ framework_used: "swarm", analysis_result: JSON.stringify(NEW) }), 200])
    expect(await analyseDecision("d", OLD, impl)).toEqual({ framework: "swarm", data: NEW })
    expect(calls).toEqual(["GET /api/entries/history", "POST /api/decisions/d/simulate", '{"context":"Entry 1 (2026-12-22): words"}'])
    const plain = server([JSON.stringify({ framework_used: "swarm", analysis_result: "plain words" }), 200])
    expect(await analyseDecision("d", OLD, plain.impl)).toEqual({ framework: "swarm", raw: "plain words" })
  })

  it.each([[null], [["Internal Server Error", 500]], [["<html>", 200]]] as const)("looks for a stored result when the answer is lost: %s", async (answer) => {
    const { calls, impl } = server(answer as [string, number] | null, NEW)
    expect(await analyseDecision("d", OLD, impl)).toEqual({ framework: "swarm", data: NEW })
    expect(calls.filter((call) => call === "GET /api/decisions/d")).toHaveLength(1)
  })

  it("does not take the result from before for a new one", async () => {
    expect(await analyseDecision("d", OLD, server(null).impl)).toEqual(FAILED)
    expect(await analyseDecision("d", null, server(null, null).impl)).toEqual(FAILED)
  })

  it("says what the server says about it", async () => {
    expect(await analyseDecision("d", null, server(['{"detail":"No AI model is set up."}', 503], null).impl)).toEqual({ error: "No AI model is set up." })
  })
})
