import { describe, expect, it } from "vitest"
import { splitBlocks, unmatched } from "./blocks"

describe("splitBlocks", () => {
  it("splits an entry into its top-level blocks", () => {
    const blocks = [
      "<h2>Title</h2>",
      '<p>one <strong>two</strong><br>three <img src="/a.png?x=1>2"></p>',
      "<hr>",
      "<ul><li><p>a</p><ul><li><p>b</p></li></ul></li></ul>",
      '<img src="/b.png">',
      "<p></p>",
    ]
    expect(splitBlocks(blocks.join(""))).toEqual(blocks)
  })

  it("keeps text that stands outside a block", () => {
    expect(splitBlocks("plain 1 < 2<p>a</p>tail")).toEqual(["plain 1 < 2", "<p>a</p>", "tail"])
    expect(splitBlocks("")).toEqual([])
  })

  it("does not cut markup it cannot follow", () => {
    for (const html of ["<p>a<p>b</p>", "a</p><p>b</p>", "<div><p>a</p>"]) expect(splitBlocks(html)).toEqual([html])
  })
})

describe("unmatched", () => {
  it("finds what was added, wherever it stands", () => {
    expect(unmatched(["a", "x", "b", "c", "y"], ["a", "b", "c"])).toEqual([1, 4])
    expect(unmatched(["a", "b"], ["a", "gone", "b"])).toEqual([])
    expect(unmatched(["a", "b"], [])).toEqual([0, 1])
  })

  it("counts a repeated block as added", () => {
    expect(unmatched(["ok", "ok"], ["ok"])).toHaveLength(1)
  })
})
