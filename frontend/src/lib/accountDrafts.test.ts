import { describe, expect, it } from "vitest"
import { eraseDrafts } from "./accountDrafts"
import { draftsOf, putDraft } from "./drafts"

const draft = { content: "<p>private</p>", baseVersion: 1, savedAt: 1 }

function memoryStore() {
  const map = new Map<string, string>()
  return {
    map,
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => void map.set(key, value),
    removeItem: (key: string) => void map.delete(key),
  }
}

const storeDraft = (owner: string, store: ReturnType<typeof memoryStore>) =>
  putDraft("2026-12-24", draft, draftsOf(() => owner, store))

describe("eraseDrafts", () => {
  it("removes one person's drafts and no others", () => {
    const store = memoryStore()
    storeDraft("A", store)
    storeDraft("B", store)
    eraseDrafts("A", { store, page: new EventTarget(), document: new EventTarget() })
    expect([...store.map.keys()]).toEqual(["offline_drafts:B"])
  })

  it.each(["pagehide", "visibilitychange"])("removes what an open day stores again on %s", (type) => {
    const store = memoryStore()
    const page = new EventTarget()
    const document = new EventTarget()
    const target = type === "pagehide" ? page : document
    target.addEventListener(type, () => storeDraft("A", store)) // as the savers do when the window leaves
    eraseDrafts("A", { store, page, document })
    target.dispatchEvent(new Event(type))
    expect(store.map.size).toBe(0)
  })

  it("does not fail when the browser refuses access to its storage", () => {
    const refuse = () => {
      throw new Error("SecurityError")
    }
    const store = { getItem: refuse, setItem: refuse, removeItem: refuse }
    expect(() => eraseDrafts("A", { store, page: new EventTarget(), document: new EventTarget() })).not.toThrow()
  })
})
