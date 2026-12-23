import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { rememberedUser, rememberUser } from "./currentUser"
import { deleteAccount, deletionQuestion } from "./deleteAccount"

describe("deleteAccount", () => {
  const stored = new Map<string, string>()
  const target = { addEventListener: () => {} }
  let status = 200
  const asked: string[] = []

  beforeEach(async () => {
    stored.clear()
    asked.length = 0
    vi.stubGlobal("window", target)
    vi.stubGlobal("document", target)
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => stored.get(key) ?? null, setItem: (key: string, value: string) => void stored.set(key, value), removeItem: (key: string) => void stored.delete(key),
    })
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      asked.push(`${init?.method} ${url}`)
      return new Response("{}", { status })
    })
    await rememberUser("A", undefined)
    stored.set("offline_drafts:A", "{}")
    stored.set("offline_drafts:B", "{}")
  })
  afterEach(async () => {
    await rememberUser(null)
    vi.unstubAllGlobals()
  })

  it("names the account it deletes, and removes what this device kept for it", async () => {
    status = 200
    expect(await deleteAccount({ id: "A" })).toBe(true)
    expect(asked).toEqual(["DELETE /api/users/me?user_id=A"])
    expect(rememberedUser()).toBeNull()
    expect([...stored.keys()]).toEqual(["offline_drafts:B", "diary_signed_out"])
  })

  it.each([401, 500])("changes nothing when the server answers %s, as it does when someone else is signed in", async (answer) => {
    status = answer
    expect(await deleteAccount({ id: "A" })).toBe(false)
    expect(rememberedUser()).toBe("A")
    expect(stored.has("offline_drafts:A")).toBe(true)
  })

  it("names the person of the page, not somebody who has signed in since", async () => {
    status = 401
    await rememberUser("B")
    expect(await deleteAccount({ id: "A" })).toBe(false)
    expect(asked).toEqual(["DELETE /api/users/me?user_id=A"])
    expect(rememberedUser()).toBe("B")
  })

  it("asks for nothing while it is not known whose page it is", async () => {
    expect(await deleteAccount({ id: null })).toBe(false)
    expect(asked).toEqual([])
  })

  it("tells the owner what happens to the server", () => {
    const question = "Are you SURE you want to permanently delete your account and all entries? This action cannot be undone."
    expect(deletionQuestion(false)).toBe(question)
    expect(deletionQuestion(true)).toBe(`${question}\n\nYou are the owner. The person who has been writing here the longest becomes the owner. ` +
      "If you are the last person, the saved API keys are deleted too.")
  })
})
