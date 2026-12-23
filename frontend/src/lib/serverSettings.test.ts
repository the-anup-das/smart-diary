import { describe, expect, it } from "vitest"
import { OPENAI_ADDRESS } from "./providers"
import {
  type ServerView,
  cardChange,
  hasChange,
  keyField,
  loadServerSettings,
  NO_KEY_EDIT,
  runModelTest,
  saveServerSettings,
  testBody,
  testLine,
  withoutSent,
} from "./serverSettings"

const view = (over: Partial<ServerView> = {}): ServerView => ({
  role: "owner",
  settings: {
    cloud_base_url: null,
    cloud_model: "gpt-4o-mini",
    local_base_url: "http://llm-server:8080/v1",
    local_model: "smart-diary-slm",
    local_default: false,
    local_fallback: true,
    embedding_base_url: null,
    embedding_model: "text-embedding-3-small",
    embedding_dims: null,
    allow_registration: true,
    price_in_per_m: null,
    price_out_per_m: null,
  },
  secrets: { cloud_api_key: false, local_api_key: false, embedding_api_key: false },
  unreadable: [],
  other_host: [],
  sources: {},
  ...over,
})
const withSettings = (settings: Partial<ServerView["settings"]>, over: Partial<ServerView> = {}) =>
  view({ settings: { ...view().settings, ...settings }, ...over })
const nothing = { set: {}, unset: [], secrets: {} }

describe("cardChange", () => {
  const cloud = ["cloud_base_url", "cloud_model"] as const

  it("sends only what was changed", () =>
    expect(cardChange(view(), cloud, { cloud_model: " gpt-5 " })).toEqual({ ...nothing, set: { cloud_model: "gpt-5" } }))

  it("sends nothing for another card's edits", () =>
    expect(cardChange(view(), cloud, { local_model: "x", allow_registration: false })).toEqual(nothing))

  it("sends nothing for a value typed back to what it was", () => {
    const v = withSettings({ cloud_base_url: "https://openrouter.ai/api/v1" })
    expect(cardChange(v, cloud, { cloud_base_url: "https://openrouter.ai/api/v1/", cloud_model: "gpt-4o-mini" })).toEqual(nothing)
  })

  it("does not count OpenAI's address as a change from no address", () =>
    expect(cardChange(view(), cloud, { cloud_base_url: OPENAI_ADDRESS })).toEqual(nothing))

  it("names OpenAI's address when moving to it, so that the environment file's address does not apply instead", () => {
    const v = withSettings({ cloud_base_url: "https://openrouter.ai/api/v1" }, { sources: { cloud_base_url: "saved" } })
    expect(cardChange(v, cloud, { cloud_base_url: OPENAI_ADDRESS })).toEqual({ ...nothing, set: { cloud_base_url: OPENAI_ADDRESS } })
  })

  it("unsets a saved value that was cleared or handed back to the environment file", () => {
    const v = view({ sources: { cloud_model: "saved", local_default: "saved" } })
    expect(cardChange(v, cloud, { cloud_model: "  " })).toEqual({ ...nothing, unset: ["cloud_model"] })
    expect(cardChange(v, cloud, { cloud_model: null })).toEqual({ ...nothing, unset: ["cloud_model"] })
    expect(cardChange(v, ["local_default"], { local_default: null })).toEqual({ ...nothing, unset: ["local_default"] })
  })

  it("sends nothing when a value that is not saved is cleared", () =>
    expect(cardChange(view({ sources: { cloud_model: "environment" } }), cloud, { cloud_model: "" })).toEqual(nothing))

  it("sends numbers as numbers and leaves what is not a number for the server to refuse", () => {
    const keys = ["embedding_dims", "price_in_per_m", "price_out_per_m"] as const
    expect(cardChange(view(), keys, { embedding_dims: "768", price_in_per_m: "0", price_out_per_m: "1,5" })).toEqual({
      ...nothing,
      set: { embedding_dims: 768, price_in_per_m: 0, price_out_per_m: "1,5" },
    })
    expect(cardChange(withSettings({ price_in_per_m: 2 }), keys, { price_in_per_m: "2.0" })).toEqual(nothing)
  })

  it("empties a saved price", () => {
    const v = withSettings({ price_in_per_m: 2 }, { sources: { price_in_per_m: "saved" } })
    expect(cardChange(v, ["price_in_per_m"], { price_in_per_m: "" })).toEqual({ ...nothing, unset: ["price_in_per_m"] })
  })

  it("sends a switch only when it moved", () => {
    expect(cardChange(view(), ["allow_registration"], { allow_registration: false })).toEqual({ ...nothing, set: { allow_registration: false } })
    expect(cardChange(view(), ["allow_registration"], { allow_registration: true })).toEqual(nothing)
  })

  it("uses the cloud provider for memory by unsetting the saved address", () => {
    const v = withSettings({ embedding_base_url: "http://nas:8081/v1" }, { sources: { embedding_base_url: "saved" } })
    expect(cardChange(v, ["embedding_base_url"], { embedding_base_url: null })).toEqual({ ...nothing, unset: ["embedding_base_url"] })
  })

  it("sends a typed key, null for a removed one, and never an empty one", () => {
    const secret = (typed: string, remove = false) =>
      cardChange(view(), cloud, {}, { name: "cloud_api_key", edit: { typed, remove, replacing: false } }).secrets
    expect(secret(" sk-1 ")).toEqual({ cloud_api_key: "sk-1" })
    expect(secret("", true)).toEqual({ cloud_api_key: null })
    expect(secret("   ")).toEqual({})
  })

  it("knows whether there is anything to send", () => {
    expect(hasChange(nothing)).toBe(false)
    expect(hasChange({ ...nothing, unset: ["cloud_model"] })).toBe(true)
    expect(hasChange({ ...nothing, secrets: { cloud_api_key: null } })).toBe(true)
  })
})

