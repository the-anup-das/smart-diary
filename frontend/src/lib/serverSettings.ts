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
  secret_addresses?: Partial<Record<SecretName, string | null>>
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
    if (typed.trim()) {
      change.secrets[key.name] = typed.trim()
      const address = shownAddress(view, key.name, edits)
      if (address !== undefined) change.secret_addresses = { [key.name]: address }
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
 * The address the card shows for a key: null for the default, which is OpenAI for the cloud and the cloud provider
 * for the embedder. Undefined when a saved address goes back to one that only the server knows; the same request
 * then decides the address, so there is nothing to compare.
 */
function shownAddress(view: ServerView, name: SecretName, edits: Edits): string | null | undefined {
  const address = ADDRESS_OF[name]
  const edit = edits[address]
  if (name === "embedding_api_key" && edit === null) return null
  if (edit === undefined || isEmpty(edit)) {
    if (edit === undefined || view.sources[address] !== "saved") return view.settings[address]
    return name === "local_api_key" || environmentSets(view, address) ? undefined : null
  }
  const text = trimAddress(String(edit))
  return isUnchanged(view, address, text) ? view.settings[address] : text
}

/** Stands for the address only the server knows: the one a saved address goes back to. No host looks like this. */
const HANDED_BACK = "(handed back)"

/** The host a key would go to if the card were tested or saved now. Text that names no host stands for itself. */
function keyHost(view: ServerView, name: SecretName, edits: Edits): string {
  const address = ADDRESS_OF[name]
  const edit = edits[address]
  const usesCloudProvider = name === "embedding_api_key" && edit === null
  if (edit !== undefined && isEmpty(edit) && view.sources[address] === "saved" && !usesCloudProvider) return HANDED_BACK
  const text = usesCloudProvider ? inForce(view, "cloud_base_url") : edit === undefined || isEmpty(edit) ? addressInForce(view, name) : String(edit).trim()
  return hostOf(text) ?? text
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
  edit.typed && edit.host !== keyHost(view, name, edits) ? { ...edit, typed: "" } : edit

/**
 * The key edit after the settings were loaded again because a save may or may not have taken effect. A key for
 * another host than the one now shown is dropped for good. One that stays keeps its field open, even if it was saved.
 */
export function keyAfterReload(view: ServerView, name: SecretName, edits: Edits, edit: KeyEdit): KeyEdit {
  if (!edit.typed) return edit
  return keyToSend(view, name, edits, edit).typed ? { ...edit, replacing: true } : NO_KEY_EDIT
}

export type KeyField = {
  message: string | null
  warning: boolean
  input: boolean
  canReplace: boolean
  canRemove: boolean
  canCancel: boolean
}
const KEY_FIELD: KeyField = { message: null, warning: false, input: true, canReplace: false, canRemove: false, canCancel: false }
const KEY_GOES: KeyField = { ...KEY_FIELD, message: "The key is removed when you save.", input: false, canCancel: true }

/** What the key field shows for the address in the card. */
export function keyField(view: ServerView, name: SecretName, edits: Edits, edit: KeyEdit): KeyField {
  if (edit.remove) return KEY_GOES

  const usable = view.secrets[name]
  const host = keyHost(view, name, edits)
  const movesHost = host !== HANDED_BACK && host !== keyHost(view, name, {})
  const fromFile = usable && view.sources[name] === "environment"
  const fromCloud = usable && view.sources[name] === "cloud"
  const saved = usable && !fromFile && !fromCloud
  const inUse = (message: string, canRemove: boolean): KeyField =>
    edit.replacing ? { ...KEY_FIELD, message, canCancel: true } : { ...KEY_FIELD, message, input: false, canReplace: true, canRemove }

  if (fromFile && !movesHost) return inUse("A key from the environment file is used.", false)
  if (fromCloud && !movesHost) return inUse("The cloud provider's key is used here.", false)
  if (view.unreadable.includes(name))
    return { ...KEY_FIELD, message: "The saved key can no longer be read. Enter it again.", warning: true, canRemove: true }
  if (view.other_host.includes(name) || (saved && movesHost))
    return { ...KEY_FIELD, message: "The saved key belongs to another address. Enter the key for this one.", warning: true, canRemove: true }
  if (saved) return inUse("A key is saved.", true)
  if (edit.typed && !keyToSend(view, name, edits, edit).typed)
    return { ...KEY_FIELD, message: "The key you typed is for another address. Enter the key for this one.", warning: true }
  return KEY_FIELD
}

/** The embedder's own key while the cloud provider is chosen: it can only be removed. Null when none is saved. */
export function unusedEmbedderKey(view: ServerView, edit: KeyEdit): KeyField | null {
  const name = "embedding_api_key"
  const saved = (view.secrets[name] && view.sources[name] !== "environment" && view.sources[name] !== "cloud") || view.unreadable.includes(name) || view.other_host.includes(name)
  if (edit.remove) return KEY_GOES
  return saved ? { ...KEY_FIELD, message: "A key for your own server is saved.", input: false, canRemove: true } : null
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
  if (change.unset.includes(key)) return { text: fromFile ? "The environment file applies after you save." : "The default applies after you save." }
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

/** The memory card's choice. `choseOwn` tells an own server that has no address yet from the cloud provider. */
export function memoryChoice(view: ServerView, edits: Edits, choseOwn: boolean) {
  const inUse = view.settings.embedding_base_url
  const typed = edits.embedding_base_url
  const own = typed === undefined ? choseOwn || !!inUse : typed !== null
  return {
    own,
    incomplete: own && !inUse && !fieldText(view, "embedding_base_url", edits).trim(),
    environmentWins: view.sources.embedding_base_url === "environment" || !!view.environment?.includes("embedding_base_url"),
  }
}

/** The edits after choosing between the cloud provider and an own server. */
export function chooseEmbedder(view: ServerView, edits: Edits, own: boolean): Edits {
  const next = { ...edits }
  if (own || !view.settings.embedding_base_url) delete next.embedding_base_url
  else next.embedding_base_url = null
  return next
}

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
    body.base_url ??= usesCloudProvider ? inForce(view, "cloud_base_url") : addressInForce(view, names.secret)
  }
  return body
}

export type TestResult = {
  ok?: boolean
  error?: string | null
  latency_ms?: number | null
  model?: string
  served_model?: string | null
  json_schema?: boolean | null
  model_found?: boolean | null
  models_listed?: string[]
  dims?: number | null
}

/** One line that says how a connection test went. */
export function testLine(result: TestResult): string {
  if (!result.ok) return `✗ ${result.error || "no answer"}`
  return (
    `✓ ${result.served_model || result.model || "The server"} answered in ${result.latency_ms}ms` +
    (result.json_schema === true ? " · JSON schema supported" : result.json_schema === false ? " · JSON schema not supported, JSON mode with repair will be used" : "") +
    (result.model_found === false ? " · the model name is not in the server's list" : "") +
    (result.dims ? ` · vector size ${result.dims}` : "")
  )
}

const UNREACHABLE = "Could not reach the backend."

/** The message in an error answer: a sentence, or the list FastAPI writes for a malformed request. */
function detailOf(body: unknown): string | null {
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
  try {
    const res = await fetchImpl("/api/server/settings")
    const body = await res.json()
    return res.ok && isView(body) ? body : null
  } catch {
    return null
  }
}

/**
 * `unsure` when the page can no longer tell what the server holds: the answer was lost or came from something in
 * between, or the server says that the settings changed. They must then be loaded again before anything is sent.
 */
export async function saveServerSettings(
  change: Change,
  fetchImpl: typeof fetch = fetch,
): Promise<{ view: ServerView; error: null; unsure: false } | { view: null; error: string; unsure: boolean }> {
  try {
    const res = await send("/api/server/settings", "PATCH", change, fetchImpl)
    const body = await res.json().catch(() => null)
    if (res.ok && isView(body)) return { view: body, error: null, unsure: false }
    const detail = detailOf(body)
    const refused = detail !== null && res.status >= 400 && res.status < 500 && res.status !== 409
    return { view: null, error: detail ?? "The settings could not be saved.", unsure: !refused }
  } catch {
    return { view: null, error: UNREACHABLE, unsure: true }
  }
}

export async function runModelTest(body: TestBody, fetchImpl: typeof fetch = fetch): Promise<TestResult> {
  try {
    const res = await send("/api/ai/test", "POST", body, fetchImpl)
    const answer = await res.json().catch(() => null)
    if (res.ok && answer) return answer
    return { ok: false, error: detailOf(answer) ?? "The test could not be run." }
  } catch {
    return { ok: false, error: UNREACHABLE }
  }
}
