import { describe, expect, it } from "vitest"
import { CLOUD_PRESETS, LOCAL_PRESETS, OPENAI_ADDRESS, hostOf } from "./providers"
import {
  type Edits,
  type KeyEdit,
  type SecretName,
  type ServerView,
  addressChanged,
  cardChange,
  chooseEmbedder,
  chooseProvider,
  handBackEmbedder,
  hasChange,
  keyAfterReload,
  keyField,
  keyToSend,
  loadServerSettings,
  lostAnswer,
  memoryChoice,
  memorySaved,
  NO_KEY_EDIT,
  providerChoice,
  runModelTest,
  saveServerSettings,
  sourceNote,
  testBody,
  testLine,
  testNote,
  typeKey,
  unusedEmbedderKey,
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
    const secrets = (edit: KeyEdit) => cardChange(view(), cloud, {}, { name: "cloud_api_key", edit }).secrets
    const typed = (text: string) => typeKey(view(), "cloud_api_key", {}, NO_KEY_EDIT, text)
    expect(secrets(typed(" sk-1 "))).toEqual({ cloud_api_key: "sk-1" })
    expect(secrets({ ...NO_KEY_EDIT, remove: true })).toEqual({ cloud_api_key: null })
    expect(secrets(typed("   "))).toEqual({})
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

describe("a typed key", () => {
  const cloud = ["cloud_base_url", "cloud_model"] as const
  const openrouter: Edits = { cloud_base_url: "https://openrouter.ai/api/v1" }
  const groq: Edits = { cloud_base_url: "https://api.groq.com/openai/v1" }
  const typedAt = (edits: Edits, v = view()) => typeKey(v, "cloud_api_key", edits, NO_KEY_EDIT, "sk-or")

  it("is not sent to the provider chosen after it, by Test or by Save", () => {
    const key = typedAt(openrouter)
    expect(testBody("cloud", view(), openrouter, key)?.api_key).toBe("sk-or")
    expect(testBody("cloud", view(), groq, key)).toEqual({ target: "cloud", base_url: "https://api.groq.com/openai/v1" })
    expect(cardChange(view(), cloud, groq, { name: "cloud_api_key", edit: key }).secrets).toEqual({})
    expect(keyToSend(view(), "cloud_api_key", groq, key).typed).toBe("")
  })

  it("is not sent to a half-typed address, and is still there when the address is complete", () => {
    const key = typedAt({ cloud_base_url: "https://ai.example.com/v1" })
    for (const text of ["https://ai.example.co", "https://ai", "https://", "ai.example.com", "http://ai.example.com/v1", "https://ai.example.com:8443/v1"])
      expect(testBody("cloud", view(), { cloud_base_url: text }, key)?.api_key).toBeUndefined()
    for (const text of ["https://ai.example.com", "https://AI.example.com:443/v2/"])
      expect(testBody("cloud", view(), { cloud_base_url: text }, key)?.api_key).toBe("sk-or")
  })

  it("belongs to the address in force when the card has not changed it", () => {
    const key = typedAt({})
    expect(testBody("cloud", view(), { cloud_base_url: OPENAI_ADDRESS }, key)?.api_key).toBe("sk-or")
    expect(testBody("cloud", view(), groq, key)?.api_key).toBeUndefined()
    // Emptying a field that is not saved changes nothing on the server.
    expect(testBody("cloud", view(), { cloud_base_url: "" }, key)?.api_key).toBe("sk-or")
  })

  it("does not go to an address that only the server knows, not even when it was typed after going back to it", () => {
    const v = withSettings({ cloud_base_url: "https://openrouter.ai/api/v1" }, { sources: { cloud_base_url: "saved" }, environment: ["cloud_base_url"] })
    const handedBack: Edits = { cloud_base_url: "" }
    const secrets = (edits: Edits, edit: KeyEdit) => cardChange(v, cloud, edits, { name: "cloud_api_key", edit }).secrets
    expect(secrets(handedBack, typedAt({}, v))).toEqual({})
    expect(secrets(handedBack, typedAt(handedBack, v))).toEqual({})
    expect(secrets(groq, typedAt(handedBack, v))).toEqual({})
  })

  it("follows the same rule for the local model and for memory indexing", () => {
    const v = withSettings({ embedding_base_url: "http://nas:8081/v1" }, { sources: { embedding_base_url: "saved", local_base_url: "saved" } })
    const local = typeKey(v, "local_api_key", {}, NO_KEY_EDIT, "k")
    expect(testBody("local", v, {}, local)?.api_key).toBe("k")
    expect(testBody("local", v, { local_base_url: "http://llm-server:8081/v1" }, local)?.api_key).toBeUndefined()
    const embedder = typeKey(v, "embedding_api_key", {}, NO_KEY_EDIT, "k")
    expect(testBody("embedding", v, {}, embedder)?.api_key).toBe("k")
    expect(testBody("embedding", v, { embedding_base_url: "http://other:8081/v1" }, embedder)?.api_key).toBeUndefined()
    expect(testBody("embedding", v, { embedding_base_url: null }, embedder)?.api_key).toBeUndefined()
    expect(cardChange(v, ["embedding_base_url"], { embedding_base_url: null }, { name: "embedding_api_key", edit: embedder }).secrets).toEqual({})
  })

  it("is not sent to an embedder's address when the cloud provider is chosen instead", () => {
    for (const source of ["saved", "environment"] as const) {
      const v = withSettings({ embedding_base_url: "http://nas:8081/v1" }, { sources: { embedding_base_url: source } })
      const cloudChosen: Edits = { embedding_base_url: null }
      const embedder = typeKey(v, "embedding_api_key", {}, NO_KEY_EDIT, "k")
      expect(testBody("embedding", v, cloudChosen, embedder)).toEqual({ target: "embedding", base_url: OPENAI_ADDRESS })
      const forCloud = typeKey(v, "embedding_api_key", cloudChosen, NO_KEY_EDIT, "k")
      expect(testBody("embedding", v, cloudChosen, forCloud)).toEqual({ target: "embedding", base_url: OPENAI_ADDRESS, api_key: "k" })
      expect(testBody("embedding", v, {}, forCloud)).toEqual({ target: "embedding" })
    }
  })

  it("is tested with the address it was typed for, also when that is unchanged", () => {
    const test = (target: "cloud" | "local" | "embedding", v: ServerView, edits: Edits = {}) =>
      testBody(target, v, edits, typeKey(v, `${target}_api_key`, edits, NO_KEY_EDIT, "k"))
    expect(test("cloud", view())).toEqual({ target: "cloud", base_url: OPENAI_ADDRESS, api_key: "k" })
    expect(test("cloud", withSettings(openrouter as object))).toEqual({ target: "cloud", base_url: "https://openrouter.ai/api/v1", api_key: "k" })
    expect(test("local", view())).toEqual({ target: "local", base_url: "http://llm-server:8080/v1", api_key: "k" })
    expect(test("embedding", withSettings({ embedding_base_url: "http://nas:8081/v1" }))).toEqual({ target: "embedding", base_url: "http://nas:8081/v1", api_key: "k" })
    expect(test("embedding", view(), { embedding_base_url: null })).toEqual({ target: "embedding", base_url: OPENAI_ADDRESS, api_key: "k" })
  })

  describe("is saved together with the address the page shows for it", () => {
    const saved = (name: "cloud_api_key" | "local_api_key" | "embedding_api_key", v: ServerView, edits: Edits = {}) => {
      const address = ({ cloud_api_key: "cloud_base_url", local_api_key: "local_base_url", embedding_api_key: "embedding_base_url" } as const)[name]
      return cardChange(v, [address], edits, { name, edit: typeKey(v, name, edits, NO_KEY_EDIT, "k") })
    }

    it("without saving an address that did not change", () => {
      const fromFile = withSettings(openrouter as object, { sources: { cloud_base_url: "environment" } })
      expect(saved("cloud_api_key", fromFile)).toEqual({
        set: {}, unset: [], secrets: { cloud_api_key: "k" }, secret_addresses: { cloud_api_key: "https://openrouter.ai/api/v1" },
      })
      expect(saved("local_api_key", view()).secret_addresses).toEqual({ local_api_key: "http://llm-server:8080/v1" })
      expect(saved("cloud_api_key", fromFile, groq)).toMatchObject({ set: groq, secret_addresses: { cloud_api_key: "https://api.groq.com/openai/v1" } })
    })

    it("naming the default too, so that the server can notice a change in another tab", () => {
      expect(saved("cloud_api_key", view()).secret_addresses).toEqual({ cloud_api_key: OPENAI_ADDRESS })
      const v = withSettings(openrouter as object, { sources: { cloud_base_url: "saved" }, environment: [] })
      expect(saved("cloud_api_key", v, { cloud_base_url: "" })).toMatchObject({ unset: ["cloud_base_url"], secret_addresses: { cloud_api_key: OPENAI_ADDRESS } })
      expect(saved("embedding_api_key", view()).secret_addresses).toEqual({ embedding_api_key: OPENAI_ADDRESS })
      const elsewhere = withSettings({ ...(openrouter as object), embedding_base_url: "http://nas:8081/v1" }, { sources: { embedding_base_url: "saved" } })
      expect(saved("embedding_api_key", elsewhere, { embedding_base_url: null }).secret_addresses).toEqual({ embedding_api_key: "https://openrouter.ai/api/v1" })
    })

    it("and not at all while an own memory server has no address", () => {
      const own = withSettings({ embedding_base_url: "http://nas:8081/v1" }, { sources: { embedding_base_url: "saved" }, environment: [] })
      for (const v of [own, { ...own, environment: undefined }, view()]) {
        expect(saved("embedding_api_key", v, { embedding_base_url: "" })).not.toHaveProperty("secret_addresses")
        expect(saved("embedding_api_key", v, { embedding_base_url: "" }).secrets).toEqual({})
      }
    })

    it("and no address goes with a key that is removed or left out", () => {
      const change = (edit: KeyEdit, edits: Edits = {}) => cardChange(view(), cloud, edits, { name: "cloud_api_key", edit })
      expect(change({ ...NO_KEY_EDIT, remove: true })).toEqual({ ...nothing, secrets: { cloud_api_key: null } })
      expect(change(typedAt(openrouter), groq)).not.toHaveProperty("secret_addresses")
    })
  })

  it("does not come back after a save whose answer was lost", () => {
    const before = withSettings(openrouter as object, { sources: { cloud_base_url: "saved" } })
    const key = typedAt({}, before)
    // The server stored Groq; the page only learns so by loading the settings again.
    const after = withSettings(groq as object, { sources: { cloud_base_url: "saved" } })
    const kept = keyAfterReload(after, "cloud_api_key", groq, key)
    expect(kept).toEqual(NO_KEY_EDIT)
    expect(cardChange(after, cloud, openrouter, { name: "cloud_api_key", edit: kept })).toEqual({ ...nothing, set: openrouter })
  })

  it("is dropped after loading again when it was part of the lost save, also for the address shown", () => {
    const key = typedAt(groq)
    const after = withSettings(groq as object, { secrets: { cloud_api_key: true, local_api_key: false, embedding_api_key: false } })
    expect(keyAfterReload(after, "cloud_api_key", groq, key, key)).toEqual(NO_KEY_EDIT)
    // What the server has is then shown, whether it is this key or an older one.
    expect(keyField(after, "cloud_api_key", groq, NO_KEY_EDIT)).toMatchObject({ message: "A key is saved.", input: false })
  })

  it("stays after loading again, in an open field, when it was typed after that save for the address shown", () => {
    const sent = typedAt(groq)
    const newer = typeKey(view(), "cloud_api_key", groq, sent, "sk-newer")
    const after = withSettings(groq as object, { secrets: { cloud_api_key: true, local_api_key: false, embedding_api_key: false } })
    const kept = keyAfterReload(after, "cloud_api_key", groq, newer, sent)
    expect(kept).toMatchObject({ typed: "sk-newer", replacing: true })
    expect(keyField(after, "cloud_api_key", groq, kept)).toMatchObject({ input: true, canCancel: true })
    expect(keyAfterReload(after, "cloud_api_key", openrouter, newer, sent)).toEqual(NO_KEY_EDIT)
    // The same in a card that was not saved.
    expect(keyAfterReload(after, "cloud_api_key", groq, sent)).toMatchObject({ typed: "sk-or" })
  })

  it("is no longer about to be removed once the server has none saved", () => {
    const remove = { ...NO_KEY_EDIT, remove: true }
    const has = { cloud_api_key: true, local_api_key: false, embedding_api_key: false }
    const reloaded = (v: ServerView) => keyAfterReload(v, "cloud_api_key", {}, remove)
    for (const v of [view({ secrets: has }), view({ secrets: has, sources: { cloud_api_key: "saved" } }), view({ unreadable: ["cloud_api_key"] }), view({ other_host: ["cloud_api_key"] })])
      expect(reloaded(v)).toBe(remove)
    for (const v of [view(), view({ secrets: has, sources: { cloud_api_key: "environment" } })]) expect(reloaded(v)).toEqual(NO_KEY_EDIT)
  })

  it("never reaches another host, whatever the order of clicks", () => {
    const v = withSettings({ cloud_base_url: "https://openrouter.ai/api/v1" }, { sources: { cloud_base_url: "saved" } })
    const addresses = ["https://api.groq.com/openai/v1", "https://openrouter.ai/api/v1", "https://api.gro", "api.groq.com", "", OPENAI_ADDRESS]
    // The host the server will use, worked out from what is sent and not from the code under test.
    const destination = (edits: Edits) => {
      const change = cardChange(v, cloud, edits)
      if (change.unset.length) return "handed back"
      const address = change.set.cloud_base_url ?? v.settings.cloud_base_url!
      return hostOf(String(address)) ?? String(address)
    }
    let sent = 0
    const walk = (edits: Edits, key: KeyEdit, depth: number) => {
      const saved = cardChange(v, cloud, edits, { name: "cloud_api_key", edit: key }).secrets.cloud_api_key
      const tested = testBody("cloud", v, edits, key)?.api_key
      for (const value of [saved, tested])
        if (value) {
          expect(value).toBe(`key for ${destination(edits)}`)
          sent++
        }
      if (depth === 0) return
      for (const address of addresses) walk({ cloud_base_url: address }, key, depth - 1)
      walk(edits, typeKey(v, "cloud_api_key", edits, key, `key for ${destination(edits)}`), depth - 1)
    }
    walk({}, NO_KEY_EDIT, 4)
    expect(sent).toBeGreaterThan(100)
  })
})

describe("a typed key, for every address, change and order", () => {
  const CARDS = [
    { target: "cloud", name: "cloud_api_key", address: "cloud_base_url", fallback: OPENAI_ADDRESS, presets: CLOUD_PRESETS },
    { target: "local", name: "local_api_key", address: "local_base_url", fallback: "http://llm-server:8080/v1", presets: LOCAL_PRESETS },
    { target: "embedding", name: "embedding_api_key", address: "embedding_base_url", fallback: null, presets: [] },
  ] as const
  type Card = (typeof CARDS)[number]
  const SAVED = "http://saved.example:1/v1"
  const FROM_FILE = "http://file.example:2/v1"
  const TYPED = "http://typed.example:3/v1"
  const CLOUD = "https://openrouter.ai/api/v1"

  /** Each way an address can be in force, with a server that says what the environment file sets and with one that does not. */
  const situations = (card: Card) =>
    [true, false].flatMap((listed) =>
      (["saved", "saved over environment", "environment", "default"] as const).map((source) => {
        const file = source.includes("environment") ? FROM_FILE : null
        const inForce = source.startsWith("saved") ? SAVED : file ?? (card.target === "local" ? card.fallback : null)
        const v = withSettings(
          { ...(card.target === "embedding" ? { cloud_base_url: CLOUD } : {}), [card.address]: inForce },
          { sources: { [card.address]: source.split(" ")[0] as "saved" | "environment" | "default" }, environment: listed ? (file ? [card.address] : []) : undefined },
        )
        return { v, file, inForce, listed, isSaved: source.startsWith("saved"), label: `${card.target}, ${source}, ${listed ? "listed" : "not listed"}` }
      }),
    )
  type Situation = ReturnType<typeof situations>[number]

  /** What can be done to the address, with the address the page then shows, or null when it shows none. */
  const actions = (card: Card, { v, inForce, listed, file, isSaved }: Situation): { label: string; edits: Edits; shown: string | null }[] => {
    const cloudProvider = card.target === "embedding" ? CLOUD : null
    const now = inForce ?? card.fallback ?? cloudProvider
    const emptied = !isSaved ? (inForce ?? card.fallback) : card.target === "cloud" && listed && !file ? OPENAI_ADDRESS : null
    const memory = card.target === "embedding"
    return [
      { label: "nothing", edits: {}, shown: now },
      { label: "typed", edits: { [card.address]: TYPED }, shown: TYPED },
      { label: "half typed", edits: { [card.address]: "typed.exam" }, shown: "typed.exam" },
      { label: "emptied", edits: { [card.address]: "" }, shown: emptied },
      { label: "handed back", edits: memory ? handBackEmbedder(v, {}) : { [card.address]: "" }, shown: memory && !(listed && file) ? CLOUD : emptied },
      ...card.presets.map((p) => ({
        label: p.id,
        edits: { [card.address]: chooseProvider([...card.presets], v, card.address as "cloud_base_url" | "local_base_url", {}, p.id) },
        shown: p.id === "custom" ? now : (p.baseUrl ?? OPENAI_ADDRESS),
      })),
      ...(memory ? [{ label: "own server", edits: chooseEmbedder(v, {}, true), shown: inForce }, { label: "cloud provider", edits: chooseEmbedder(v, {}, false), shown: CLOUD }] : []),
    ]
  }

  const host = (address: string | null) => address && (hostOf(address) ?? address)

  const cases = CARDS.flatMap((card) =>
    situations(card).flatMap((situation) => {
      const all = actions(card, situation)
      return all.flatMap((action) =>
        (["before", "after"] as const).map((order) => ({
          card, situation, action, order,
          typedFor: order === "before" ? all[0].shown : action.shown,
          label: `${situation.label}: key typed ${order} "${action.label}"`,
        })),
      )
    }),
  )

  it("is left out or sent with the address it was typed for, by Save and by Test", () => {
    for (const { card, situation: { v, file }, action, order, typedFor, label } of cases) {
      const name: SecretName = card.name
      const edit = typeKey(v, name, order === "before" ? {} : action.edits, NO_KEY_EDIT, "k")
      const change = cardChange(v, [card.address], action.edits, { name, edit })
      const test = testBody(card.target, v, action.edits, edit)
      const belongs = typedFor !== null && host(typedFor) === host(action.shown)

      expect(change.secrets, label).toEqual(belongs ? { [name]: "k" } : {})
      expect(host(change.secret_addresses?.[name] ?? null), label).toBe(belongs ? host(typedFor) : null)
      expect(test?.api_key === undefined || belongs, label).toBe(true)
      expect(host((test?.api_key && test.base_url) || null), label).toBe(test?.api_key ? host(typedFor) : null)

      // The server refuses a key unless its address is on the host in force after the change.
      const after = change.set[card.address] ?? (change.unset.length ? file : v.settings[card.address]) ?? card.fallback ?? CLOUD
      const lands = belongs && host(change.secret_addresses![name]!) === host(String(after))
      if (lands) expect(host(String(after)), label).toBe(host(typedFor))
      // Only one choice does not take effect: the cloud provider, while the environment file sets an embedder address.
      const overruled = card.target === "embedding" && file !== null && action.shown === CLOUD
      expect(lands, label).toBe(belongs && !overruled)
    }
  })

  it("covers both outcomes in every card", () => {
    for (const card of CARDS) {
      const sent = cases.filter((c) => c.card === card && c.typedFor !== null && host(c.typedFor) === host(c.action.shown))
      expect(sent.length).toBeGreaterThan(10)
      expect(sent.length).toBeLessThan(cases.filter((c) => c.card === card).length - 10)
    }
  })
})

describe("keyField", () => {
  const secrets = { cloud_api_key: true, local_api_key: false, embedding_api_key: false }
  const saved = view({ secrets })
  const at = (address?: string): Edits => (address === undefined ? {} : { cloud_base_url: address })
  const field = (v: ServerView, address?: string, edit = NO_KEY_EDIT) => keyField(v, "cloud_api_key", at(address), edit)

  it("asks for a key when none is saved", () =>
    expect(field(view())).toEqual({ message: null, warning: false, input: true, disabled: false, canReplace: false, canRemove: false, canCancel: false }))

  it("offers to replace or remove a saved key", () => {
    const expected = { message: "A key is saved.", warning: false, input: false, disabled: false, canReplace: true, canRemove: true, canCancel: false }
    expect(field(saved)).toEqual(expected)
    expect(field(view({ secrets, sources: { cloud_api_key: "saved" } }))).toEqual(expected)
  })

  it("opens the field to replace it", () =>
    expect(field(saved, undefined, { ...NO_KEY_EDIT, replacing: true })).toMatchObject({ message: "A key is saved.", input: true, canCancel: true }))

  it("says when the key can no longer be read", () =>
    expect(field(view({ unreadable: ["cloud_api_key"], sources: { cloud_api_key: "none" } }))).toMatchObject({
      message: "The saved key can no longer be read. Enter it again.",
      warning: true,
      input: true,
      canRemove: true,
    }))

  const other = "The saved key belongs to another address. Enter the key for this one."

  it("says when the key belongs to another address", () =>
    expect(field(view({ other_host: ["cloud_api_key"] }))).toMatchObject({ message: other, warning: true, input: true }))

  it("says so before saving, when the chosen address is on another host", () => {
    expect(field(saved, "https://openrouter.ai/api/v1")).toMatchObject({ message: other, input: true })
    expect(field(saved, OPENAI_ADDRESS)).toMatchObject({ message: "A key is saved." })
    expect(field(saved, "https://api.openai.com/v2")).toMatchObject({ message: "A key is saved." })
  })

  it("does not guess while the address is empty", () => {
    expect(field(saved, "")).toMatchObject({ message: "A key is saved." })
    expect(field(view({ secrets, sources: { cloud_base_url: "saved" } }), "")).toMatchObject({ message: "A key is saved." })
  })

  it("takes no key while the page does not know the address", () => {
    const back = view({ sources: { cloud_base_url: "saved" }, environment: ["cloud_base_url"] })
    const wait = { message: "Save first, then enter the key.", input: true, disabled: true }
    expect(field(back, "")).toMatchObject(wait)
    expect(field(back, "", typeKey(back, "cloud_api_key", {}, NO_KEY_EDIT, "k"))).toMatchObject(wait)
    expect(field({ ...back, environment: [] }, "")).toMatchObject({ message: null, disabled: false })
    const kept = { ...back, secrets }
    expect(field(kept, "")).toMatchObject({ message: "A key is saved.", input: false, canReplace: false, canRemove: true })
    expect(field(kept, "", { ...NO_KEY_EDIT, replacing: true })).toMatchObject({ input: true, disabled: true })
    // An own memory server without an address: the address comes first, and there is nothing to save yet.
    expect(keyField(view(), "embedding_api_key", { embedding_base_url: "" }, NO_KEY_EDIT)).toMatchObject({ message: null, disabled: true })
  })

  it("does not ask for a key while the field is off, and still lets a saved one be removed", () => {
    const back = view({ sources: { cloud_base_url: "saved" }, environment: ["cloud_base_url"] })
    const wait = { message: "Save first, then enter the key.", warning: false, input: true, disabled: true }
    expect(field({ ...back, unreadable: ["cloud_api_key"] }, "")).toMatchObject({ ...wait, canRemove: true })
    expect(field({ ...back, other_host: ["cloud_api_key"] }, "")).toMatchObject({ ...wait, canRemove: true })
    expect(field({ ...back, secrets }, "", { ...NO_KEY_EDIT, replacing: true })).toMatchObject({ ...wait, canCancel: true })
    const noAddress = { ...view(), other_host: ["embedding_api_key"] }
    expect(keyField(noAddress, "embedding_api_key", { embedding_base_url: "" }, NO_KEY_EDIT)).toMatchObject({ message: null, disabled: true })
  })

  it("says that a removed key goes when the card is saved", () =>
    expect(field(saved, undefined, { ...NO_KEY_EDIT, remove: true })).toMatchObject({
      message: "The key is removed when you save.",
      input: false,
      canRemove: false,
      canCancel: true,
    }))

  it("says when the key comes from the environment file, which this page cannot remove", () => {
    const fromFile = view({ secrets, sources: { cloud_api_key: "environment" } })
    const message = "A key from the environment file is used."
    expect(field(fromFile)).toMatchObject({ message, warning: false, input: false, canReplace: true, canRemove: false })
    expect(field(fromFile, undefined, { ...NO_KEY_EDIT, replacing: true })).toMatchObject({ message, input: true, canCancel: true })
    // It is in use, whatever became of a saved one.
    expect(field({ ...fromFile, other_host: ["cloud_api_key"] })).toMatchObject({ message, warning: false })
    // It does not follow to another host.
    expect(field(fromFile, "https://api.groq.com/openai/v1")).toMatchObject({ message: null, input: true, canReplace: false })
  })

  it("says when the memory server is sent the cloud provider's key, which is not its own to remove", () => {
    const lent = withSettings(
      { embedding_base_url: "http://nas:8081/v1" },
      { secrets: { ...secrets, embedding_api_key: true }, sources: { embedding_api_key: "cloud", embedding_base_url: "environment" } },
    )
    const embedder = (edits: Edits, edit = NO_KEY_EDIT) => keyField(lent, "embedding_api_key", edits, edit)
    const message = "The cloud provider's key is used here."
    expect(embedder({})).toMatchObject({ message, warning: false, input: false, canReplace: true, canRemove: false })
    expect(embedder({}, { ...NO_KEY_EDIT, replacing: true })).toMatchObject({ message, input: true, canCancel: true })
    expect(embedder({ embedding_base_url: "http://other:8081/v1" })).toMatchObject({ message: null, input: true })
    expect(unusedEmbedderKey(lent, NO_KEY_EDIT)).toBeNull()
  })

  it("says why a key that was typed for another address is gone from the field", () => {
    const key = typeKey(view(), "cloud_api_key", {}, NO_KEY_EDIT, "sk-1")
    expect(field(view(), undefined, key)).toMatchObject({ message: null })
    expect(field(view(), "https://api.groq.com/openai/v1", key)).toMatchObject({
      message: "The key you typed is for another address. Enter the key for this one.",
      warning: true,
      input: true,
    })
  })
})

describe("sourceNote", () => {
  const note = (v: ServerView, edits: Edits = {}) => sourceNote(v, "cloud_model", cardChange(v, ["cloud_model"], edits))

  it("names the environment file until the value is changed", () => {
    const v = view({ sources: { cloud_model: "environment" } })
    expect(note(v)).toEqual({ text: "From the environment file" })
    expect(note(v, { cloud_model: "new" })).toBeNull()
    expect(note(view({ sources: { cloud_model: "default" } }))).toBeNull()
  })

  it("offers what a saved value goes back to", () => {
    const covering = view({ sources: { cloud_model: "saved" }, environment: ["cloud_model"] })
    expect(note(covering)).toEqual({ handBack: "Use the environment file" })
    expect(note(covering, { cloud_model: "" })).toEqual({ text: "The environment file applies after you save." })
    const alone = view({ sources: { cloud_model: "saved" }, environment: ["local_model"] })
    expect(note(alone)).toEqual({ handBack: "Use the default" })
    expect(note(alone, { cloud_model: "" })).toEqual({ text: "The default applies after you save." })
  })

  it("offers the environment file where an older server does not say what it sets", () =>
    expect(note(view({ sources: { cloud_model: "saved" } }))).toEqual({ handBack: "Use the environment file" }))

  it("says how to hide the estimate when a price is set in the environment file", () => {
    const v = withSettings({ price_in_per_m: 2 }, { sources: { price_in_per_m: "environment" } })
    const text = "Set in the environment file. Remove it there to hide the estimate."
    expect(sourceNote(v, "price_in_per_m", nothing)).toEqual({ text })
    expect(sourceNote(v, "price_in_per_m", cardChange(v, ["price_in_per_m"], { price_in_per_m: "" }))).toEqual({ text })
  })
})

describe("providerChoice", () => {
  const saved = withSettings({ cloud_base_url: "https://openrouter.ai/api/v1" }, { sources: { cloud_base_url: "saved" }, environment: ["cloud_base_url"] })
  const choice = (v: ServerView, edits: Edits = {}, custom = false) => providerChoice(CLOUD_PRESETS, v, "cloud_base_url", edits, custom)

  it("follows the address, unless Custom was chosen", () => {
    expect(choice(saved)).toMatchObject({ selected: { id: "openrouter" }, options: CLOUD_PRESETS, canType: false })
    expect(choice(saved, { cloud_base_url: "https://api.groq.com/openai/v1" })).toMatchObject({ selected: { id: "groq" } })
    expect(choice(saved, {}, true)).toMatchObject({ selected: { id: "custom" }, canType: true })
  })

  it("names the environment file, not Custom, while the address goes back to it", () => {
    for (const custom of [false, true]) {
      const pending = choice(saved, { cloud_base_url: "" }, custom)
      expect(pending.selected.label).toBe("From the environment file")
      expect(pending.options).toHaveLength(CLOUD_PRESETS.length + 1)
      expect(pending.options).toContain(pending.selected)
      expect(pending.canType).toBe(true)
    }
    expect(choice({ ...saved, environment: [] }, { cloud_base_url: "" }).selected.label).toBe("The default")
  })

  it("turns a choice into an address", () => {
    const chosen = (id: string, edits: Edits = {}) => chooseProvider(CLOUD_PRESETS, saved, "cloud_base_url", edits, id)
    expect(chosen("groq")).toBe("https://api.groq.com/openai/v1")
    expect(chosen("openai")).toBe(OPENAI_ADDRESS)
    expect(chosen("custom", { cloud_base_url: "https://api.groq.com/openai/v1" })).toBe("https://api.groq.com/openai/v1")
    expect(chosen("custom", { cloud_base_url: "" })).toBe("https://openrouter.ai/api/v1")
    expect(chooseProvider(LOCAL_PRESETS, view(), "local_base_url", {}, "ollama")).toBe("http://host.docker.internal:11434/v1")
  })
})

describe("memory indexing", () => {
  const own = withSettings({ embedding_base_url: "http://nas:8081/v1" }, { sources: { embedding_base_url: "saved" }, environment: [] })
  const fromFile = withSettings({ embedding_base_url: "http://embed:1/v1" }, { sources: { embedding_base_url: "environment" } })

  it("shows the embedder in force until another is chosen", () => {
    expect(memoryChoice(view(), {})).toEqual({ own: false, incomplete: false, environmentWins: false })
    expect(memoryChoice(own, {})).toEqual({ own: true, incomplete: false, environmentWins: false })
    expect(memoryChoice(own, { embedding_base_url: null })).toMatchObject({ own: false, incomplete: false })
  })

  it("is incomplete while an own server has no address, also when one was saved", () => {
    expect(memoryChoice(view(), chooseEmbedder(view(), {}, true))).toMatchObject({ own: true, incomplete: true })
    expect(memoryChoice(view(), { embedding_base_url: " " })).toMatchObject({ own: true, incomplete: true })
    expect(memoryChoice(view(), { embedding_base_url: "http://nas:8081" })).toMatchObject({ own: true, incomplete: false })
    expect(memoryChoice(own, { embedding_base_url: "" })).toMatchObject({ own: true, incomplete: true })
    expect(memoryChoice({ ...own, environment: undefined }, { embedding_base_url: "" })).toMatchObject({ own: true, incomplete: true })
    for (const v of [own, view()]) expect(testBody("embedding", v, { embedding_base_url: "" }, NO_KEY_EDIT)).toBeNull()
    // There the environment file's address takes over.
    expect(memoryChoice({ ...own, environment: ["embedding_base_url"] }, { embedding_base_url: "" })).toMatchObject({ own: true, incomplete: false })
    expect(memoryChoice(fromFile, { embedding_base_url: "" })).toMatchObject({ own: true, incomplete: false })
  })

  it("goes back to the cloud provider where the environment file sets no address", () => {
    const edits: Edits = { embedding_model: "m", embedding_base_url: "http://other/v1" }
    expect(handBackEmbedder(own, edits)).toEqual({ embedding_base_url: null })
    expect(handBackEmbedder({ ...own, environment: ["embedding_base_url"] }, edits)).toEqual({ embedding_model: "m", embedding_base_url: "" })
    // An emptied address is not on its way back: the button stays.
    const emptied = cardChange(own, ["embedding_base_url"], { embedding_base_url: "" })
    expect(sourceNote(own, "embedding_base_url", emptied)).toEqual({ handBack: "Use the default" })
  })

  it("knows when the environment file keeps its own address", () => {
    expect(memoryChoice(fromFile, {})).toMatchObject({ environmentWins: true })
    expect(memoryChoice({ ...own, environment: ["embedding_base_url"] }, {})).toMatchObject({ environmentWins: true })
  })

  it("chooses by unsetting the address, and keeps the other fields", () => {
    const edits: Edits = { embedding_model: "m", embedding_base_url: "http://other/v1" }
    expect(chooseEmbedder(own, edits, false)).toEqual({ embedding_base_url: null })
    expect(chooseEmbedder(own, { embedding_model: null, embedding_base_url: null }, true)).toEqual({})
    expect(chooseEmbedder(view(), edits, false)).toEqual({})
    expect(chooseEmbedder(view(), { embedding_model: "m" }, true)).toEqual({ embedding_model: "m", embedding_base_url: "" })
  })

  it("warns after a save that the environment file's address still applies", () => {
    expect(memorySaved(false, view())).toEqual({ ok: true, text: "Saved." })
    expect(memorySaved(true, own)).toEqual({ ok: true, text: "Saved." })
    expect(memorySaved(false, fromFile)).toEqual({
      ok: false,
      text: "The environment file sets an address for memory indexing. Remove it there to use the cloud provider.",
    })
  })

  it("lets a saved embedder key be removed while the cloud provider is chosen", () => {
    const removable = { message: "A key for your own server is saved.", input: false, disabled: false, canReplace: false, canRemove: true, warning: false, canCancel: false }
    const secrets = { cloud_api_key: false, local_api_key: false, embedding_api_key: true }
    expect(unusedEmbedderKey(view({ other_host: ["embedding_api_key"] }), NO_KEY_EDIT)).toEqual(removable)
    expect(unusedEmbedderKey(view({ unreadable: ["embedding_api_key"] }), NO_KEY_EDIT)).toEqual(removable)
    expect(unusedEmbedderKey(view({ secrets }), NO_KEY_EDIT)).toEqual(removable)
    expect(unusedEmbedderKey(view({ secrets, sources: { embedding_api_key: "environment" } }), NO_KEY_EDIT)).toBeNull()
    expect(unusedEmbedderKey(view(), NO_KEY_EDIT)).toBeNull()
    const remove = { ...NO_KEY_EDIT, remove: true }
    expect(unusedEmbedderKey(own, remove)).toMatchObject({ message: "The key is removed when you save.", canRemove: false, canCancel: true })
    const change = cardChange(own, ["embedding_base_url"], { embedding_base_url: null }, { name: "embedding_api_key", edit: remove })
    expect(change).toEqual({ set: {}, unset: ["embedding_base_url"], secrets: { embedding_api_key: null } })
  })
})

describe("lostAnswer", () => {
  const cloud = ["cloud_base_url", "cloud_model"] as const
  const name = "cloud_api_key"
  const groq: Edits = { cloud_base_url: "https://api.groq.com/openai/v1" }
  const before = withSettings({ cloud_base_url: "https://openrouter.ai/api/v1" }, { sources: { cloud_base_url: "saved" } })
  const has = { cloud_api_key: true, local_api_key: false, embedding_api_key: false }
  const stored = withSettings(groq as object, { sources: { cloud_base_url: "saved", cloud_api_key: "saved" }, secrets: has })
  const typed = (text: string, edits: Edits = groq) => typeKey(before, name, edits, NO_KEY_EDIT, text)
  const say = (after: ServerView, edits: Edits, edit = NO_KEY_EDIT, sent: KeyEdit | null = null, hadKey = false) =>
    lostAnswer(after, cloud, edits, { name, edit, sent, hadKey })

  const HAS_NOW = "No answer from the server. These are the settings it has now."
  const UNSAVED = "No answer from the server. Your changes are not saved yet."
  const KEY = "No answer from the server. Enter the key again if it is missing."
  const UNSAVED_AND_KEY = "No answer from the server. Your changes are not saved yet. Enter the key again if it is missing."

  it("when a new provider and its key were stored: only the key is in doubt", () => {
    const sent = typed("k")
    expect(say(stored, groq, sent, sent)).toBe(KEY)
    const kept = keyAfterReload(stored, name, groq, sent, sent)
    expect(hasChange(cardChange(stored, cloud, groq, { name, edit: kept }))).toBe(false)
  })

  it("when the same save was not stored: the provider is unsaved and the key is needed again", () => {
    const sent = typed("k")
    expect(say(before, groq, sent, sent)).toBe(UNSAVED_AND_KEY)
    const kept = keyAfterReload(before, name, groq, sent, sent)
    expect(cardChange(before, cloud, groq, { name, edit: kept })).toEqual({ ...nothing, set: groq })
  })

  it("when nothing is left and no key was dropped", () => {
    expect(say(stored, groq)).toBe(HAS_NOW)
    expect(lostAnswer(view(), ["allow_registration"], { allow_registration: true })).toBe(HAS_NOW)
  })

  it("when a setting still differs and no key was dropped", () => {
    expect(say(before, groq)).toBe(UNSAVED)
    expect(say(before, { cloud_base_url: "" })).toBe(UNSAVED)
    expect(say(stored, { ...groq, cloud_model: "typed meanwhile" })).toBe(UNSAVED)
    expect(lostAnswer(view(), ["allow_registration"], { allow_registration: false })).toBe(UNSAVED)
  })

  it("when a key is about to be removed", () => {
    const remove = { ...NO_KEY_EDIT, remove: true }
    expect(say(stored, {}, remove)).toBe(UNSAVED)
    expect(say({ ...stored, secrets: { ...has, cloud_api_key: false }, sources: { cloud_base_url: "saved", cloud_api_key: "none" } }, {}, remove)).toBe(HAS_NOW)
  })

  it("when a key was typed after the save", () => {
    expect(say(stored, groq, typed("newer"))).toBe(UNSAVED)
    expect(say(stored, groq, typed("newer"), typed("older"))).toBe(UNSAVED_AND_KEY)
  })

  it("when a key for another address was dropped", () => {
    const other = typed("k", {})
    expect(say(stored, groq, other)).toBe(KEY)
    expect(say(before, groq, other)).toBe(UNSAVED_AND_KEY)
  })

  it("when a key was already saved: the one that is there now may still be the old one", () => {
    const sent = typed("k")
    expect(say(stored, groq, sent, sent, true)).toBe("No answer from the server. Enter the key again to be sure.")
    expect(say(before, groq, sent, sent, true)).toBe("No answer from the server. Your changes are not saved yet. Enter the key again to be sure.")
    expect(say(stored, groq, NO_KEY_EDIT, null, true)).toBe(HAS_NOW)
  })

  it("when an own memory server was chosen and has no address yet", () => {
    const memory = ["embedding_base_url", "embedding_model", "embedding_dims"] as const
    expect(lostAnswer(view(), memory, chooseEmbedder(view(), {}, true))).toBe(UNSAVED)
    expect(lostAnswer(view(), memory, {})).toBe(HAS_NOW)
    const fromFile = withSettings({ embedding_base_url: "http://embed:1/v1" }, { sources: { embedding_base_url: "environment" } })
    expect(lostAnswer(fromFile, memory, { embedding_base_url: "" })).toBe(HAS_NOW)
    // Another card knows nothing of that choice.
    expect(lostAnswer(view(), cloud, {})).toBe(HAS_NOW)
  })
})

describe("testBody", () => {
  it("sends only the target when nothing is changed", () => expect(testBody("cloud", view(), {}, NO_KEY_EDIT)).toEqual({ target: "cloud" }))

  it("sends the unsaved values", () => {
    const edits = { local_base_url: "http://nas:8080/v1/", local_model: "m" }
    const key = typeKey(view(), "local_api_key", edits, NO_KEY_EDIT, " k ")
    expect(testBody("local", view(), edits, key)).toEqual({ target: "local", base_url: "http://nas:8080/v1", model: "m", api_key: "k" })
  })

  it("cannot test a value that only the server knows, or a key that is about to go", () => {
    const v = view({ sources: { cloud_model: "saved" } })
    expect(testBody("cloud", v, { cloud_model: "" }, NO_KEY_EDIT)).toBeNull()
    expect(testBody("cloud", v, {}, { ...NO_KEY_EDIT, remove: true })).toBeNull()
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

describe("choosing the cloud provider for the memory", () => {
  const keys = ["embedding_base_url", "embedding_model", "embedding_dims"] as const
  const settings = { embedding_base_url: "http://nas:8081/v1", embedding_model: "bge", embedding_dims: 768 }

  it("leaves nothing of the own server behind", () => {
    const own = withSettings(settings, { sources: { embedding_base_url: "saved", embedding_model: "saved", embedding_dims: "saved" } })
    const edits = chooseEmbedder(own, { embedding_model: "typed" }, false)
    expect(cardChange(own, keys, edits)).toEqual({ ...nothing, unset: [...keys] })
    expect(chooseEmbedder(own, edits, true)).toEqual({})
  })

  it("leaves what the environment file sets to it", () => {
    const own = withSettings(settings, { sources: { embedding_base_url: "saved", embedding_model: "environment", embedding_dims: "environment" } })
    expect(chooseEmbedder(own, { embedding_dims: "9" }, false)).toEqual({ embedding_base_url: null })
  })
})

describe("a key that was typed for an address that has changed since", () => {
  it("is asked for again, for the address it goes to now", () => {
    const text = (host: string) => `The address was changed somewhere else and is now ${host}. Enter the key for ${host}.`
    expect(addressChanged(withSettings({ cloud_base_url: "https://api.groq.com/openai/v1" }), "cloud_api_key", {})).toBe(text("api.groq.com"))
    expect(addressChanged(view(), "cloud_api_key", {})).toBe(text("api.openai.com"))
    expect(addressChanged(view(), "local_api_key", {})).toBe(text("llm-server:8080"))
    expect(addressChanged(view(), "embedding_api_key", { embedding_base_url: "" })).toBeNull()
  })
})

describe("testLine", () => {
  it("describes an answer the way the AI Preferences tab does", () => {
    const passed = { ok: true, host: "gpu.lan:8000", model: "m", latency_ms: 40 }
    for (const json_schema of [true, null, undefined]) expect(testLine({ ...passed, json_schema })).toBe("✓ gpu.lan:8000 answered in 40 ms.")
    expect(testLine({ ...passed, json_schema: false })).toBe("✓ gpu.lan:8000 answered in 40 ms. Answers may need a second try with this model.")
    expect(testLine({ ...passed, model_found: false })).toBe("✓ gpu.lan:8000 answered in 40 ms. The model name is not in the server's list.")
    expect(testLine({ ok: false, error: "refused" })).toBe("✗ refused")
    expect(testLine({ ok: false })).toBe("✗ no answer")
  })

  it("names no host when an older server does not say it", () => expect(testLine({ ok: true, latency_ms: 12, dims: 768 })).toBe("✓ The server answered in 12 ms."))
})

describe("testNote", () => {
  const note = "The saved key belongs to another address."
  it("is left out when the server answered: it needs no key then", () => {
    expect(testNote({ ok: true, note })).toBeNull()
    expect(testNote({ ok: true })).toBeNull()
  })
  it("is not repeated under a failed one, whose error begins with it", () => {
    expect(testNote({ ok: false, note, error: `${note} 401` })).toBeNull()
    expect(testNote({ ok: false, note, error: "401" })).toBe(note)
  })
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
    const { calls, impl } = answering(view())
    expect(await loadServerSettings(impl)).toEqual(view())
    expect(calls[0][0]).toMatch(/^\/api\/server\/settings\?/)
    expect(calls[0][1]?.cache).toBe("no-store")
    expect(await loadServerSettings(answering({ detail: "Not Found" }, 404).impl)).toBeNull()
    expect(await loadServerSettings(answering("<html>").impl)).toBeNull()
    expect(await loadServerSettings(answering({ ok: true }).impl)).toBeNull()
    expect(await loadServerSettings(down)).toBeNull()
  })

  it("saves a change and returns the settings now in force", async () => {
    const { calls, impl } = answering(view())
    const change = { set: { cloud_model: "m" }, unset: ["price_in_per_m" as const], secrets: { cloud_api_key: "sk-1" } }
    expect(await saveServerSettings(change, impl)).toEqual({ view: view(), error: null, outcome: "saved" })
    const [url, init] = calls[0]
    expect(url).toBe("/api/server/settings")
    expect(init?.method).toBe("PATCH")
    expect(JSON.parse(init?.body as string)).toEqual(change)
  })

  it("passes on the server's message", async () => {
    const refused = answering({ detail: "embedding_dims must be from 1 to 8192" }, 422).impl
    expect(await saveServerSettings(nothing, refused)).toEqual({ view: null, error: "embedding_dims must be from 1 to 8192", outcome: "refused" })
    const listed = answering({ detail: [{ msg: "Input should be a string" }] }, 422).impl
    expect(await saveServerSettings(nothing, listed)).toEqual({ view: null, error: "Input should be a string", outcome: "refused" })
  })

  it("tells a lost answer from a refusal: the save may have taken effect", async () => {
    const lost = { view: null, error: "No answer from the server.", outcome: "lost" }
    expect(await saveServerSettings(nothing, down)).toEqual(lost)
    expect(await saveServerSettings(nothing, answering("oops", 500).impl)).toEqual(lost)
    expect(await saveServerSettings(nothing, answering({ detail: "Internal error" }, 503).impl)).toEqual(lost)
    for (const status of [200, 403, 413]) expect(await saveServerSettings(nothing, answering("<html>proxy</html>", status).impl)).toEqual(lost)
    expect(await saveServerSettings(nothing, answering({ ok: true }).impl)).toEqual(lost)
  })

  it("passes on that the address was changed somewhere else", async () => {
    const elsewhere = "The address was changed somewhere else. Load the page again and enter the key again."
    expect(await saveServerSettings(nothing, answering({ detail: elsewhere }, 409).impl)).toEqual({ view: null, error: elsewhere, outcome: "changed" })
  })

  it("turns a refused test into a failed one", async () => {
    expect(await runModelTest({ target: "cloud" }, answering({ ok: true, latency_ms: 1 }).impl)).toEqual({ ok: true, latency_ms: 1 })
    const own = answering({ ok: true })
    await runModelTest({}, own.impl)
    expect(own.calls[0][1]?.body).toBe("{}")
    expect(await runModelTest({ target: "cloud" }, answering({ detail: "Too many requests" }, 429).impl)).toEqual({ ok: false, error: "Too many requests" })
    const page = answering("<html>Bad gateway</html>", 502).impl
    expect(await runModelTest({ target: "cloud" }, page)).toEqual({ ok: false, error: "The test could not be run." })
    expect(await runModelTest({ target: "cloud" }, down)).toEqual({ ok: false, error: "Could not reach the backend." })
  })
})
