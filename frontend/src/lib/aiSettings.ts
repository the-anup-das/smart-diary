import { type AIConfig, aiChoice, choiceStatus } from "./aiChoice"
import { type Asked, answered, currentAnswer, NOT_ASKED } from "./answer"
import type { EgressReport } from "./egress"
import { fetchFresh } from "./fetcher"
import { type Preferences, sameValue, savePreferences } from "./preferences"
import { edit, learned, NOT_LOADED, openChange, type PreferenceState, readBack, refused, sending, shown } from "./savedPreferences"

export type AISettings = {
  prefs: PreferenceState
  /** Whose preferences those are. */
  userId: string | null
  /** Whether the preferences were asked for and there was an answer or none came. */
  tried: boolean
  /** Whether the last attempt to read them failed: nothing on screen may be called saved then. */
  unread: boolean
  config: Asked<AIConfig>
  egress: Asked<EgressReport>
  /** The round in which the choice of model was last known to change. */
  changedIn: number
  saving: boolean
  /** How the last save ended, until the person changes something or has had time to read it. */
  attempt: "answered" | "failed" | null
}

/** The keys that decide where the diary goes. */
const CHOICE = ["ai_mode", "local_llm_fallback"]

export const currentConfig = (state: AISettings) => currentAnswer(state.config, state.changedIn)
export const currentEgress = (state: AISettings) => currentAnswer(state.egress, state.changedIn)

/** The choice of model: what is on screen, what is saved, and what the page may say about it. */
export function choiceView(state: AISettings) {
  const config = currentConfig(state)
  // While the owner's defaults are asked for again, the last ones stand in for them.
  const defaults = config === undefined ? state.config.last : config
  const chosen = aiChoice(shown(state.prefs), defaults)
  const saved = aiChoice(state.prefs.server, defaults)
  return { config, chosen, saved, status: choiceStatus(state.prefs, chosen, saved, state.unread) }
}

/** What stands under the report when it may not be for the choice on screen. */
export function reportNote(state: AISettings): string | null {
  const { status } = choiceView(state)
  if (status === "open") return "This is for your saved choice. Save to apply the new one."
  return status === "unknown" && !state.saving ? "It is not known whether your new choice was saved, so this may change." : null
}

/** What stands next to the Save button. "Successfully" only when the server is known to have all that is on screen. */
export function statusText({ prefs, saving, attempt, unread }: AISettings): { text: string; tone: "good" | "bad" | "plain" } | null {
  if (saving) return null
  if (prefs.unknown.length > 0) return { text: "No answer from the server. It is not known whether your changes were saved.", tone: "bad" }
  if (openChange(prefs)) {
    return attempt === "failed" ? { text: "Failed to update preferences.", tone: "bad" } : { text: "Your changes are not saved yet.", tone: "plain" }
  }
  return attempt && !unread ? { text: "Preferences updated successfully!", tone: "good" } : null
}

/**
 * The AI tab without its looks. Everything the server says comes in through `ask` or `save`, in numbered rounds:
 * an answer from before the latest round is dropped. In each round the preferences are read before and after the
 * reports, which are shown only if nothing changed in between: they belong to the choice and the person on screen.
 */
