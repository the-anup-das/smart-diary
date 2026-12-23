import { fetchFresh } from "./fetcher"
import { OPENAI_ADDRESS, type Preset, hostOf, presetFor, sameAddress, trimAddress } from "./providers"

export type Settings = {
  cloud_base_url: string | null
  cloud_model: string | null
  local_base_url: string | null
  local_model: string | null
  local_default: boolean
  local_fallback: boolean
  embedding_base_url: string | null
  embedding_model: string | null
  embedding_dims: number | null
  allow_registration: boolean
  price_in_per_m: number | null
  price_out_per_m: number | null
}
export type SettingKey = keyof Settings
export type SecretName = "cloud_api_key" | "local_api_key" | "embedding_api_key"
export type Target = "cloud" | "local" | "embedding"

/** "cloud" is only said of the embedder's key: its server is sent the cloud provider's. */
type Source = "saved" | "environment" | "default" | "none" | "cloud"

/**
 * What the server says is in force. It never contains a key, only whether there is one.
 * Older servers name no secrets in `sources` and have no `environment`, the names the environment file sets.
 */
export type ServerView = {
  role: "owner" | "member"
  settings: Settings
  secrets: Record<SecretName, boolean>
  unreadable: string[]
  other_host: string[]
  sources: Partial<Record<SettingKey | SecretName, Source>>
  environment?: string[]
}

/** Fields the owner touched and has not saved. Null hands a saved value back to the server's own configuration. */
export type Edits = Partial<Record<SettingKey, string | boolean | null>>
/** A typed key remembers the host it was typed for. */
export type KeyEdit = { typed: string; host: string | null; remove: boolean; replacing: boolean }
export const NO_KEY_EDIT: KeyEdit = { typed: "", host: null, remove: false, replacing: false }

export type Change = {
  set: Partial<Record<SettingKey, string | number | boolean>>
  unset: SettingKey[]
  secrets: Partial<Record<SecretName, string | null>>
  /** The address the page shows for each key it sends, for the server to refuse a key meant for another one. */
  secret_addresses?: Partial<Record<SecretName, string>>
}

const ADDRESS_KEYS: SettingKey[] = ["cloud_base_url", "local_base_url", "embedding_base_url"]
const NUMBER_KEYS: SettingKey[] = ["embedding_dims", "price_in_per_m", "price_out_per_m"]

const TARGETS = {
  cloud: { address: "cloud_base_url", model: "cloud_model", secret: "cloud_api_key" },
  local: { address: "local_base_url", model: "local_model", secret: "local_api_key" },
  embedding: { address: "embedding_base_url", model: "embedding_model", secret: "embedding_api_key" },
} as const

const ADDRESS_OF = { cloud_api_key: "cloud_base_url", local_api_key: "local_base_url", embedding_api_key: "embedding_base_url" } as const

const isEmpty = (edit: string | boolean | null) => edit === null || (typeof edit === "string" && edit.trim() === "")

/** The text a field shows: what was typed, or else the value in force. */
export function fieldText(view: ServerView, key: SettingKey, edits: Edits): string {
  const edit = edits[key]
  if (edit !== undefined) return edit === null ? "" : String(edit)
  return inForce(view, key)
}

function inForce(view: ServerView, key: SettingKey): string {
  const value = view.settings[key]
  if (value === null || value === undefined) return key === "cloud_base_url" ? OPENAI_ADDRESS : ""
  return String(value)
}

/** The value as the server should get it. What is not a number is sent as typed, for the server to refuse. */
function parsed(key: SettingKey, edit: string | boolean): string | number | boolean {
  if (typeof edit === "boolean") return edit
  const text = edit.trim()
  if (ADDRESS_KEYS.includes(key)) return trimAddress(text)
  if (NUMBER_KEYS.includes(key) && Number.isFinite(Number(text))) return Number(text)
  return text
}

function isUnchanged(view: ServerView, key: SettingKey, value: string | number | boolean): boolean {
  if (ADDRESS_KEYS.includes(key)) return sameAddress(String(value), inForce(view, key))
  return value === view.settings[key]
}

