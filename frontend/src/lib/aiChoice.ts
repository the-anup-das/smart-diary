import { keyStatus, type PreferenceState } from "./savedPreferences"

/** What /api/ai/config answers: the route of the person who is signed in, and what the owner set for everyone. */
export type AIConfig = {
  host: string
  chat_model: string
  is_local: boolean
  cloud_available?: boolean
  cloud_model?: string
  /** The person allows the fallback, but it waits for the owner to choose a local server. */
  fallback_paused?: boolean
  server_defaults?: { local_base_url?: string | null; local_model?: string | null; use_local?: boolean; fallback?: boolean }
}
export type AIMode = "cloud" | "local"
/** Null is what is not known. */
export type AIChoice = { mode: AIMode | null; fallback: boolean | null }

/** The model a person uses: their own choice, or else the server's default. */
export function aiChoice(preferences: Record<string, unknown> | null, config: AIConfig | null): AIChoice {
  const prefs = preferences as { ai_mode?: AIMode | null; local_llm_fallback?: boolean | null } | null
  const defaults = config?.server_defaults
  const byDefault = defaults ? (defaults.use_local ? "local" : "cloud") : null
  return { mode: prefs?.ai_mode || byDefault, fallback: prefs?.local_llm_fallback ?? defaults?.fallback ?? null }
}

/** Whether what is chosen on the page sends the diary somewhere else than the saved choice does. */
export const isPending = (chosen: AIChoice, saved: AIChoice) =>
  chosen.mode !== saved.mode || (chosen.mode === "local" && chosen.fallback !== saved.fallback)

/**
 * What the page may say of the choice on screen. It counts as saved when the diary already goes there. "unchecked"
 * when that cannot be told: the last reading of the preferences failed (`unread`), or a default is not known.
 */
export function choiceStatus(prefs: PreferenceState, chosen: AIChoice, saved: AIChoice, unread: boolean): ReturnType<typeof keyStatus> | "unchecked" {
  if (!prefs.server) return "not loaded"
  if ([keyStatus(prefs, "ai_mode"), keyStatus(prefs, "local_llm_fallback")].includes("unknown")) return "unknown"
  if (unread || chosen.mode === null || saved.mode === null) return "unchecked"
  if (chosen.mode === "local" && saved.mode === "local" && (chosen.fallback === null || saved.fallback === null)) return "unchecked"
  return isPending(chosen, saved) ? "open" : "saved"
}

/** What the cloud choice means, or null while the server has not said whether there is a cloud model. */
export function cloudNote(config: AIConfig | null | undefined): string | null {
  if (config?.cloud_available === undefined) return null
  if (!config.cloud_available) return "No cloud model is configured on this server."
  return `Analyses, chat, weekly reviews, reset scripts and decisions use the cloud model configured on the server${config.cloud_model ? ` (${config.cloud_model})` : ""}.`
}

/** What stands under the fallback switch: what it does, or that the server has not said whether that is so. */
export function fallbackNote(config: AIConfig | null | undefined, fallback: boolean | null): string {
  if (config === undefined) return "Checking…"
  if (config === null || fallback === null) return "Could not check whether the cloud is used as a fallback."
  if (config.fallback_paused) return "Paused. When the local model fails, the request is not sent to the cloud."
  if (config.cloud_available === false) return "No cloud model is configured on this server, so there is nothing to fall back to."
  return `When this is on: when the local model fails or returns unusable output, the same request is sent to ${config.cloud_model || "the cloud model"}.`
}

/** Why the cloud is not used although the switch allows it. Older servers do not say. */
export const pausedNote = (config: AIConfig | null | undefined, fallback: boolean | null): string | null =>
  config?.fallback_paused && fallback ? "The cloud is not used as a fallback until the owner has chosen an address and a model under Server." : null

/** The server behind the chosen model, or null when the page cannot name it. */
export function serverLine(config: AIConfig, chosen: AIMode | null, saved: AIMode | null): string | null {
  if (chosen === saved) return config.is_local || config.cloud_available !== false ? `Server: ${config.host} · ${config.chat_model}` : null
  // Not saved yet, so `config` still describes the other model.
  const { local_base_url, local_model } = config.server_defaults ?? {}
  const host = chosen === "local" && hostIn(local_base_url)
  return host ? `Server: ${host} · ${local_model}` : null
}

function hostIn(address: string | null | undefined): string | null {
  try {
    return new URL(address ?? "").host || null
  } catch {
    return null
  }
}
