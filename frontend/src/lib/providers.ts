export type Preset = { id: string; label: string; baseUrl: string | null; needsKey: boolean; hint: string }

/** Where the server goes when no cloud address is set. */
export const OPENAI_ADDRESS = "https://api.openai.com/v1"

const CUSTOM: Preset = {
  id: "custom",
  label: "Custom",
  baseUrl: null,
  needsKey: false,
  hint: "Any server that speaks the OpenAI API. The address usually ends in /v1.",
}

export const CLOUD_PRESETS: Preset[] = [
  { id: "openai", label: "OpenAI", baseUrl: null, needsKey: true, hint: "Needs an API key from OpenAI." },
  { id: "openrouter", label: "OpenRouter", baseUrl: "https://openrouter.ai/api/v1", needsKey: true, hint: "Needs an API key from OpenRouter." },
  { id: "groq", label: "Groq", baseUrl: "https://api.groq.com/openai/v1", needsKey: true, hint: "Needs an API key from Groq." },
  { id: "gemini", label: "Google Gemini", baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai", needsKey: true, hint: "Needs a Gemini API key from Google." },
  CUSTOM,
]

export const LOCAL_PRESETS: Preset[] = [
  { id: "bundled", label: "Bundled server", baseUrl: "http://llm-server:8080/v1", needsKey: false, hint: "The llama.cpp server that comes with Notebook." },
  { id: "ollama", label: "Ollama", baseUrl: "http://host.docker.internal:11434/v1", needsKey: false, hint: "Ollama on the machine that runs Notebook. If it cannot be reached, choose Custom and enter that machine's address." },
  { id: "lmstudio", label: "LM Studio", baseUrl: "http://host.docker.internal:1234/v1", needsKey: false, hint: "LM Studio on the machine that runs Notebook. If it cannot be reached, choose Custom and enter that machine's address." },
  CUSTOM,
]

export const trimAddress = (address: string) => address.trim().replace(/\/+$/, "")

/** The host in lower case and always with its port, or null when the address is not a web address. */
export function hostOf(address: string): string | null {
  try {
    const { protocol, hostname, port } = new URL(address)
    return hostname ? `${hostname}:${port || (protocol === "https:" ? 443 : 80)}` : null
  } catch {
    return null
  }
}

/** The same address, whatever the case of its host and with or without a trailing slash. */
export function sameAddress(a: string, b: string): boolean {
  const canonical = (address: string) => {
    const trimmed = trimAddress(address)
    return hostOf(trimmed) ? trimAddress(new URL(trimmed).href) : trimmed
  }
  return canonical(a) === canonical(b)
}

/** The preset a saved address belongs to. No address means OpenAI where that is one of the presets. */
export function presetFor(presets: Preset[], baseUrl: string | null): Preset {
  const custom = presets.find((p) => p.id === "custom")!
  const match = presets.find((p) => {
    if (p.id === "custom") return false
    if (p.baseUrl === null) return baseUrl === null || sameAddress(baseUrl, OPENAI_ADDRESS)
    return baseUrl !== null && sameAddress(baseUrl, p.baseUrl)
  })
  return match ?? custom
}
