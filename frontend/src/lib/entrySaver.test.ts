import { describe, expect, it } from "vitest"
import { putDraft, readDrafts, removeDraft } from "./drafts"
import { createEntrySaver, openingText, type SaverEvent } from "./entrySaver"
import type { SaveResult } from "./saveEntry"

const DAY = "2026-12-24"

function memoryStore({ full = false } = {}) {
  const map = new Map<string, string>()
  return {
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => {
      if (full) throw new Error("QuotaExceededError")
      map.set(key, value)
    },
    removeItem: (key: string) => void map.delete(key),
  }
}

type Sent = { content: string; day: string; baseVersion: number | null }

/** A page with a text on it, and a server whose answers the test gives one by one. */
function setup({ text = "<p>a</p>", version = 1, draft, full, store = memoryStore({ full }) }: { text?: string; version?: number; draft?: string; full?: boolean; store?: ReturnType<typeof memoryStore> } = {}) {
  const page = { text }
  const events: SaverEvent[] = []
  const requests: { sent: Sent; answer: (result: SaveResult) => Promise<void> }[] = []
  let inFlight = 0
  let mostInFlight = 0
  const saver = createEntrySaver({
    day: DAY,
    version,
    draft,
    getContent: () => page.text,
    onEvent: (event) => {
      events.push(event)
      if (event.status === "conflict") page.text = event.content
    },
    save: (sent) => {
      mostInFlight = Math.max(mostInFlight, ++inFlight)
      return new Promise((resolve) => {
        requests.push({
          sent,
          answer: async (result) => {
            inFlight--
            resolve(result)
            await new Promise((done) => setTimeout(done))
          },
        })
      })
    },
    store,
    now: () => 5000,
  })
  return { page, store, events, requests, saver, mostInFlight: () => mostInFlight }
}

const saved = (version: number): SaveResult => ({ status: "saved", id: "e1", version })
const conflict = (version: number, content: string): SaveResult => ({ status: "conflict", id: "e1", version, content })
const failed: SaveResult = { status: "failed", reason: "network" }

