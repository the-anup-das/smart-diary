import { describe, expect, it } from "vitest"
import { type EgressReport, type Flow, egressView } from "./egress"

const flow = (over: Partial<Flow> = {}): Flow => ({
  id: "reflection",
  label: "Reflections, chat, reviews and decisions",
  host: "api.openai.com",
  leaves: true,
  note: null,
  ...over,
})
const voice = flow({ id: "voice", label: "Voice recordings", host: "stt-server:8000", leaves: false })
const local = flow({ host: "llm-server:8080", leaves: false })
const report = (flows: unknown[], all_local = false) => ({ all_local, flows }) as EgressReport

const UNKNOWN = { text: "Could not check what leaves your network.", leaving: [] }

describe("egressView", () => {
  it("says nothing leaves when every feature is local", () =>
    expect(egressView(report([local, voice], true))).toEqual({ text: "Nothing. Every AI feature runs on your own network.", leaving: [] }))

  it("lists what leaves, in the server's order, and only that", () => {
    const fallback = flow({ id: "fallback", label: "When your own model fails", note: "Only when your own model fails." })
    const memory = flow({ id: "memory_embeddings", label: "Indexing long-term memory" })
    expect(egressView(report([local, fallback, voice, memory]))).toEqual({ text: "Everything else stays on your network.", leaving: [fallback, memory] })
  })

  it("lists a flow it does not know like any other", () => {
    const unknown = flow({ id: "something_new", label: "Something new", host: "new.example.com" })
    expect(egressView(report([local, unknown])).leaving).toEqual([unknown])
  })

  it("does not say that features run when the person's cloud model is not configured", () => {
    const text = "Nothing. No cloud model is configured on this server."
    expect(egressView(report([], true))).toEqual({ text, leaving: [] })
    expect(egressView(report([voice], true))).toEqual({ text, leaving: [] })
  })

  it("still lists what leaves without a cloud model", () => {
    const usage = flow({ id: "memory_usage_data", label: "Usage statistics of the memory library (mem0)", host: "us.i.posthog.com" })
    expect(egressView(report([usage])).leaving).toEqual([usage])
  })

  it("never says nothing when the report contradicts itself", () => {
    expect(egressView(report([flow()], true)).leaving).toEqual([flow()])
    expect(egressView(report([local], false))).toEqual(UNKNOWN)
    expect(egressView(report([], false))).toEqual(UNKNOWN)
  })

  it("never says nothing without a report it can read", () => {
    const unreadable: unknown[] = [null, "<html>", {}, { all_local: true }, { flows: [] }, { all_local: "yes", flows: [local] }, report([null], true)]
    for (const answer of unreadable) expect(egressView(answer as EgressReport)).toEqual(UNKNOWN)
    for (const broken of [{ leaves: undefined }, { leaves: "true" }, { label: "" }, { host: null }]) {
      expect(egressView(report([local, { ...flow(), ...broken }], true))).toEqual(UNKNOWN)
    }
  })

  it("says that it is still asking", () => expect(egressView(undefined)).toEqual({ text: "Checking…", leaving: [] }))
})
