import { describe, expect, it } from "vitest"
import { entrySummary, savedAtLabel, serverTime } from "./revisions"

describe("serverTime", () => {
  it("reads a time without an offset as UTC", () => {
    expect(serverTime("2026-12-22T20:30:00.123456").toISOString()).toBe("2026-12-22T20:30:00.123Z")
  })

  it("keeps an offset that is there", () => {
    expect(serverTime("2026-12-22T20:30:00Z").toISOString()).toBe("2026-12-22T20:30:00.000Z")
    expect(serverTime("2026-12-22T20:30:00+05:30").toISOString()).toBe("2026-12-22T15:00:00.000Z")
  })
})

describe("savedAtLabel", () => {
  it("shows the reader's local date and time", () => {
    // 20:30 UTC is 02:00 the next day in Asia/Kolkata.
    expect(savedAtLabel("2026-12-22T20:30:00")).toMatch(/^Dec 23, 2026.+2:00\sAM$/)
  })
})

describe("entrySummary", () => {
  it("gives the preview and word count the history list shows", () => {
    expect(entrySummary("<p>Slept well, a 3 am walk.</p>")).toEqual({
      preview: "Slept well, a 3 am walk.",
      wordCount: 4,
    })
  })

  it("keeps the first 200 characters of the text", () => {
    expect(entrySummary(`<p>${"ab ".repeat(100)}</p>`).preview).toBe("ab ".repeat(67).slice(0, 200).trim())
  })
})