/** What a card sends when it is saved: only its own fields, and of those only the changed ones. */
export function cardChange(
  view: ServerView,
  keys: readonly SettingKey[],
  edits: Edits,
  key?: { name: SecretName; edit: KeyEdit },
): Change {
  const change: Change = { set: {}, unset: [], secrets: {} }
  for (const name of keys) {
    const edit = edits[name]
    if (edit === undefined) continue
    if (edit === null || isEmpty(edit)) {
      if (view.sources[name] === "saved") change.unset.push(name)
      continue
    }
    const value = parsed(name, edit)
    if (!isUnchanged(view, name, value)) change.set[name] = value
  }
  if (key) {
    const { typed, remove } = keyToSend(view, key.name, edits, key.edit)
    const address = keyAddress(view, key.name, edits)
    if (typed.trim() && address !== null) {
      change.secrets[key.name] = typed.trim()
      change.secret_addresses = { [key.name]: address }
    } else if (remove) change.secrets[key.name] = null
  }
  return change
}

export const hasChange = (change: Change) =>
  Object.keys(change.set).length + change.unset.length + Object.keys(change.secrets).length > 0

/** The edits still open after a save: those made while it was on its way. */
export const withoutSent = (now: Edits, sent: Edits): Edits =>
  Object.fromEntries(Object.entries(now).filter(([key, value]) => sent[key as SettingKey] !== value))

/** The address a key is used for now. An embedder without an address is the cloud provider. */
function addressInForce(view: ServerView, name: SecretName): string {
  if (name === "local_api_key") return inForce(view, "local_base_url")
  if (name === "embedding_api_key" && view.settings.embedding_base_url) return view.settings.embedding_base_url
  return inForce(view, "cloud_base_url")
}

/**
 * The address the card shows for a key, or null when it shows none and no key may be typed or sent: an own
 * memory server without an address, or a saved address on its way back to one that only the server knows.
 */
function keyAddress(view: ServerView, name: SecretName, edits: Edits): string | null {
  const address = ADDRESS_OF[name]
  const edit = edits[address]
  if (name === "embedding_api_key" && edit === null) return inForce(view, "cloud_base_url")
  if (edit === undefined) return addressInForce(view, name)
  if (!isEmpty(edit)) return trimAddress(String(edit))
  if (view.sources[address] !== "saved") return inForce(view, address) || null
  return name === "cloud_api_key" && !environmentSets(view, address) ? OPENAI_ADDRESS : null
}

/** What the card says when the server refused a key because its address is another one by now. `view` is what it has now. */
export function addressChanged(view: ServerView, name: SecretName, edits: Edits): string | null {
  const address = keyAddress(view, name, edits)
  if (address === null || hostOf(address) === null) return null
  const { host } = new URL(address)
  return `The address was changed somewhere else and is now ${host}. Enter the key for ${host}.`
}

/** The host a key would go to if the card were tested or saved now. Text that names no host stands for itself. */
function keyHost(view: ServerView, name: SecretName, edits: Edits): string | null {
  const address = keyAddress(view, name, edits)
  return address === null ? null : hostOf(address) ?? address
}

/** The key edit after typing: the key is meant for the address the card shows at that moment. */
export const typeKey = (view: ServerView, name: SecretName, edits: Edits, edit: KeyEdit, typed: string): KeyEdit => ({
  ...edit,
  typed,
  host: keyHost(view, name, edits),
})

/**
 * The key edit as it applies to the address the card shows now. A key typed for another host is left out,
 * and applies again only when the address is back on its own host. Whatever shows, tests or saves a key uses this.
 */
export const keyToSend = (view: ServerView, name: SecretName, edits: Edits, edit: KeyEdit): KeyEdit =>
  edit.typed && (edit.host === null || edit.host !== keyHost(view, name, edits)) ? { ...edit, typed: "" } : edit

/** Whether the server holds a key saved here, usable or not. One lent by the environment file or the cloud is not. */
export const hasSavedKey = (view: ServerView, name: SecretName) =>
  (view.secrets[name] && view.sources[name] !== "environment" && view.sources[name] !== "cloud") ||
  view.unreadable.includes(name) ||
  view.other_host.includes(name)

/**
 * The key edit after the settings were loaded again because a save may or may not have taken effect. `sent` is the
 * key that went with a lost save: it is dropped, since nobody knows whether it was stored. So is a key for another
 * host than the one now shown. Any other stays in an open field. A removal is over once no saved key is left.
 */
export function keyAfterReload(view: ServerView, name: SecretName, edits: Edits, edit: KeyEdit, sent: KeyEdit | null = null): KeyEdit {
  if (edit.remove) return hasSavedKey(view, name) ? edit : NO_KEY_EDIT
  if (!edit.typed) return edit
  return edit !== sent && keyToSend(view, name, edits, edit).typed ? { ...edit, replacing: true } : NO_KEY_EDIT
}