describe("createEntrySaver", () => {
  it("saves the page's text against the version it was loaded with", async () => {
    const { page, saver, requests, events } = setup({ version: 4 })
    expect(saver.isDirty()).toBe(false)
    page.text = "<p>ab</p>"
    expect(saver.isDirty()).toBe(true)

    const flushed = saver.flush()
    expect(requests[0].sent).toEqual({ content: "<p>ab</p>", day: DAY, baseVersion: 4 })
    await requests[0].answer(saved(5))

    expect(await flushed).toEqual(saved(5))
    expect(events).toEqual([{ status: "saving" }, { status: "saved", id: "e1", version: 5, at: 5000 }])
    expect(saver.version()).toBe(5)
    expect(saver.isDirty()).toBe(false)
  })

  it("holds a second save until the first is answered, then sends the latest text with the new version", async () => {
    const { page, saver, requests, mostInFlight } = setup()
    page.text = "<p>ab</p>"
    const first = saver.flush()
    page.text = "<p>abc</p>"
    const second = saver.flush()
    page.text = "<p>abcd</p>"
    const third = saver.flush()
    expect(requests).toHaveLength(1)

    await requests[0].answer(saved(2))
    expect(requests).toHaveLength(2)
    expect(requests[1].sent).toEqual({ content: "<p>abcd</p>", day: DAY, baseVersion: 2 })
    await requests[1].answer(saved(3))

    expect(await Promise.all([first, second, third])).toEqual([saved(2), saved(3), saved(3)])
    expect(requests).toHaveLength(2)
    expect(mostInFlight()).toBe(1)
  })

  it("stays dirty and keeps the draft when text was typed during a save", async () => {
    const { page, saver, store, requests } = setup()
    page.text = "<p>ab</p>"
    saver.stash()
    const flushed = saver.flush()
    page.text = "<p>abc</p>"
    await requests[0].answer(saved(2))
    await flushed

    expect(saver.isDirty()).toBe(true)
    expect(readDrafts(store)[DAY].content).toBe("<p>ab</p>")

    saver.flush()
    await requests[1].answer(saved(3))
    expect(saver.isDirty()).toBe(false)
    expect(readDrafts(store)).toEqual({})
  })

  it("leaves a draft that another page stored for the same day", async () => {
    const { page, saver, store, requests } = setup()
    page.text = "<p>ab</p>"
    saver.flush()
    putDraft(DAY, { content: "<p>from another tab</p>", baseVersion: 1, savedAt: 1 }, store)
    await requests[0].answer(saved(2))
    expect(readDrafts(store)[DAY].content).toBe("<p>from another tab</p>")
  })

  describe("when the server holds a text this page already contains", () => {
    it("saves again without a conflict after the reply to an earlier save was lost", async () => {
      const { page, saver, requests, events } = setup()
      page.text = "<p>ab</p>"
      saver.flush()
      await requests[0].answer(failed)
      page.text = "<p>xab</p>"
      const flushed = saver.flush()
      await requests[1].answer(conflict(2, "<p>ab</p>"))
      expect(requests[2].sent).toEqual({ content: "<p>xab</p>", day: DAY, baseVersion: 2 })
      await requests[2].answer(saved(3))

      expect(await flushed).toEqual(saved(3))
      expect(events.map((e) => e.status)).toEqual(["saving", "failed", "saving", "saved"])
      expect(page.text).toBe("<p>xab</p>")
    })

    it("recognises the text it has just sent, and sends what was typed meanwhile", async () => {
      const { page, saver, requests, events } = setup()
      page.text = "<p>ab</p>"
      saver.flush()
      page.text = "<p>xab</p>"
      await requests[0].answer(conflict(2, "<p>ab</p>"))
      expect(requests[1].sent).toEqual({ content: "<p>xab</p>", day: DAY, baseVersion: 2 })
      expect(events.map((e) => e.status)).toEqual(["saving"])
    })

    it("recognises an earlier attempt after several failed ones", async () => {
      const { page, saver, requests, events } = setup()
      for (const [i, text] of ["<p>one</p>", "<p>two</p>", "<p>three</p>"].entries()) {
        page.text = text
        saver.flush()
        await requests[i].answer(failed)
      }
      saver.flush()
      await requests[3].answer(conflict(2, "<p>one</p>"))
      expect(requests[4].sent.content).toBe("<p>three</p>")
      expect(events.some((e) => e.status === "conflict")).toBe(false)
    })

    it("recognises a draft it stored, which another page may have saved", async () => {
      const { page, saver, requests, events } = setup()
      page.text = "<p>ab</p>"
      saver.stash()
      page.text = "<p>xab</p>"
      saver.flush()
      await requests[0].answer(conflict(2, "<p>ab</p>"))
      expect(requests[1].sent).toEqual({ content: "<p>xab</p>", day: DAY, baseVersion: 2 })
      expect(events.some((e) => e.status === "conflict")).toBe(false)
    })

    it("recognises the stored draft the page was opened with", async () => {
      const { page, saver, requests, events } = setup({ draft: "<p>draft</p>" })
      page.text = "<p>my draft</p>"
      saver.flush()
      await requests[0].answer(conflict(2, "<p>draft</p>"))
      expect(requests[1].sent).toEqual({ content: "<p>my draft</p>", day: DAY, baseVersion: 2 })
      expect(events.some((e) => e.status === "conflict")).toBe(false)
    })
  })

  it("puts both texts on the page on a true conflict and saves them with the new version", async () => {
    const { page, saver, requests, events } = setup()
    page.text = "<p>mine</p>"
    const flushed = saver.flush()
    page.text = "<p>mine, typed on</p>"
    await requests[0].answer(conflict(7, "<p>theirs</p>"))

    const both = "<p>theirs</p><hr><p>mine, typed on</p>"
    expect(events[1]).toEqual({ status: "conflict", content: both, kind: "both" })
    expect(requests[1].sent).toEqual({ content: both, day: DAY, baseVersion: 7 })
    await requests[1].answer(saved(8))

    expect(await flushed).toEqual(saved(8))
    expect(saver.isDirty()).toBe(false)
    expect(requests).toHaveLength(2)
  })

  it("says nothing when the other version has the same text", async () => {
    const { page, saver, requests, events } = setup()
    page.text = "<p><strong>mine</strong></p>"
    saver.flush()
    await requests[0].answer(conflict(2, "<p>mine</p>"))
    expect(requests[1].sent).toEqual({ content: "<p><strong>mine</strong></p>", day: DAY, baseVersion: 2 })
    expect(events.map((e) => e.status)).toEqual(["saving"])
  })

  it("gives up and keeps a draft when every attempt meets another version", async () => {
    const { page, saver, store, requests, events } = setup()
    page.text = "<p>mine</p>"
    const flushed = saver.flush()
    for (let i = 0; i < requests.length; i++) await requests[i].answer(conflict(i + 2, `<p>theirs ${i}</p>`))

    expect((await flushed).status).toBe("conflict")
    expect(requests).toHaveLength(3)
    expect(events.at(-1)).toEqual({ status: "failed", stored: true })
    expect(readDrafts(store)[DAY]).toEqual({ content: page.text, baseVersion: 4, savedAt: 5000 })
    expect(page.text).toContain("<p>mine</p>")
    expect(saver.needsRetry()).toBe(true)
  })

  it.each([
    ["failed", failed],
    ["unauthorized", { status: "unauthorized" } as SaveResult],
  ])("keeps the text on the device when a save is %s", async (status, result) => {
    const { page, saver, store, requests, events } = setup({ version: 3 })
    page.text = "<p>ab</p>"
    const flushed = saver.flush()
    page.text = "<p>abc</p>"
    await requests[0].answer(result)

    expect(await flushed).toEqual(result)
    expect(events.at(-1)).toEqual({ status, stored: true })
    expect(readDrafts(store)[DAY]).toEqual({ content: "<p>abc</p>", baseVersion: 3, savedAt: 5000 })
    expect(saver.isDirty()).toBe(true)
    expect(saver.needsRetry()).toBe(true)

    saver.flush()
    expect(saver.needsRetry()).toBe(false)
    await requests[1].answer(saved(4))
    expect(saver.needsRetry()).toBe(false)
    expect(readDrafts(store)).toEqual({})
  })

  it("says when the browser refuses to store the draft", async () => {
    const { page, saver, requests, events } = setup({ full: true })
    page.text = "<p>ab</p>"
    expect(saver.stash()).toBe(false)
    saver.flush()
    await requests[0].answer(failed)
    expect(events.at(-1)).toEqual({ status: "failed", stored: false })
  })

  it("does not ask for a retry of a text the server refused until it changes", async () => {
    const { page, saver, store, requests } = setup()
    page.text = "<p>too long</p>"
    saver.flush()
    await requests[0].answer({ status: "failed", reason: "http_422" })
    expect(saver.needsRetry()).toBe(false)
    expect(readDrafts(store)[DAY].content).toBe("<p>too long</p>")
    page.text = "<p>short</p>"
    expect(saver.needsRetry()).toBe(true)
  })

  it("takes the page as saved when the version is set from outside", async () => {
    const { page, saver, requests } = setup()
    page.text = ""
    saver.setVersion(0)
    expect(saver.isDirty()).toBe(false)
    page.text = "<p>new</p>"
    saver.flush()
    expect(requests[0].sent.baseVersion).toBe(0)
  })
})