export function createAISettings(fetchImpl: typeof fetch = fetch) {
  let state: AISettings = { prefs: NOT_LOADED, userId: null, tried: false, unread: false, config: NOT_ASKED, egress: NOT_ASKED, changedIn: 0, saving: false, attempt: null }
  let latest = 0
  const listeners = new Set<() => void>()
  const update = (next: Partial<AISettings>) => {
    state = { ...state, ...next }
    listeners.forEach((listener) => listener())
  }

  /** How the preferences compare with what was known before. `lost` is what this round sent in a save without an answer. */
  const readPreferences = async (round: number, lost?: Preferences): Promise<"same" | "changed" | "failed" | "outdated"> => {
    const me = await fetchFresh<{ id?: string; preferences?: Preferences | null }>("/api/users/me", fetchImpl)
    if (round !== latest) return "outdated"
    if (!me?.id) {
      update({ tried: true, unread: true })
      return "failed"
    }
    const server = me.preferences ?? {}
    const read = { tried: true, unread: false }
    if (me.id !== state.userId) {
      // Someone else: nothing that was said to the person before is for them.
      update({ ...read, userId: me.id, prefs: learned(NOT_LOADED, server), config: NOT_ASKED, egress: NOT_ASKED, changedIn: round, attempt: null })
      return "changed"
    }
    const moved = CHOICE.some((key) => !sameValue(state.prefs.server?.[key], server[key]))
    update({ ...read, prefs: lost ? readBack(state.prefs, server, lost) : learned(state.prefs, server), changedIn: moved ? round : state.changedIn })
    return moved ? "changed" : "same"
  }

  /** `read` is how the preferences were read just before. */
  const readReports = async (round: number, read: Awaited<ReturnType<typeof readPreferences>>, lost?: Preferences) => {
    let [config, egress]: [AIConfig | null, EgressReport | null] = [null, null]
    for (let tries = 0; tries < 3 && read !== "failed" && read !== "outdated"; tries++) {
      const reports = await Promise.all([fetchFresh<AIConfig>("/api/ai/config", fetchImpl), fetchFresh<EgressReport>("/api/ai/egress", fetchImpl)])
      if (round !== latest) return
      read = await readPreferences(round, lost)
      if (read === "same") {
        ;[config, egress] = reports
        break
      }
    }
    if (round === latest) update({ config: answered(state.config, round, config), egress: answered(state.egress, round, egress) })
  }

  /** Reads everything again. A save that is on its way does so itself when it is over. */
  const ask = async () => {
    if (state.saving) return
    const round = ++latest
    await readReports(round, await readPreferences(round))
  }

  return {
    getState: () => state,
    subscribe: (listener: () => void) => {
      listeners.add(listener)
      return () => void listeners.delete(listener)
    },

    ask,

    /** Asks again after the preferences could not be loaded. */
    retry: () => {
      update({ tried: false })
      return ask()
    },

    edit: (key: string, value: unknown) => update({ prefs: edit(state.prefs, key, value), attempt: null }),

    save: async () => {
      const before = state.prefs
      const change = openChange(before)
      if (state.saving || !change) return
      const person = state.userId
      const round = ++latest
      update({ saving: true, attempt: null, changedIn: round, prefs: sending(before) })
      const answer = await savePreferences(change, fetchImpl)
      if (answer.outcome === "saved") {
        update({ saving: false, unread: false, attempt: "answered", prefs: learned(state.prefs, answer.preferences) })
        await readReports(round, "same")
      } else {
        if (answer.outcome === "refused") update({ prefs: refused(state.prefs, before) })
        const lost = answer.outcome === "lost" ? before.edits : undefined
        const read = await readPreferences(round, lost)
        update({ saving: false, attempt: state.userId === person ? "failed" : null })
        await readReports(round, read, lost)
      }
    },

    forgetAttempt: () => update({ attempt: null }),
  }
}

/** Asks now, when the page is seen again or gets the focus, and every minute while it is visible. Returns how to stop. */
export function askWhileVisible(ask: () => void, win: Window = window, doc: Document = document): () => void {
  let askedAt = -Infinity
  const askIfVisible = () => {
    // Coming back to a page raises two events.
    if (doc.visibilityState !== "visible" || Date.now() - askedAt < 1_000) return
    askedAt = Date.now()
    ask()
  }
  askIfVisible()
  const timer = setInterval(askIfVisible, 60_000)
  win.addEventListener("focus", askIfVisible)
  doc.addEventListener("visibilitychange", askIfVisible)
  return () => {
    clearInterval(timer)
    win.removeEventListener("focus", askIfVisible)
    doc.removeEventListener("visibilitychange", askIfVisible)
  }
}
