import { describe, expect, it } from "vitest"
import { findCaret } from "./caret"

describe("findCaret", () => {
  it("finds the same place after another version was put in front", () => {
    expect(findCaret(["Morning.", "Slept badly."], "Slept ", "badly.")).toEqual({ block: 1, offset: 6 })
  })

  it("follows words that were moved into a paragraph of their own", () => {
    expect(findCaret(["Morning. Run.", "", "Tea and toast."], "Morning. Tea", " and toast.")).toEqual({ block: 2, offset: 3 })
  })

  it("prefers the writer's own copy, which comes last", () => {
    expect(findCaret(["same", "same"], "sa", "me")).toEqual({ block: 1, offset: 2 })
  })

  it("gives up when nothing around the caret is left", () => {
    expect(findCaret(["abc"], "x", "y")).toBeNull()
    expect(findCaret(["abc"], "", "")).toBeNull()
    expect(findCaret([], "x", "y")).toBeNull()
  })
})
