import { describe, expect, it } from "vitest"
import { localDay } from "./day"

describe("localDay", () => {
  it("formats the local calendar day, zero-padded", () => {
    expect(localDay(new Date(2026, 0, 5, 23, 59))).toBe("2026-01-05")
  })
  it("uses local time, not UTC", () => {
    const d = new Date(2026, 11, 24, 0, 30) // 00:30 local on the 24th
    expect(localDay(d)).toBe("2026-12-24")
  })
})