export type KeyField = {
  message: string | null
  warning: boolean
  input: boolean
  disabled: boolean
  canReplace: boolean
  canRemove: boolean
  canCancel: boolean
}
const KEY_FIELD: KeyField = { message: null, warning: false, input: true, disabled: false, canReplace: false, canRemove: false, canCancel: false }
const KEY_GOES: KeyField = { ...KEY_FIELD, message: "The key is removed when you save.", input: false, canCancel: true }

/** What the key field shows for the address in the card. */
export function keyField(view: ServerView, name: SecretName, edits: Edits, edit: KeyEdit): KeyField {
  if (edit.remove) return KEY_GOES

  const usable = view.secrets[name]
  const host = keyHost(view, name, edits)
  const base: KeyField = { ...KEY_FIELD, disabled: host === null }
  const movesHost = host !== null && host !== keyHost(view, name, {})
  const fromFile = usable && view.sources[name] === "environment"
  const fromCloud = usable && view.sources[name] === "cloud"
  const saved = usable && !fromFile && !fromCloud
  // Without an address no key can be typed, so none is asked for. An own memory server needs its address first.
  const wait = name === "embedding_api_key" && memoryChoice(view, edits).incomplete ? null : "Save first, then enter the key."
  const inUse = (message: string, canRemove: boolean): KeyField =>
    edit.replacing ? { ...base, message: host === null ? wait ?? message : message, canCancel: true } : { ...KEY_FIELD, message, input: false, canReplace: host !== null, canRemove }

  if (fromFile && !movesHost) return inUse("A key from the environment file is used.", false)
  if (fromCloud && !movesHost) return inUse("The cloud provider's key is used here.", false)
  if (host === null && (view.unreadable.includes(name) || view.other_host.includes(name))) return { ...base, message: wait, canRemove: wait !== null }
  if (view.unreadable.includes(name))
    return { ...base, message: "The saved key can no longer be read. Enter it again.", warning: true, canRemove: true }
  if (view.other_host.includes(name) || (saved && movesHost))
    return { ...base, message: "The saved key belongs to another address. Enter the key for this one.", warning: true, canRemove: true }
  if (saved) return inUse("A key is saved.", true)
  if (host === null) return { ...base, message: wait }
  if (edit.typed && !keyToSend(view, name, edits, edit).typed)
    return { ...base, message: "The key you typed is for another address. Enter the key for this one.", warning: true }
  return base
}

/** The embedder's own key while the cloud provider is chosen: it can only be removed. Null when none is saved. */
export function unusedEmbedderKey(view: ServerView, edit: KeyEdit): KeyField | null {
  const name = "embedding_api_key"
  if (edit.remove) return KEY_GOES
  return hasSavedKey(view, name) ? { ...KEY_FIELD, message: "A key for your own server is saved.", input: false, canRemove: true } : null
}

/** Whether a saved value goes back to the environment file, and not to the default, when it is unset. */
const environmentSets = (view: ServerView, key: SettingKey) => !view.environment || view.environment.includes(key)

/** Under a field: where its value comes from, or for a saved one the button that goes back. */
export function sourceNote(view: ServerView, key: SettingKey, change: Change): { text: string } | { handBack: string } | null {
  const source = view.sources[key]
  if (source === "environment" && change.set[key] === undefined) {
    const isPrice = key === "price_in_per_m" || key === "price_out_per_m"
    return { text: isPrice ? "Set in the environment file. Remove it there to hide the estimate." : "From the environment file" }
  }
  if (source !== "saved") return null
  const fromFile = environmentSets(view, key)
  // Emptying the memory server's address does not go back by itself: see memoryChoice.
  if (change.unset.includes(key) && !(key === "embedding_base_url" && !view.environment?.includes(key))) return { text: fromFile ? "The environment file applies after you save." : "The default applies after you save." }
  return { handBack: fromFile ? "Use the environment file" : "Use the default" }
}

type ProviderAddress = "cloud_base_url" | "local_base_url"

