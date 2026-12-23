import { describe, expect, it } from "vitest"
import { type AIConfig, aiChoice, choiceStatus, cloudNote, fallbackNote, isPending, pausedNote, serverLine } from "./aiChoice"
import { edit, learned, NOT_LOADED, sending } from "./savedPreferences"

const config = (over: Partial<AIConfig> = {}): AIConfig => ({
  host: "api.openai.com",
  chat_model: "gpt-4o-mini",
  is_local: false,
  cloud_available: true,
  cloud_model: "gpt-4o-mini",
  server_defaults: { local_base_url: "http://llm-server:8080/v1", local_model: "smart-diary-slm", use_local: false, fallback: true },
  ...over,
})
const byDefault = (defaults: AIConfig["server_defaults"]) => config({ server_defaults: { ...config().server_defaults, ...defaults } })

describe("aiChoice", () => {
  it("is what the person saved", () => {
    expect(aiChoice({ ai_mode: "local", local_llm_fallback: false }, config())).toEqual({ mode: "local", fallback: false })
    expect(aiChoice({ ai_mode: "cloud" }, byDefault({ use_local: true }))).toEqual({ mode: "cloud", fallback: true })
  })

  it("is the server's default until the person chooses", () => {
    expect(aiChoice({}, config())).toEqual({ mode: "cloud", fallback: true })
    expect(aiChoice(null, byDefault({ use_local: true, fallback: false }))).toEqual({ mode: "local", fallback: false })
  })

  it("is not known without a saved choice and without the server's default", () => {
    expect(aiChoice({}, null)).toEqual({ mode: null, fallback: null })
    expect(aiChoice({ ai_mode: "local" }, null)).toEqual({ mode: "local", fallback: null })
    expect(aiChoice({ local_llm_fallback: false }, null)).toEqual({ mode: null, fallback: false })
    expect(aiChoice({}, config({ server_defaults: undefined }))).toEqual({ mode: null, fallback: null })
  })
})

describe("isPending", () => {
  const local = { mode: "local", fallback: true } as const
  const cloud = { mode: "cloud", fallback: true } as const

  it("while another model or fallback is chosen than the saved one", () => {
    expect(isPending(local, cloud)).toBe(true)
    expect(isPending({ ...local, fallback: false }, local)).toBe(true)
    expect(isPending(local, local)).toBe(false)
  })

  it("not for the fallback of someone who uses the cloud model", () => expect(isPending({ ...cloud, fallback: false }, cloud)).toBe(false))
})

describe("choiceStatus", () => {
  const status = (prefs: typeof NOT_LOADED, known: AIConfig | null = config(), unread = false) =>
    choiceStatus(prefs, aiChoice({ ...prefs.server, ...prefs.edits }, known), aiChoice(prefs.server, known), unread)
  const local = learned(NOT_LOADED, { ai_mode: "local" })

  it("follows the two keys the choice is made of", () => {
    expect(status(NOT_LOADED)).toBe("not loaded")
    expect(status(local)).toBe("saved")
    expect(status(edit(local, "ai_mode", "cloud"))).toBe("open")
    expect(status(sending(edit(local, "local_llm_fallback", false)))).toBe("unknown")
    expect(status(sending(edit(local, "pause_ai", true)))).toBe("saved")
  })

  it("is unchecked while the preferences cannot be read, or a part of the choice is not known", () => {
    expect(status(local, config(), true)).toBe("unchecked")
    expect(status(local, null)).toBe("unchecked")
    expect(status(learned(NOT_LOADED, {}), null)).toBe("unchecked")
    expect(status(edit(learned(NOT_LOADED, {}), "ai_mode", "local"), null)).toBe("unchecked")
    expect(status(learned(NOT_LOADED, { ai_mode: "local", local_llm_fallback: false }), null)).toBe("saved")
    expect(status(learned(NOT_LOADED, { ai_mode: "cloud" }), null)).toBe("saved")
    expect(status(edit(local, "ai_mode", "cloud"), null)).toBe("open")
  })

  it("is saved when the default is chosen by name: the diary goes to the same place", () =>
    expect(status(edit(learned(NOT_LOADED, {}), "ai_mode", "cloud"))).toBe("saved"))
})