describe("withoutSent", () => {
  it("keeps what was typed while the save was on its way", () =>
    expect(withoutSent({ cloud_model: "newer", local_model: "same" }, { cloud_model: "older", local_model: "same" })).toEqual({
      cloud_model: "newer",
    }))
})

describe("keyField", () => {
  const saved = view({ secrets: { cloud_api_key: true, local_api_key: false, embedding_api_key: false } })
  const field = (v: ServerView, address: string | null = null, edit = NO_KEY_EDIT) => keyField(v, "cloud_api_key", address, edit)

  it("asks for a key when none is saved", () =>
    expect(field(view())).toEqual({ message: null, warning: false, input: true, canReplace: false, canRemove: false, canCancel: false }))

  it("offers to replace or remove a saved key", () =>
    expect(field(saved)).toEqual({ message: "A key is saved.", warning: false, input: false, canReplace: true, canRemove: true, canCancel: false }))

  it("opens the field to replace it", () =>
    expect(field(saved, null, { typed: "", remove: false, replacing: true })).toMatchObject({ message: "A key is saved.", input: true, canCancel: true }))

  it("says when the key can no longer be read", () => {
    const f = field(view({ unreadable: ["cloud_api_key"] }))
    expect(f).toMatchObject({ message: "The saved key can no longer be read. Enter it again.", warning: true, input: true, canRemove: true })
  })

  const other = "The saved key belongs to another address. Enter the key for this one."

  it("says when the key belongs to another address", () =>
    expect(field(view({ other_host: ["cloud_api_key"] }))).toMatchObject({ message: other, warning: true, input: true }))

  it("says so before saving, when the chosen address is on another host", () => {
    expect(field(saved, "https://openrouter.ai/api/v1")).toMatchObject({ message: other, input: true })
    expect(field(saved, OPENAI_ADDRESS)).toMatchObject({ message: "A key is saved." })
    expect(field(saved, "https://api.openai.com/v2")).toMatchObject({ message: "A key is saved." })
  })

  it("does not guess while the address is empty", () => expect(field(saved, "")).toMatchObject({ message: "A key is saved." }))

  it("says that a removed key goes when the card is saved", () =>
    expect(field(saved, null, { typed: "", remove: true, replacing: false })).toMatchObject({
      message: "The key is removed when you save.",
      input: false,
      canRemove: false,
      canCancel: true,
    }))
})

