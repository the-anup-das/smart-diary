import { describe, expect, it } from "vitest"
import { edit, keyStatus, learned, NOT_LOADED, openChange, readBack, refused, sending, shown } from "./savedPreferences"

const local = learned(NOT_LOADED, { ai_mode: "local", persona: "p" })
const cloud = edit(local, "ai_mode", "cloud")

describe("preferences that are not loaded", () => {
  it("are neither shown, edited nor sent", () => {
    const state = edit(NOT_LOADED, "ai_mode", "cloud")
    expect(shown(state)).toBeNull()
    expect(keyStatus(state, "ai_mode")).toBe("not loaded")
    expect(openChange(state)).toBeNull()
  })
})

describe("an edit", () => {
  it("is shown and open until the server has it", () => {
    expect(shown(cloud)).toEqual({ ai_mode: "cloud", persona: "p" })
    expect(keyStatus(cloud, "ai_mode")).toBe("open")
    expect(keyStatus(cloud, "persona")).toBe("saved")
    expect(openChange(cloud)).toEqual({ set: { ai_mode: "cloud" }, unset: [] })
    expect(keyStatus(learned(cloud, { ai_mode: "cloud" }), "ai_mode")).toBe("saved")
  })

  it("is over when the saved value is chosen again", () => expect(openChange(edit(cloud, "ai_mode", "local"))).toBeNull())

  it("can remove a preference", () => expect(openChange(edit(local, "persona", undefined))).toEqual({ set: {}, unset: ["persona"] }))
})

describe("a change made elsewhere", () => {
  it("replaces what was not edited here", () => {
    const state = learned(cloud, { ai_mode: "local", persona: "new", added: 1 })
    expect(shown(state)).toEqual({ ai_mode: "cloud", persona: "new", added: 1 })
    expect(openChange(state)).toEqual({ set: { ai_mode: "cloud" }, unset: [] })
  })

  it("leaves an edit of the same key open", () => {
    const state = learned(edit(local, "persona", "mine"), { ai_mode: "local", persona: "theirs" })
    expect(shown(state)?.persona).toBe("mine")
    expect(keyStatus(state, "persona")).toBe("open")
  })
})

describe("a save whose outcome is not known", () => {
  it("is called neither saved nor open, whatever is chosen, and is always sent again", () => {
    for (const value of ["cloud", "local"]) {
      const state = edit(sending(cloud), "ai_mode", value)
      expect(keyStatus(state, "ai_mode")).toBe("unknown")
      expect(keyStatus(state, "persona")).toBe("saved")
      expect(openChange(state)).toEqual({ set: { ai_mode: value }, unset: [] })
    }
  })

  it("is settled by what the server has", () => {
    const back = edit(sending(cloud), "ai_mode", "local")
    expect(keyStatus(learned(back, { ai_mode: "cloud" }), "ai_mode")).toBe("open")
    expect(keyStatus(learned(back, { ai_mode: "local" }), "ai_mode")).toBe("saved")
  })

  it("is settled by a read-back only where that shows what was sent: the server may still be working", () => {
    const sent = { ai_mode: "cloud", persona: "q" }
    const lost = sending(edit(cloud, "persona", "q"))
    const after = readBack(lost, { ai_mode: "local", persona: "q", added: 1 }, sent)
    expect([keyStatus(after, "ai_mode"), keyStatus(after, "persona")]).toEqual(["unknown", "saved"])
    expect(shown(after)).toEqual({ ai_mode: "cloud", persona: "q", added: 1 })
    // Taken back on the page meanwhile: what counts is what was sent.
    const back = edit(lost, "ai_mode", "local")
    expect(keyStatus(readBack(back, { ai_mode: "local", persona: "q" }, sent), "ai_mode")).toBe("unknown")
    expect(keyStatus(readBack(back, { ai_mode: "cloud", persona: "q" }, sent), "ai_mode")).toBe("open")
  })

  it("is settled by a refusal, but not for a key that was unknown before", () => {
    expect(keyStatus(refused(sending(cloud), cloud), "ai_mode")).toBe("open")
    const lost = edit(sending(cloud), "persona", "q")
    const after = refused(sending(lost), lost)
    expect([keyStatus(after, "ai_mode"), keyStatus(after, "persona")]).toEqual(["unknown", "open"])
    // Taken back while the save was on its way.
    expect(openChange(refused(edit(sending(cloud), "ai_mode", "local"), cloud))).toBeNull()
  })
})
