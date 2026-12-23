import { type PreferenceChange, type Preferences, sameValue } from "./preferences"

/**
 * What a page knows of the saved preferences. `server` is what the server last said, null until it said anything.
 * `edits` are values chosen here that it is not known to have. `unknown` are the keys of a save whose outcome is
 * not known; each of them stays in `edits`, so that the next save sends it again.
 */
export type PreferenceState = { server: Preferences | null; edits: Preferences; unknown: string[] }

export const NOT_LOADED: PreferenceState = { server: null, edits: {}, unknown: [] }

/** What is on screen, or null while nothing is loaded. */
export const shown = ({ server, edits }: PreferenceState): Preferences | null => server && { ...server, ...edits }

export function keyStatus({ server, edits, unknown }: PreferenceState, key: string): "not loaded" | "unknown" | "open" | "saved" {
  if (!server) return "not loaded"
  if (unknown.includes(key)) return "unknown"
  return key in edits ? "open" : "saved"
}

/** Without the edits that the server is known to have. */
const settled = (state: PreferenceState): PreferenceState => ({
  ...state,
  edits: Object.fromEntries(Object.entries(state.edits).filter(([key, value]) => state.unknown.includes(key) || !sameValue(value, state.server?.[key]))),
})

/** A value chosen on the page; undefined removes the key. Nothing can be chosen before the preferences are loaded. */
export const edit = (state: PreferenceState, key: string, value: unknown): PreferenceState =>
  state.server ? settled({ ...state, edits: { ...state.edits, [key]: value } }) : state

/** What the next save sends, or null when there is nothing to save. */
export function openChange({ server, edits }: PreferenceState): PreferenceChange | null {
  const keys = Object.keys(edits)
  if (!server || keys.length === 0) return null
  return {
    set: Object.fromEntries(Object.entries(edits).filter(([, value]) => value !== undefined)),
    unset: keys.filter((key) => edits[key] === undefined),
  }
}

/** All edits are on their way: from now on nobody knows whether the server has them. */
export const sending = (state: PreferenceState): PreferenceState => ({ ...state, unknown: Object.keys(state.edits) })

/** The server took nothing of the save. What was unknown before it still is. */
export const refused = (state: PreferenceState, before: PreferenceState): PreferenceState => settled({ ...state, unknown: before.unknown })

/** The server said what it has now. Keys that were changed elsewhere follow it, unless they were edited here. */
export const learned = (state: PreferenceState, server: Preferences): PreferenceState => settled({ ...state, server, unknown: [] })

/**
 * The same, read right after a save of `sent` that got no answer. The server may still be working on it, so only what
 * was sent settles a key. An old value leaves it unknown.
 */
export const readBack = (state: PreferenceState, server: Preferences, sent: Preferences): PreferenceState =>
  settled({ ...state, server, unknown: state.unknown.filter((key) => !sameValue(server[key], sent[key])) })
