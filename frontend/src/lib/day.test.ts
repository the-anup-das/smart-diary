import { describe, expect, it } from "vitest"
import { localDay, shouldOpenNewDay } from "./day"

describe("localDay", () => {
  it("formats the local calendar day, zero-padded", () => {
    expect(localDay(new Date(2026, 0, 5, 23, 59))).toBe("2026-01-05")
  })
  it("uses local time, not UTC", () => {
    const d = new Date(2026, 11, 24, 0, 30) // 00:30 local on the 24th
    expect(localDay(d)).toBe("2026-12-24")
  })
})

describe("shouldOpenNewDay", () => {
  const now = new Date(2026, 11, 25, 8, 0).getTime()
  const minutesAgo = (n: number) => now - n * 60_000
  const page = { entryDate: null, day: "2026-12-24", lastTypedAt: minutesAgo(600), unsaved: false, busy: false, now }

  it("moves a page left open since an earlier day", () => {
    expect(shouldOpenNewDay(page)).toBe(true)
    expect(shouldOpenNewDay({ ...page, lastTypedAt: null })).toBe(true)
  })

  it("stays while the day has not changed", () => {
    expect(shouldOpenNewDay({ ...page, day: "2026-12-25" })).toBe(false)
  })

  it("stays on a day that was opened by its date", () => {
    expect(shouldOpenNewDay({ ...page, entryDate: "2026-12-24" })).toBe(false)
  })

  it("never moves someone who is writing past midnight", () => {
    expect(shouldOpenNewDay({ ...page, lastTypedAt: minutesAgo(29) })).toBe(false)
    expect(shouldOpenNewDay({ ...page, lastTypedAt: minutesAgo(30) })).toBe(true)
  })

  it("stays while text is unsaved, or a recording or reflection is running", () => {
    expect(shouldOpenNewDay({ ...page, unsaved: true })).toBe(false)
    expect(shouldOpenNewDay({ ...page, busy: true })).toBe(false)
  })
})
