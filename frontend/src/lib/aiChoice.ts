import { keyStatus, type PreferenceState } from "./savedPreferences"

/** What /api/ai/config answers: the route of the person who is signed in, and what the owner set for everyone. */
export type AIConfig = {
  host: string
  chat_model: string
  is_local: boolean
  cloud_available?: boolean
  cloud_model?: string
  server_defaults?: { local_base_url?: string | null; local_model?: string | null; use_local?: boolean; fallback?: boolean }
}
export type AIMode = "cloud" | "local"
export type AIChoice = { mode: AIMode | null; fallback: boolean }

/** The model a person uses: their own choice, or else the server's default. Null while neither is known. */
export function aiChoice(preferences: Record<string, unknown> | null, config: AIConfig | null): AIChoice {
  const prefs = preferences as { ai_mode?: AIMode | null; local_llm_fallback?: boolean | null } | null
  const byDefault = config && (config.server_defaults?.use_local ? "local" : "cloud")
  return { mode: prefs?.ai_mode || byDefault, fallback: prefs?.local_llm_fallback ?? config?.server_defaults?.fallback ?? true }
}

/** Whether what is chosen on the page sends the diary somewhere else than the saved choice does. */
export const isPending = (chosen: AIChoice, saved: AIChoice) =>
  chosen.mode !== saved.mode || (chosen.mode === "local" && chosen.fallback !== saved.fallback)

/** What the page may say of the choice on screen. It counts as saved when the diary already goes there. */
export function choiceStatus(prefs: PreferenceState, chosen: AIChoice, saved: AIChoice): ReturnType<typeof keyStatus> {
  if (!prefs.server) return "not loaded"
  if ([keyStatus(prefs, "ai_mode"), keyStatus(prefs, "local_llm_fallback")].includes("unknown")) return "unknown"
  return isPending(chosen, saved) ? "open" : "saved"
}

/** What the cloud choice means, or null while the server has not said whether there is a cloud model. */
export function cloudNote(config: AIConfig | null | undefined): string | null {
  if (!config) return null
  if (config.cloud_available === false) return "No cloud model is configured on this server."
  return `Analyses, chat, weekly reviews, reset scripts and decisions use the cloud model configured on the server${config.cloud_model ? ` (${config.cloud_model})` : ""}.`
}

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
