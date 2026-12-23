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

it("does not take the start of a longer word for the same text", () => {
  expect(resolveConflict("<p>No</p>", "<p>Not today</p>").content).toBe("<p>Not today</p><hr><p>No</p>")
  expect(resolveConflict("<p>No-one came</p>", "<p>No</p>").kind).toBe("both")
  expect(resolveConflict("<p>Can</p>", "<p>Can't</p>").kind).toBe("both")
  expect(resolveConflict("<p>I am tired.</p>", "<p>I am tired</p>").kind).toBe("mine")
})

describe("resolveConflict without a common text", () => {
  it("shows what both texts start and end with once", () => {
    const [start, end] = ["<h2>Tuesday</h2><p>Slept well.</p>", "<p>Good night.</p>"]
    expect(resolveConflict(`${start}<p>phone</p>${end}`, `${start}<p>laptop</p>${end}`)).toEqual({
      content: `${start}<p>laptop</p>${end}<hr><p>phone</p>`,
      kind: "both",
    })
  })

  it("adds nothing when one text only has more in the middle", () => {
    const [less, more] = ["<p>a</p><p>c</p>", "<p>a</p><p>b</p><p>c</p>"]
    expect(resolveConflict(less, more)).toEqual({ content: more, kind: "theirs" })
    expect(resolveConflict(more, less)).toEqual({ content: more, kind: "mine" })
  })

  it("adds nothing when the other text has every block, whole or written on", () => {
    const theirs = "<p>a</p><hr><p>b and more</p><p>x</p><p>c</p>"
    expect(resolveConflict("<p>b</p><p>c</p>", theirs)).toEqual({ content: theirs, kind: "theirs" })
    expect(resolveConflict(theirs, "<p>b</p><p>c</p>")).toEqual({ content: theirs, kind: "mine" })
    expect(resolveConflict("<p>c</p><p>b</p>", theirs).kind).toBe("both")
  })

  it("does not count one block as both the start and the end", () => {
    expect(resolveConflict("<p>ok</p><p>ok</p><p>x</p>", "<p>ok</p><p>y</p><p>ok</p>").content)
      .toBe("<p>ok</p><p>y</p><p>ok</p><hr><p>ok</p><p>x</p>")
  })
})

describe("resolveConflict with the last common text", () => {
  const common = "<p>Morning.</p>"

  it("takes the side that changed when the other did not", () => {
    expect(resolveConflict("<p>Good morning.</p>", common, common)).toEqual({ content: "<p>Good morning.</p>", kind: "mine" })
    expect(resolveConflict(common, "<p>Good morning.</p>", common)).toEqual({ content: "<p>Good morning.</p>", kind: "theirs" })
  })

  it("adds only the words that continue the last common block", () => {
    expect(resolveConflict("<p>Morning. Tea <em>and</em> toast.</p>", "<p>Morning. Run.</p>", common)).toEqual({
      content: "<p>Morning. Run.</p><hr><p>Tea <em>and</em> toast.</p>",
      kind: "both",
    })
  })

  it("adds only new blocks, wherever they were written", () => {
    const base = "<p>a</p><p>b</p>"
    expect(resolveConflict("<p>a</p><p>mine</p><p>b</p><p></p>", "<p>a</p><p>b</p><p>theirs</p>", base).content)
      .toBe("<p>a</p><p>b</p><p>theirs</p><hr><p>mine</p>")
  })

  it("adds only new list items", () => {
    const list = (...items: string[]) => `<ul>${items.map((i) => `<li><p>${i}</p></li>`).join("")}</ul>`
    expect(resolveConflict(list("milk", "eggs"), list("milk", "bread"), list("milk")).content)
      .toBe(`${list("milk", "bread")}<hr>${list("eggs")}`)
  })

  it("does not add a block that the other side added too", () => {
    expect(resolveConflict("<p>slept well</p><p>new</p>", "<p>slep well</p><p>new</p><p>more</p>", "<p>slep well</p>").content)
      .toBe("<p>slep well</p><p>new</p><p>more</p><hr><p>slept well</p>")
  })

  it("adds words once when the other side added the same ones", () => {
    const theirs = "<p>Morning. Run.</p><hr><p>Tea.</p>"
    expect(resolveConflict("<p>Morning. Tea.</p>", theirs, common)).toEqual({ content: theirs, kind: "theirs" })
  })

  it("cuts every block that only continues a common one", () => {
    expect(resolveConflict("<p>Morning. Tea.</p><p>Rain.</p>", "<p>Morning. Run.</p>", common).content)
      .toBe("<p>Morning. Run.</p><hr><p>Tea.</p><p>Rain.</p>")
  })

  it("cuts a common block only once", () => {
    expect(resolveConflict("<p>Morning. Tea.</p><p>Morning. Rain.</p>", "<p>Morning. Run.</p>", common).content)
      .toBe("<p>Morning. Run.</p><hr><p>Tea.</p><p>Morning. Rain.</p>")
  })

  it("keeps the whole block when it is not simply longer", () => {
    for (const mine of ["<p>Mornings.</p>", "<p>Morning.s</p>", "<p>In the Morning.</p>", '<p style="x">Morning. Tea.</p>', "<h2>Morning. Tea.</h2>"]) {
      expect(resolveConflict(mine, "<p>Evening.</p>", common).content).toBe(`<p>Evening.</p><hr>${mine}`)
    }
  })

  it("repeats nothing when two pages take turns", () => {
    let server = common
    const pages = { a: { text: common, base: common }, b: { text: common, base: common } }
    const words: string[] = []
    for (let turn = 1; turn <= 4; turn++) {
      for (const name of ["a", "b"] as const) {
        const page = pages[name]
        words.push(`${name}${turn}`)
        page.text = page.text.replace(/<\/p>$/, ` ${name}${turn}</p>`)
        if (server !== page.base) page.text = resolveConflict(page.text, server, page.base).content
        server = page.base = page.text
      }
    }
    for (const word of ["Morning.", ...words]) expect(server.split(word)).toHaveLength(2)
  })

  it("never drops a new word from either side", () => {
    let seed = 7
    const random = (n: number) => (seed = (seed * 48271) % 2147483647) % n
    let word = 0
    const change = (blocks: string[]) => {
      const next = [...blocks]
      for (let i = random(4); i >= 0; i--) {
        const at = random(next.length + 1)
        const kind = random(4)
        const added = `w${++word}w`
        if (kind === 0 || at === next.length) next.splice(at, 0, random(3) ? `<p>${added}</p>` : `<ul><li><p>${added}</p></li></ul>`)
        else if (kind === 1) next[at] = next[at].replace(/<\/p>(?!.*<\/p>)/, ` ${added}</p>`)
        else if (kind === 2) next[at] = next[at].replace("<p>", `<p>${added} `)
        else next.splice(at, 1)
      }
      return next
    }
    const words = (html: string) => html.match(/w\d+w/g) ?? []
    for (let round = 0; round < 500; round++) {
      const base = change(change(["<p>start</p>"]))
      const [mine, theirs] = [change(base).join(""), change(base).join("")]
      const known = new Set(words(base.join("")))
      for (const common of [base.join(""), undefined]) {
        const { content } = resolveConflict(mine, theirs, common)
        const kept = new Set(words(content))
        const lost = [...words(mine), ...words(theirs)].filter((w) => !kept.has(w) && (common === undefined || !known.has(w)))
        expect({ mine, theirs, common, lost }).toEqual({ mine, theirs, common, lost: [] })
      }
    }
  })
})