/** The provider list of a card. Custom is a choice of its own: the address it starts from may still be a preset's. */
export function providerChoice(presets: Preset[], view: ServerView, address: ProviderAddress, edits: Edits, choseCustom: boolean) {
  if (cardChange(view, [address], edits).unset.length > 0) {
    const label = environmentSets(view, address) ? "From the environment file" : "The default"
    const handedBack: Preset = { id: "handed-back", label, baseUrl: null, needsKey: presets.some((p) => p.needsKey), hint: "" }
    return { options: [handedBack, ...presets], selected: handedBack, canType: true }
  }
  const selected = choseCustom ? presets.find((p) => p.id === "custom")! : presetFor(presets, fieldText(view, address, edits))
  return { options: presets, selected, canType: selected.id === "custom" }
}

/** The address a choice from the provider list puts in the card. */
export function chooseProvider(presets: Preset[], view: ServerView, address: ProviderAddress, edits: Edits, id: string): string {
  if (id === "custom") return fieldText(view, address, edits) || inForce(view, address)
  return presets.find((p) => p.id === id)?.baseUrl ?? OPENAI_ADDRESS
}

/**
 * The memory card's choice. An own server is incomplete while its address is empty, unless the environment file's
 * address then applies: saved like that, it would be the cloud provider, under the name of an own server.
 */
export function memoryChoice(view: ServerView, edits: Edits) {
  const inUse = view.settings.embedding_base_url
  const typed = edits.embedding_base_url
  const own = typed === undefined ? !!inUse : typed !== null
  const environmentWins = view.sources.embedding_base_url === "environment" || !!view.environment?.includes("embedding_base_url")
  return { own, incomplete: own && !environmentWins && !fieldText(view, "embedding_base_url", edits).trim(), environmentWins }
}

/**
 * The edits after choosing between the cloud provider and an own server, whose address is empty until it is typed.
 * The model and its vector size belong to one of the two, so they do not follow to the other.
 */
export function chooseEmbedder(view: ServerView, edits: Edits, own: boolean): Edits {
  const next = { ...edits }
  const inUse = view.settings.embedding_base_url
  if (!own || inUse) {
    for (const key of ["embedding_model", "embedding_dims"] as const) {
      delete next[key]
      if (!own && inUse && view.sources[key] === "saved") next[key] = null
    }
  }
  if (own === !!inUse) delete next.embedding_base_url
  else next.embedding_base_url = own ? "" : null
  return next
}

/** The edits after handing the saved address back: to the environment file's, or else to the cloud provider. */
export const handBackEmbedder = (view: ServerView, edits: Edits): Edits =>
  view.environment?.includes("embedding_base_url") ? { ...edits, embedding_base_url: "" } : chooseEmbedder(view, edits, false)

export const ENVIRONMENT_HAS_EMBEDDER = "The environment file sets an address for memory indexing. Remove it there to use the cloud provider."

/** What the memory card says after a save: an address in the environment file outlasts the choice of the cloud provider. */
export const memorySaved = (choseOwn: boolean, after: ServerView): { ok: boolean; text: string } =>
  !choseOwn && after.settings.embedding_base_url ? { ok: false, text: ENVIRONMENT_HAS_EMBEDDER } : { ok: true, text: "Saved." }

export type TestBody = { target: Target; base_url?: string; model?: string; api_key?: string }

/**
 * The connection test for what the card shows, or null when it cannot be tested before saving:
 * a value handed back to the environment file is known only to the server, and a test without
 * a typed key uses the saved one, even if it is about to be removed.
 */
export function testBody(target: Target, view: ServerView, edits: Edits, key: KeyEdit): TestBody | null {
  const names = TARGETS[target]
  const usesCloudProvider = target === "embedding" && edits.embedding_base_url === null
  if (target === "embedding" && memoryChoice(view, edits).incomplete) return null
  const change = cardChange(view, [names.address, names.model], edits, { name: names.secret, edit: key })
  if (change.unset.some((name) => !(usesCloudProvider && name === names.address))) return null
  if (change.secrets[names.secret] === null) return null

  const body: TestBody = { target }
  if (change.set[names.address] !== undefined) body.base_url = String(change.set[names.address])
  // Without an address the server would test the embedder that is saved now.
  if (usesCloudProvider && view.settings.embedding_base_url) body.base_url = inForce(view, "cloud_base_url")
  if (change.set[names.model] !== undefined) body.model = String(change.set[names.model])
  if (change.secrets[names.secret]) {
    body.api_key = change.secrets[names.secret]!
    // Never a key alone: the address in force may have been changed from elsewhere.
    body.base_url = change.secret_addresses![names.secret]!
  }
  return body
}

