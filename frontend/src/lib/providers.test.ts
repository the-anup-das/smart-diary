import { describe, expect, it } from "vitest"
import { CLOUD_PRESETS, LOCAL_PRESETS, OPENAI_ADDRESS, hostOf, presetFor, sameAddress } from "./providers"

describe("presetFor", () => {
  it("recognises a saved address", () => expect(presetFor(CLOUD_PRESETS, "https://openrouter.ai/api/v1/").id).toBe("openrouter"))

  it("treats no address as OpenAI", () => expect(presetFor(CLOUD_PRESETS, null).id).toBe("openai"))

  it("recognises OpenAI's own address", () => expect(presetFor(CLOUD_PRESETS, OPENAI_ADDRESS).id).toBe("openai"))

  it("falls back to custom", () => {
    expect(presetFor(CLOUD_PRESETS, "https://example.com/v1").id).toBe("custom")
    expect(presetFor(CLOUD_PRESETS, "").id).toBe("custom")
    expect(presetFor(LOCAL_PRESETS, null).id).toBe("custom")
  })

  it("has exactly one custom preset per list", () => {
    for (const l of [CLOUD_PRESETS, LOCAL_PRESETS]) expect(l.filter(p => p.id === "custom")).toHaveLength(1)
  })

  it("sends each provider's key and text to exactly this address", () => {
    const addresses = (presets: typeof CLOUD_PRESETS) => Object.fromEntries(presets.map((p) => [p.id, p.baseUrl]))
    expect(OPENAI_ADDRESS).toBe("https://api.openai.com/v1")
    expect(addresses(CLOUD_PRESETS)).toEqual({
      openai: null,
      openrouter: "https://openrouter.ai/api/v1",
      groq: "https://api.groq.com/openai/v1",
      gemini: "https://generativelanguage.googleapis.com/v1beta/openai",
      custom: null,
    })
    expect(addresses(LOCAL_PRESETS)).toEqual({
      bundled: "http://llm-server:8080/v1",
      ollama: "http://host.docker.internal:11434/v1",
      lmstudio: "http://host.docker.internal:1234/v1",
      custom: null,
    })
  })

  it("finds every preset by its own address", () => {
    for (const l of [CLOUD_PRESETS, LOCAL_PRESETS])
      for (const p of l) if (p.baseUrl) expect(presetFor(l, p.baseUrl).id).toBe(p.id)
  })
})

describe("addresses", () => {
  it("ignores trailing slashes and the case of the host", () => {
    expect(sameAddress("https://Example.com/v1/", "https://example.com/v1")).toBe(true)
    expect(sameAddress("https://example.com/v1", "https://example.com/v2")).toBe(false)
    expect(sameAddress("", "https://example.com/v1")).toBe(false)
  })

  it("compares hosts with their port", () => {
    expect(hostOf("http://NAS:8080/v1")).toBe("nas:8080")
    expect(hostOf("http://nas:8081/v1")).not.toBe(hostOf("http://nas:8080/v1"))
    expect(hostOf("not an address")).toBeNull()
  })

  it("fills in the port that the scheme stands for", () => {
    expect(hostOf("http://nas")).toBe("nas:80")
    expect(hostOf("https://nas")).toBe("nas:443")
    expect(hostOf("https://nas:443/v1")).toBe(hostOf("https://nas/v1"))
    expect(hostOf("http://nas:443")).toBe(hostOf("https://nas"))
  })
})
