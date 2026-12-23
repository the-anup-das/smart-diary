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

  it("ignores inline formatting that touches punctuation or splits a word", () => {
    expect(resolveConflict("<p>I was <strong>tired</strong>.</p>", "<p>I was tired.</p>").kind).toBe("same")
    expect(resolveConflict("<p><em>Hel</em>lo</p>", "<p>Hello</p>").kind).toBe("same")
  })

  it("keeps words apart across blocks and line breaks", () => {
    expect(resolveConflict("<p>one</p><p>two</p>", "<p>onetwo</p>").kind).toBe("both")
    expect(resolveConflict("<p>one<br>two</p>", "<p>onetwo</p>").kind).toBe("both")
  })

  it("does not treat a ticked box as the same", () => {
    const item = (checked: boolean) =>
      `<ul data-type="taskList"><li data-checked="${checked}" data-type="taskItem"><label><input type="checkbox"><span></span></label><div><p>call home</p></div></li></ul>`
    expect(resolveConflict(item(true), item(false)).kind).toBe("both")
  })

  it("does not treat a changed link address as the same", () =>
    expect(
      resolveConflict('<p><a href="https://a.example">link</a></p>', '<p><a href="https://b.example">link</a></p>').kind,
    ).toBe("both"))

  it("does not match an address that only starts like the other", () => {
    expect(resolveConflict('<img src="/a.png?v=2">', '<img src="/a.png">').kind).toBe("both")
    expect(resolveConflict('<img src="/a.png">', "<p>/a.png</p>").kind).toBe("both")
  })
})