describe("cloudNote", () => {
  it("speaks of the cloud model only as the current answer describes it", () => {
    expect(cloudNote(config())).toBe("Analyses, chat, weekly reviews, reset scripts and decisions use the cloud model configured on the server (gpt-4o-mini).")
    expect(cloudNote(config({ cloud_available: false }))).toBe("No cloud model is configured on this server.")
    expect(cloudNote(null)).toBeNull()
    expect(cloudNote(undefined)).toBeNull()
    expect(cloudNote(config({ cloud_available: undefined }))).toBeNull()
  })
})

describe("the notes of the fallback switch", () => {
  it("say what it does, or that its position is not known", () => {
    for (const fallback of [true, false]) {
      expect(fallbackNote(config(), fallback)).toBe("When this is on: when the local model fails or returns unusable output, the same request is sent to gpt-4o-mini.")
    }
    expect(fallbackNote(config({ cloud_model: undefined }), true)).toMatch(/is sent to the cloud model\.$/)
    expect(fallbackNote(config({ cloud_available: false }), true)).toBe("No cloud model is configured on this server, so there is nothing to fall back to.")
    for (const fallback of [true, false, null]) {
      expect(fallbackNote(undefined, fallback)).toBe("Checking…")
      expect(fallbackNote(null, fallback)).toBe("Could not check whether the cloud is used as a fallback.")
    }
    expect(fallbackNote(config({ server_defaults: undefined }), null)).toBe("Could not check whether the cloud is used as a fallback.")
  })

  it("say when the owner has to choose a server first", () => {
    const paused = config({ fallback_paused: true })
    expect(fallbackNote(paused, true)).toBe("Paused. When the local model fails, the request is not sent to the cloud.")
    expect(pausedNote(paused, true)).toBe("The cloud is not used as a fallback until the owner has chosen an address and a model under Server.")
    for (const off of [false, null]) expect(pausedNote(paused, off)).toBeNull()
    for (const other of [config({ fallback_paused: false }), config(), null, undefined]) expect(pausedNote(other, true)).toBeNull()
  })

  it("never say that a request goes to the cloud while the server has not said so", () => {
    for (const unknown of [undefined, null]) {
      for (const fallback of [true, false, null]) {
        expect([fallbackNote(unknown, fallback), pausedNote(unknown, fallback), cloudNote(unknown)].join(" ")).not.toMatch(/is sent to|use the cloud model/)
      }
    }
  })

  it("never say that a request goes to the cloud while the fallback is paused", () => {
    for (const cloud_available of [true, false, undefined]) {
      for (const fallback of [true, false, null]) {
        const paused = config({ fallback_paused: true, cloud_available, is_local: true, host: "llm-server:8080", chat_model: "m" })
        const texts = [fallbackNote(paused, fallback), pausedNote(paused, fallback), serverLine(paused, "local", "local")].join(" ")
        expect(texts).not.toMatch(/is sent to|gpt-4o-mini/)
      }
    }
  })
})

describe("serverLine", () => {
  it("names the server in use", () => {
    expect(serverLine(config(), "cloud", "cloud")).toBe("Server: api.openai.com · gpt-4o-mini")
    expect(serverLine(config({ host: "llm-server:8080", chat_model: "m", is_local: true }), "local", "local")).toBe("Server: llm-server:8080 · m")
  })

  it("names the server that is really used when the local address is unusable", () =>
    expect(serverLine(config(), "local", "local")).toBe("Server: api.openai.com · gpt-4o-mini"))

  it("names the local server before that choice is saved, without a login in its address", () => {
    expect(serverLine(config(), "local", "cloud")).toBe("Server: llm-server:8080 · smart-diary-slm")
    expect(serverLine(byDefault({ local_base_url: "http://me:secret@nas:8080/v1" }), "local", "cloud")).toBe("Server: nas:8080 · smart-diary-slm")
    expect(serverLine(byDefault({ local_base_url: "nonsense" }), "local", "cloud")).toBeNull()
    expect(serverLine(byDefault({ local_base_url: null }), "local", "cloud")).toBeNull()
  })

  it("never names the local server for the cloud model", () =>
    expect(serverLine(config({ host: "llm-server:8080", is_local: true }), "cloud", "local")).toBeNull())

  it("names none while no cloud model is configured", () => expect(serverLine(config({ cloud_available: false }), "cloud", "cloud")).toBeNull())
})