describe("testBody", () => {
  it("sends only the target when nothing is changed", () => expect(testBody("cloud", view(), {}, NO_KEY_EDIT)).toEqual({ target: "cloud" }))

  it("sends the unsaved values", () =>
    expect(
      testBody("local", view(), { local_base_url: "http://nas:8080/v1/", local_model: "m" }, { typed: " k ", remove: false, replacing: false }),
    ).toEqual({ target: "local", base_url: "http://nas:8080/v1", model: "m", api_key: "k" }))

  it("cannot test a value that only the server knows, or a key that is about to go", () => {
    const v = view({ sources: { cloud_model: "saved" } })
    expect(testBody("cloud", v, { cloud_model: "" }, NO_KEY_EDIT)).toBeNull()
    expect(testBody("cloud", v, {}, { typed: "", remove: true, replacing: false })).toBeNull()
  })

  it("names the cloud address when memory is about to move back to the cloud provider", () => {
    const own = { embedding_base_url: "http://nas:8081/v1" }
    const sources = { embedding_base_url: "saved" } as const
    expect(testBody("embedding", withSettings(own, { sources }), { embedding_base_url: null }, NO_KEY_EDIT)).toEqual({
      target: "embedding",
      base_url: OPENAI_ADDRESS,
    })
    const elsewhere = withSettings({ ...own, cloud_base_url: "https://openrouter.ai/api/v1" }, { sources })
    expect(testBody("embedding", elsewhere, { embedding_base_url: null }, NO_KEY_EDIT)).toEqual({
      target: "embedding",
      base_url: "https://openrouter.ai/api/v1",
    })
  })

  it("leaves the address out when memory already uses the cloud provider", () =>
    expect(testBody("embedding", view(), { embedding_base_url: null, embedding_model: "m" }, NO_KEY_EDIT)).toEqual({ target: "embedding", model: "m" }))
})

describe("testLine", () => {
  it("describes an answer the way the AI Preferences tab does", () => {
    expect(testLine({ ok: true, model: "m", served_model: "m-1", latency_ms: 40, json_schema: true })).toBe("✓ m-1 answered in 40ms · JSON schema supported")
    expect(testLine({ ok: true, model: "m", latency_ms: 40, json_schema: false, model_found: false })).toBe(
      "✓ m answered in 40ms · JSON schema not supported, JSON mode with repair will be used · the model name is not in the server's list",
    )
    expect(testLine({ ok: false, error: "refused" })).toBe("✗ refused")
    expect(testLine({ ok: false })).toBe("✗ no answer")
  })

  it("describes an embedder, which reports no model name", () =>
    expect(testLine({ ok: true, latency_ms: 12, dims: 768 })).toBe("✓ The server answered in 12ms · vector size 768"))
})

describe("requests", () => {
  const answering = (body: unknown, status = 200) => {
    const calls: [string, RequestInit | undefined][] = []
    const impl = (async (url: string, init?: RequestInit) => {
      calls.push([url, init])
      return new Response(typeof body === "string" ? body : JSON.stringify(body), { status })
    }) as unknown as typeof fetch
    return { calls, impl }
  }
  const down = (async () => {
    throw new TypeError("fetch failed")
  }) as unknown as typeof fetch

  it("loads the settings, or nothing from a server that has none", async () => {
    expect(await loadServerSettings(answering(view()).impl)).toEqual(view())
    expect(await loadServerSettings(answering({ detail: "Not Found" }, 404).impl)).toBeNull()
    expect(await loadServerSettings(answering("<html>").impl)).toBeNull()
    expect(await loadServerSettings(down)).toBeNull()
  })

  it("saves a change and returns the settings now in force", async () => {
    const { calls, impl } = answering(view())
    const change = { set: { cloud_model: "m" }, unset: ["price_in_per_m" as const], secrets: { cloud_api_key: "sk-1" } }
    expect(await saveServerSettings(change, impl)).toEqual({ view: view(), error: null })
    const [url, init] = calls[0]
    expect(url).toBe("/api/server/settings")
    expect(init?.method).toBe("PATCH")
    expect(JSON.parse(init?.body as string)).toEqual(change)
  })

  it("passes on the server's message", async () => {
    const refused = answering({ detail: "embedding_dims must be from 1 to 8192" }, 422).impl
    expect(await saveServerSettings(nothing, refused)).toEqual({ view: null, error: "embedding_dims must be from 1 to 8192" })
    const listed = answering({ detail: [{ msg: "Input should be a string" }] }, 422).impl
    expect(await saveServerSettings(nothing, listed)).toEqual({ view: null, error: "Input should be a string" })
    expect(await saveServerSettings(nothing, answering("oops", 500).impl)).toEqual({ view: null, error: "The settings could not be saved." })
    expect(await saveServerSettings(nothing, down)).toEqual({ view: null, error: "Could not reach the backend." })
  })

  it("turns a refused test into a failed one", async () => {
    expect(await runModelTest({ target: "cloud" }, answering({ ok: true, latency_ms: 1 }).impl)).toEqual({ ok: true, latency_ms: 1 })
    expect(await runModelTest({ target: "cloud" }, answering({ detail: "Too many requests" }, 429).impl)).toEqual({ ok: false, error: "Too many requests" })
    expect(await runModelTest({ target: "cloud" }, down)).toEqual({ ok: false, error: "Could not reach the backend." })
  })
})
