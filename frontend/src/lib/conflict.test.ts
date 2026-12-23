import { describe, expect, it } from "vitest"
import { resolveConflict } from "./conflict"

describe("resolveConflict", () => {
  it("keeps mine when it only adds to theirs", () =>
    expect(resolveConflict("<p>one two three</p>", "<p>one two</p>")).toEqual({
      content: "<p>one two three</p>",
      kind: "mine",
    }))

  it("takes theirs when it only adds to mine", () =>
    expect(resolveConflict("<p>one</p>", "<p>one two</p>")).toEqual({ content: "<p>one two</p>", kind: "theirs" }))

  it("keeps both, theirs first, when they differ", () =>
    expect(resolveConflict("<p>phone</p>", "<p>laptop</p>")).toEqual({
      content: "<p>laptop</p><hr><p>phone</p>",
      kind: "both",
    }))

  it("treats formatting-only differences as the same", () =>
    expect(resolveConflict("<p>one  two</p>", "<p>one <strong>two</strong></p>")).toEqual({
      content: "<p>one <strong>two</strong></p>",
      kind: "same",
    }))

  it("does not treat texts that differ by a picture as the same", () => {
    expect(resolveConflict('<p>one</p><img src="/a.png">', '<p>one</p><img src="/b.png">').kind).toBe("both")
    expect(resolveConflict('<p>one</p><img alt="x" src="/a.png">', "<p>one</p>").kind).toBe("mine")
    expect(resolveConflict("<p>one</p>", "<p>one</p><img src='/a.png'>").kind).toBe("theirs")
  })

  it("lets the other side win when one is empty", () => {
    expect(resolveConflict("<p></p>", "<p>laptop</p>")).toEqual({ content: "<p>laptop</p>", kind: "theirs" })
    expect(resolveConflict("<p>phone</p>", "<p> </p>")).toEqual({ content: "<p>phone</p>", kind: "mine" })
  })

  it("does not count a picture without words as empty", () =>
    expect(resolveConflict('<img src="/a.png">', "<p>laptop</p>").kind).toBe("both"))
})
