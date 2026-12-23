import { describe, expect, it } from "vitest"
import { putDraft, readDrafts } from "./drafts"
import { createDraftRetry } from "./retryDrafts"
import type { SaveResult } from "./saveEntry"

const OPEN = "2026-12-24"
const OTHER = "2026-12-20"

type Sent = { content: string; day: string; baseVersion: number | null }

function setup(answers: (SaveResult | ((sent: Sent) => SaveResult))[]) {
  const map = new Map<string, string>()
  const store = {
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => void map.set(key, value),
    removeItem: (key: string) => void map.delete(key),
  }
  const sent: Sent[] = []
  const retry = createDraftRetry({
    store,
    save: async (input) => {
      sent.push(input)
      const answer = answers.shift()
      if (!answer) throw new Error("unexpected request")
      return typeof answer === "function" ? answer(input) : answer
    },
  })
  const keep = (day: string, content: string, baseVersion: number | null = 1) =>
    putDraft(day, { content, baseVersion, savedAt: 1 }, store)
  return { store, sent, retry, keep }
}

const saved: SaveResult = { status: "saved", id: "e1", version: 2 }
const failed: SaveResult = { status: "failed", reason: "network" }
const conflict = (version: number, content: string): SaveResult => ({ status: "conflict", id: "e1", version, content })

describe("createDraftRetry", () => {
  it("saves the drafts of other days and leaves the open day alone", async () => {
    const { store, sent, retry, keep } = setup([saved])
    keep(OPEN, "<p>open</p>")
    keep(OTHER, "<p>other</p>", 4)
    await retry(OPEN)
    expect(sent).toEqual([{ content: "<p>other</p>", day: OTHER, baseVersion: 4 }])
    expect(Object.keys(readDrafts(store))).toEqual([OPEN])
  })

  it("never saves a draft of unknown age over an existing entry", async () => {
    const { sent, retry, keep } = setup([saved])
    keep(OTHER, "<p>old</p>", null)
    await retry(OPEN)
    expect(sent[0].baseVersion).toBe(0)
  })

  it("keeps a draft that could not be saved and tries it again next time", async () => {
    const { store, sent, retry, keep } = setup([failed, saved])
    keep(OTHER, "<p>other</p>")
    await retry(OPEN)
    expect(readDrafts(store)[OTHER].content).toBe("<p>other</p>")
    await retry(OPEN)
    expect(sent).toHaveLength(2)
    expect(readDrafts(store)).toEqual({})
  })

  it("combines a conflicting day and saves it once more", async () => {
    const { store, sent, retry, keep } = setup([conflict(6, "<p>theirs</p>"), saved])
    keep(OTHER, "<p>mine</p>")
    await retry(OPEN)
    expect(sent[1]).toEqual({ content: "<p>theirs</p><hr><p>mine</p>", day: OTHER, baseVersion: 6 })
    expect(readDrafts(store)).toEqual({})
  })

  it("keeps the combined text when saving it fails, so a later round does not combine twice", async () => {
    const { store, sent, retry, keep } = setup([conflict(6, "<p>theirs</p>"), failed, saved])
    keep(OTHER, "<p>mine</p>")
    await retry(OPEN)
    expect(readDrafts(store)[OTHER]).toMatchObject({ content: "<p>theirs</p><hr><p>mine</p>", baseVersion: 6 })
    await retry(OPEN)
    expect(sent[2]).toEqual({ content: "<p>theirs</p><hr><p>mine</p>", day: OTHER, baseVersion: 6 })
  })

  it("removes the draft when the combined text was saved but could not be stored", async () => {
    const { store, sent, retry, keep } = setup([conflict(6, "<p>theirs</p>"), saved])
    keep(OTHER, "<p>mine</p>")
    const setItem = store.setItem
    store.setItem = () => {
      throw new Error("QuotaExceededError")
    }
    await retry(OPEN)
    store.setItem = setItem
    expect(sent).toHaveLength(2)
    expect(readDrafts(store)).toEqual({})
  })

  it("drops a draft whose text the server already has", async () => {
    const { store, sent, retry, keep } = setup([conflict(6, "<p>mine and more</p>")])
    keep(OTHER, "<p>mine</p>")
    await retry(OPEN)
    expect(sent).toHaveLength(1)
    expect(readDrafts(store)).toEqual({})
  })

  it("leaves a refused draft alone until its text changes", async () => {
    const { store, sent, retry, keep } = setup([{ status: "failed", reason: "http_422" }, saved])
    keep(OTHER, "<p>too long</p>")
    await retry(OPEN)
    await retry(OPEN)
    expect(sent).toHaveLength(1)
    expect(readDrafts(store)[OTHER].content).toBe("<p>too long</p>")
    keep(OTHER, "<p>short</p>")
    await retry(OPEN)
    expect(sent).toHaveLength(2)
  })

  it("does not remove a draft that changed while it was being saved", async () => {
    const { store, retry, keep } = setup([
      () => {
        keep(OTHER, "<p>newer</p>")
        return saved
      },
    ])
    keep(OTHER, "<p>older</p>")
    await retry(OPEN)
    expect(readDrafts(store)[OTHER].content).toBe("<p>newer</p>")
  })

  it("runs one round at a time", async () => {
    const { sent, retry, keep } = setup([saved])
    keep(OTHER, "<p>other</p>")
    await Promise.all([retry(OPEN), retry(OPEN)])
    expect(sent).toHaveLength(1)
  })
})