export type TestResult = {
  ok?: boolean
  host?: string | null
  error?: string | null
  latency_ms?: number | null
  model?: string
  served_model?: string | null
  json_schema?: boolean | null
  model_found?: boolean | null
  models_listed?: string[]
  dims?: number | null
  note?: string | null
}

/** One line that says how a connection test went. */
export function testLine(result: TestResult): string {
  if (!result.ok) return `✗ ${result.error || "no answer"}`
  return (
    `✓ ${result.host || "The server"} answered in ${result.latency_ms} ms.` +
    (result.model_found === false ? " The model name is not in the server's list." : "") +
    (result.json_schema === false ? " Answers may need a second try with this model." : "")
  )
}

/** What else the server says about a failed test, unless the error has it too. It is about a missing key, which a server that answered does not need. */
export const testNote = ({ note, ok, error }: TestResult): string | null => (note && !ok && !error?.includes(note) ? note : null)

const UNREACHABLE = "Could not reach the backend."

/** The message in an error answer: a sentence, or the list FastAPI writes for a malformed request. */
export function detailOf(body: unknown): string | null {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === "string" && detail) return detail
  if (Array.isArray(detail)) return detail.map((d) => d?.msg).filter(Boolean).join(" ") || null
  return null
}

const send = (url: string, method: string, body: unknown, fetchImpl: typeof fetch) =>
  fetchImpl(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })

const isView = (body: unknown): body is ServerView => !!(body as Partial<ServerView> | null)?.settings

/** Null when the server cannot be reached or is too old to have these settings. */
export async function loadServerSettings(fetchImpl: typeof fetch = fetch): Promise<ServerView | null> {
  const body = await fetchFresh<unknown>("/api/server/settings", fetchImpl)
  return isView(body) ? body : null
}

const LOST = "No answer from the server."

/**
 * What a card says once the settings were loaded again after a lost answer. `edit` is the key edit from before that,
 * `sent` the key that went with the lost save, `hadKey` whether one was already saved before it: then nobody can see
 * which of the two is there now.
 */
export function lostAnswer(
  view: ServerView,
  keys: readonly SettingKey[],
  edits: Edits,
  key?: { name: SecretName; edit: KeyEdit; sent: KeyEdit | null; hadKey: boolean },
): string {
  const kept = key && keyAfterReload(view, key.name, edits, key.edit, key.sent)
  const keyDropped = !!key?.sent || (!!key?.edit.typed && !kept?.typed)
  // An own memory server without an address cannot be saved yet, so cardChange has nothing to send for it.
  const waitsForAddress = keys.includes("embedding_base_url") && memoryChoice(view, edits).incomplete
  const unsaved = waitsForAddress || hasChange(cardChange(view, keys, edits, key && kept && { name: key.name, edit: kept }))
  if (!unsaved && !keyDropped) return `${LOST} These are the settings it has now.`
  return LOST + (unsaved ? " Your changes are not saved yet." : "") + (keyDropped ? ` Enter the key again ${key?.hadKey ? "to be sure" : "if it is missing"}.` : "")
}

/**
 * "lost" when the save may have taken effect: no answer, or one from something in between. "changed" when the
 * settings were changed from elsewhere. After both the page must load the settings again before it sends anything.
 */
export async function saveServerSettings(
  change: Change,
  fetchImpl: typeof fetch,
): Promise<{ view: ServerView; error: null; outcome: "saved" } | { view: null; error: string; outcome: "refused" | "changed" | "lost" }> {
  try {
    const res = await send("/api/server/settings", "PATCH", change, fetchImpl)
    const body = await res.json().catch(() => null)
    if (res.ok && isView(body)) return { view: body, error: null, outcome: "saved" }
    const detail = detailOf(body)
    if (detail === null || res.status < 400 || res.status >= 500) return { view: null, error: LOST, outcome: "lost" }
    return { view: null, error: detail, outcome: res.status === 409 ? "changed" : "refused" }
  } catch {
    return { view: null, error: LOST, outcome: "lost" }
  }
}

/** An empty body tests the model that the person's own requests go to. */
export async function runModelTest(body: TestBody | Record<string, never>, fetchImpl: typeof fetch): Promise<TestResult> {
  try {
    const res = await send("/api/ai/test", "POST", body, fetchImpl)
    const answer = await res.json().catch(() => null)
    if (res.ok && answer) return answer
    return { ok: false, error: detailOf(answer) ?? "The test could not be run." }
  } catch {
    return { ok: false, error: UNREACHABLE }
  }
}
