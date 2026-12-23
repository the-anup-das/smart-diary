import { OPENAI_ADDRESS, hostOf, sameAddress, trimAddress } from "./providers"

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

/** What the server says is in force. It never contains a key, only whether one is saved. */
export type ServerView = {
  role: "owner" | "member"
  settings: Settings
  secrets: Record<SecretName, boolean>
  unreadable: string[]
  other_host: string[]
  sources: Partial<Record<SettingKey, "saved" | "environment" | "default">>
}

/** Fields the owner touched and has not saved. Null hands a saved value back to the server's own configuration. */
export type Edits = Partial<Record<SettingKey, string | boolean | null>>
export type KeyEdit = { typed: string; remove: boolean; replacing: boolean }
export const NO_KEY_EDIT: KeyEdit = { typed: "", remove: false, replacing: false }

export type Change = {
  set: Partial<Record<SettingKey, string | number | boolean>>
  unset: SettingKey[]
  secrets: Partial<Record<SecretName, string | null>>
}

const ADDRESS_KEYS: SettingKey[] = ["cloud_base_url", "local_base_url", "embedding_base_url"]
const NUMBER_KEYS: SettingKey[] = ["embedding_dims", "price_in_per_m", "price_out_per_m"]

const TARGETS = {
  cloud: { address: "cloud_base_url", model: "cloud_model", secret: "cloud_api_key" },
  local: { address: "local_base_url", model: "local_model", secret: "local_api_key" },
  embedding: { address: "embedding_base_url", model: "embedding_model", secret: "embedding_api_key" },
} as const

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
  if (key?.edit.typed.trim()) change.secrets[key.name] = key.edit.typed.trim()
  else if (key?.edit.remove) change.secrets[key.name] = null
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

export type KeyField = {
  message: string | null
  warning: boolean
  input: boolean
  canReplace: boolean
  canRemove: boolean
  canCancel: boolean
}

/** What the key field shows. `address` is the one in the form, or null when the card has not changed it. */
export function keyField(view: ServerView, name: SecretName, address: string | null, edit: KeyEdit): KeyField {
  const field: KeyField = { message: null, warning: false, input: true, canReplace: false, canRemove: false, canCancel: false }

  if (edit.remove) return { ...field, message: "The key is removed when you save.", input: false, canCancel: true }
  if (view.unreadable.includes(name))
    return { ...field, message: "The saved key can no longer be read. Enter it again.", warning: true, canRemove: true }

  const usable = view.secrets[name]
  const movesHost = !!address?.trim() && hostOf(address.trim()) !== hostOf(addressInForce(view, name))
  if (view.other_host.includes(name) || (usable && movesHost))
    return {
      ...field,
      message: "The saved key belongs to another address. Enter the key for this one.",
      warning: true,
      canRemove: true,
    }

  if (!usable) return field
  const message = "A key is saved."
  if (edit.replacing) return { ...field, message, canCancel: true }
  return { ...field, message, input: false, canReplace: true, canRemove: true }
}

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
  if (change.secrets[names.secret]) body.api_key = change.secrets[names.secret]!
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

/** Null when the server cannot be reached or is too old to have these settings. */
export async function loadServerSettings(fetchImpl: typeof fetch = fetch): Promise<ServerView | null> {
  try {
    const res = await fetchImpl("/api/server/settings")
    return res.ok ? await res.json() : null
  } catch {
    return null
  }
}

export async function saveServerSettings(
  change: Change,
  fetchImpl: typeof fetch = fetch,
): Promise<{ view: ServerView; error: null } | { view: null; error: string }> {
  try {
    const res = await send("/api/server/settings", "PATCH", change, fetchImpl)
    const body = await res.json().catch(() => null)
    if (res.ok && body) return { view: body, error: null }
    return { view: null, error: detailOf(body) ?? "The settings could not be saved." }
  } catch {
    return { view: null, error: UNREACHABLE }
  }
}

export async function runModelTest(body: TestBody, fetchImpl: typeof fetch = fetch): Promise<TestResult> {
  try {
    const res = await send("/api/ai/test", "POST", body, fetchImpl)
    const answer = await res.json()
    return res.ok ? answer : { ok: false, error: detailOf(answer) ?? undefined }
  } catch {
    return { ok: false, error: UNREACHABLE }
  }
}