describe("two pages on the same day", () => {
  const A = "<p>from A</p>"
  const B = "<p>from B</p>"
  const both = `${A}<hr>${B}`

  /** Page A stored its text and closed; page B holds other text. */
  function pageB() {
    const store = memoryStore()
    const a = setup({ store })
    a.page.text = A
    a.saver.stash()
    const b = setup({ store })
    b.page.text = B
    const slot = () => readDrafts(store)[DAY]?.content
    return { ...b, slot }
  }

  it("shows and stores both texts when a save fails", async () => {
    const { page, saver, requests, events, slot } = pageB()
    saver.flush()
    await requests[0].answer(failed)
    expect(events.slice(1)).toEqual([
      { status: "conflict", content: both, kind: "both" },
      { status: "failed", stored: true },
    ])
    expect(page.text).toBe(both)
    expect(slot()).toBe(both)

    for (const i of [1, 2]) {
      saver.flush()
      await requests[i].answer(failed)
    }
    expect(slot()).toBe(both)
    expect(events.filter((e) => e.status === "conflict")).toHaveLength(1)
  })

  it("stores both texts when leaving, without touching the page or adding copies", () => {
    const { page, saver, events, slot } = pageB()
    saver.stash()
    saver.stash()
    expect(slot()).toBe(both)
    page.text = "<p>from B, longer</p>"
    saver.stash()
    expect(slot()).toBe(`${A}<hr><p>from B, longer</p>`)
    expect(page.text).toBe("<p>from B, longer</p>")
    expect(events).toEqual([])
  })

  it("puts the other text back when only this page's text was saved", async () => {
    const { saver, requests, slot } = pageB()
    saver.stash()
    saver.flush()
    await requests[0].answer(saved(2))
    expect(slot()).toBe(A)
  })

  it("keeps the other text when another page saved the combined draft", async () => {
    const { page, saver, requests, store } = pageB()
    saver.stash()
    removeDraft(DAY, store)
    page.text = "<p>edited from B</p>"
    saver.flush()
    await requests[0].answer(conflict(2, both))
    expect(requests[1].sent).toEqual({ content: `${A}<hr><p>edited from B</p>`, day: DAY, baseVersion: 2 })
  })

  it("stays quiet when this page already has the other text", async () => {
    const { page, saver, requests, events, slot } = pageB()
    page.text = `${A}<p>and more</p>`
    saver.flush()
    await requests[0].answer(failed)
    expect(events.map((e) => e.status)).toEqual(["saving", "failed"])
    expect(slot()).toBe(page.text)
  })

  it("settles when both pages keep failing", async () => {
    const store = memoryStore()
    const a = setup({ store })
    const b = setup({ store })
    a.page.text = A
    b.page.text = B
    for (let i = 0; i < 4; i++) {
      for (const { saver, requests } of [a, b]) {
        saver.flush()
        await requests[i].answer(failed)
      }
    }
    expect(a.page.text).toBe(both)
    expect(b.page.text).toBe(both)
    expect(readDrafts(store)[DAY].content).toBe(both)
  })
})

describe("openingText", () => {
  const server = { content: "<p>one two</p>", version: 3 }
  const draft = (content: string, baseVersion: number | null) => ({ content, baseVersion, savedAt: 1 })

  it("shows the server's text when there is no draft", () => {
    expect(openingText(undefined, server)).toEqual({ content: "<p>one two</p>", restored: false })
  })

  it("uses a draft written on the server's version as it is", () => {
    expect(openingText(draft("<p>two</p>", 3), server)).toEqual({ content: "<p>two</p>", restored: true })
  })

  it("combines a draft written on another version, or on an unknown one", () => {
    for (const base of [2, null]) {
      expect(openingText(draft("<p>three</p>", base), server))
        .toEqual({ content: "<p>one two</p><hr><p>three</p>", restored: true })
    }
  })

  it("drops a draft the server already has", () => {
    expect(openingText(draft("<p>one two</p>", 3), server).restored).toBe(false)
    expect(openingText(draft("<p>one</p>", 2), server)).toEqual({ content: "<p>one two</p>", restored: false })
  })
})
