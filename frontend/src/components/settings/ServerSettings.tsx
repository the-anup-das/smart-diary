"use client"
import * as React from "react"
import { Button } from "@/components/ui/Button"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card"
import { ToggleSwitch } from "@/components/ui/ToggleSwitch"
import { CLOUD_PRESETS, LOCAL_PRESETS, OPENAI_ADDRESS, type Preset, presetFor } from "@/lib/providers"
import {
  type Change,
  type Edits,
  type KeyEdit,
  type SecretName,
  type ServerView,
  type SettingKey,
  type Target,
  type TestResult,
  cardChange,
  fieldText,
  hasChange,
  keyField,
  loadServerSettings,
  NO_KEY_EDIT,
  runModelTest,
  saveServerSettings,
  testBody,
  withoutSent,
} from "@/lib/serverSettings"
import { ListedModels, ModelTestResult } from "./ModelTestResult"

const inputClass = "w-full rounded-xl border border-black/10 dark:border-white/10 bg-transparent px-3 py-2 text-sm font-mono text-foreground focus:outline-none focus:ring-2 focus:ring-primary/50"
const linkClass = "text-xs font-medium text-primary hover:underline cursor-pointer"
const noteClass = "text-xs text-gray-500"

const ENVIRONMENT_HAS_EMBEDDER = "The environment file sets an address for memory indexing. Remove it there to use the cloud provider."

type Save = (change: Change) => Promise<{ view: ServerView | null; error: string | null }>
type CardProps = { view: ServerView; save: Save; saving: boolean }

/** The owner's screen: which providers this server uses, what they cost, and who may join. */
export function ServerSettings() {
  const [view, setView] = React.useState<ServerView | null>(null)
  const [loading, setLoading] = React.useState(true)
  // One save at a time, so that an older answer never replaces a newer one.
  const [saving, setSaving] = React.useState(false)

  React.useEffect(() => {
    loadServerSettings().then((loaded) => {
      setView(loaded)
      setLoading(false)
    })
  }, [])

  const save: Save = async (change) => {
    setSaving(true)
    const answer = await saveServerSettings(change)
    if (answer.view) setView(answer.view)
    setSaving(false)
    return answer
  }

  if (loading) return <div className="text-gray-500 animate-pulse p-4">Loading server settings...</div>
  if (!view) return <div className="text-gray-500 p-4">The server settings could not be loaded.</div>

  const card = { view, save, saving }
  return (
    <div className="space-y-6">
      <CloudCard {...card} />
      <LocalCard {...card} />
      <MemoryCard {...card} />
      <PricesCard {...card} />
      <AccountsCard {...card} />
    </div>
  )
}

/** The unsaved state of one card and what its Save button sends. */
function useCard({ view, save }: CardProps, keys: readonly SettingKey[], secret?: SecretName) {
  const [edits, setEdits] = React.useState<Edits>({})
  const [key, setKeyEdit] = React.useState<KeyEdit>(NO_KEY_EDIT)
  const [message, setMessage] = React.useState<{ ok: boolean; text: string } | null>(null)
  const [testing, setTesting] = React.useState(false)
  const [result, setResult] = React.useState<TestResult | null>(null)
  // Raised by every edit: the answer to a test of older values is dropped.
  const versionRef = React.useRef(0)

  const touched = () => {
    versionRef.current += 1
    setMessage(null)
    setResult(null)
  }
  const edit = (values: Edits) => {
    touched()
    setEdits((now) => ({ ...now, ...values }))
  }
  const editKey = (next: KeyEdit) => {
    touched()
    setKeyEdit(next)
  }
  const reset = (name: SettingKey) => {
    touched()
    setEdits((now) => Object.fromEntries(Object.entries(now).filter(([k]) => k !== name)))
  }

  const change = cardChange(view, keys, edits, secret && { name: secret, edit: key })

  const submit = async (describe: (after: ServerView) => string = () => "Saved.") => {
    setMessage(null)
    const { view: after, error } = await save(change)
    if (after) {
      setEdits((now) => withoutSent(now, edits))
      setKeyEdit((now) => (now === key ? NO_KEY_EDIT : now))
      setMessage({ ok: true, text: describe(after) })
    } else {
      setMessage({ ok: false, text: error ?? "" })
    }
  }

  const test = async (target: Target) => {
    const body = testBody(target, view, edits, key)
    if (!body) return
    const version = versionRef.current
    setTesting(true)
    setMessage(null)
    setResult(null)
    const answer = await runModelTest(body)
    setTesting(false)
    if (version !== versionRef.current) return
    setResult(answer)
    // Not through edit(), which would clear the result just shown.
    if (target === "embedding" && answer.ok && answer.dims) {
      const dims = String(answer.dims)
      setEdits((now) => ({ ...now, embedding_dims: dims }))
    }
  }

  return { view, edits, edit, reset, key, editKey, change, submit, message, testing, result, test }
}
type CardState = ReturnType<typeof useCard>

function CloudCard(props: CardProps) {
  const card = useCard(props, ["cloud_base_url", "cloud_model"], "cloud_api_key")
  return (
    <SettingsCard title="Cloud model" description="The provider that reads entries when the cloud model is chosen.">
      <ProviderFields card={card} presets={CLOUD_PRESETS} presetLabel="Provider" address="cloud_base_url" secret="cloud_api_key" />
      <TextField card={card} name="cloud_model" label="Model name" />
      <TestRow card={card} target="cloud" />
      <SaveRow card={card} saving={props.saving} />
    </SettingsCard>
  )
}

function LocalCard(props: CardProps) {
  const card = useCard(props, ["local_base_url", "local_model", "local_default", "local_fallback"], "local_api_key")
  return (
    <SettingsCard title="Local model" description="A server you run yourself. It must speak the OpenAI API.">
      <ProviderFields card={card} presets={LOCAL_PRESETS} presetLabel="Server" address="local_base_url" secret="local_api_key" />
      <TextField card={card} name="local_model" label="Model name, as the server lists it" />
      <div>
        <SwitchField card={card} name="local_default" label="Use the local model by default" />
        <SwitchField card={card} name="local_fallback" label="Fall back to the cloud model when the local one fails" />
      </div>
      <TestRow card={card} target="local" />
      <SaveRow card={card} saving={props.saving} />
    </SettingsCard>
  )
}

function MemoryCard(props: CardProps) {
  const { view, saving } = props
  const card = useCard(props, ["embedding_base_url", "embedding_model", "embedding_dims"], "embedding_api_key")
  // Chosen here while no address is in force yet, so there is nothing else to tell it from.
  const [choseOwn, setChoseOwn] = React.useState(false)
  const typed = card.edits.embedding_base_url
  const own = typed === undefined ? choseOwn || !!view.settings.embedding_base_url : typed !== null
  const incomplete = own && !view.settings.embedding_base_url && !fieldText(view, "embedding_base_url", card.edits).trim()

  const choose = (ownServer: boolean) => {
    setChoseOwn(ownServer)
    card.editKey(NO_KEY_EDIT)
    if (ownServer || !view.settings.embedding_base_url) card.reset("embedding_base_url")
    else card.edit({ embedding_base_url: null })
  }

  const submit = () =>
    card.submit((after) => {
      setChoseOwn(false)
      return !own && after.settings.embedding_base_url ? ENVIRONMENT_HAS_EMBEDDER : "Saved."
    })

  return (
    <div className="space-y-2">
      <SettingsCard title="Memory indexing" description="Turns entries into the long-term memory that chat and analyses look things up in.">
        <div className="flex flex-col sm:flex-row rounded-xl border border-black/10 dark:border-white/15 overflow-hidden text-sm" role="radiogroup" aria-label="Memory indexing">
          {[false, true].map((ownServer) => (
            <button key={String(ownServer)} type="button" role="radio" aria-checked={own === ownServer} onClick={() => choose(ownServer)}
              className={`flex-1 px-4 py-2 cursor-pointer transition-colors ${own === ownServer ? "bg-primary text-white" : "hover:bg-black/5 dark:hover:bg-white/5"}`}>
              {ownServer ? "Use my own server" : "Use the cloud provider"}
            </button>
          ))}
        </div>
        {own ? (
          <>
            <TextField card={card} name="embedding_base_url" label="Address" />
            <KeyInput card={card} secret="embedding_api_key" address="embedding_base_url" optional />
          </>
        ) : (
          <div className="space-y-1">
            <p className={noteClass}>Not every provider offers this. Use Test to check.</p>
            {view.sources.embedding_base_url === "environment" && <p className="text-xs text-danger">{ENVIRONMENT_HAS_EMBEDDER}</p>}
          </div>
        )}
        <TextField card={card} name="embedding_model" label="Model name" />
        <TextField card={card} name="embedding_dims" label="Vector size" inputMode="numeric" />
        <TestRow card={card} target="embedding" disabled={incomplete} />
        <SaveRow card={card} saving={saving} onSave={submit} disabled={incomplete} />
      </SettingsCard>
      <p className={`${noteClass} px-2`}>Changing this starts a new, empty memory. Each person can rebuild theirs under Data &amp; Security.</p>
    </div>
  )
}

function PricesCard(props: CardProps) {
  const card = useCard(props, ["price_in_per_m", "price_out_per_m"])
  return (
    <SettingsCard title="Prices" description="Used only for the cost estimate. Leave empty to hide it.">
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <TextField card={card} name="price_in_per_m" label="Input price per million tokens, in US dollars" inputMode="decimal" />
        <TextField card={card} name="price_out_per_m" label="Output price per million tokens, in US dollars" inputMode="decimal" />
      </div>
      <SaveRow card={card} saving={props.saving} />
    </SettingsCard>
  )
}

function AccountsCard(props: CardProps) {
  const card = useCard(props, ["allow_registration"])
  return (
    <SettingsCard title="Accounts">
      <SwitchField card={card} name="allow_registration" label="Allow new people to sign up" />
      <SaveRow card={card} saving={props.saving} />
    </SettingsCard>
  )
}

function SettingsCard({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">{title}</CardTitle>
        {description && <p className="text-sm text-gray-500">{description}</p>}
      </CardHeader>
      <CardContent className="space-y-4">{children}</CardContent>
    </Card>
  )
}

/** The provider, its address (typed only for Custom) and its key. */
function ProviderFields({ card, presets, presetLabel, address, secret }: {
  card: CardState; presets: Preset[]; presetLabel: string; address: "cloud_base_url" | "local_base_url"; secret: SecretName
}) {
  // Custom is a choice of its own: the address it starts from may still be a preset's.
  const [custom, setCustom] = React.useState(false)
  const shown = fieldText(card.view, address, card.edits)
  const preset = custom ? presets.find((p) => p.id === "custom")! : presetFor(presets, shown)

  const choose = (id: string) => {
    const chosen = presets.find((p) => p.id === id)!
    setCustom(id === "custom")
    card.edit({ [address]: id === "custom" ? shown : (chosen.baseUrl ?? OPENAI_ADDRESS) })
  }

  return (
    <>
      <div className="space-y-1">
        <label className="block text-xs text-gray-500">
          {presetLabel}
          <select className={`${inputClass} mt-1 font-sans cursor-pointer`} value={preset.id} onChange={(e) => choose(e.target.value)}>
            {presets.map((p) => <option key={p.id} value={p.id} className="bg-background text-foreground">{p.label}</option>)}
          </select>
        </label>
        <p className={noteClass}>{preset.hint}</p>
      </div>
      <TextField card={card} name={address} label="Address" readOnly={preset.id !== "custom"} onEdit={() => setCustom(true)} onHandBack={() => setCustom(false)} />
      <KeyInput card={card} secret={secret} address={address} optional={!preset.needsKey} />
    </>
  )
}

function TextField({ card, name, label, readOnly, inputMode, onEdit, onHandBack }: {
  card: CardState; name: SettingKey; label: string; readOnly?: boolean; inputMode?: "numeric" | "decimal"
  onEdit?: () => void; onHandBack?: () => void
}) {
  const { view, edits } = card
  return (
    <div className="space-y-1">
      <label className="block text-xs text-gray-500">
        {label}
        <input className={`${inputClass} mt-1 ${readOnly ? "opacity-60" : ""}`} value={fieldText(view, name, edits)} readOnly={readOnly} inputMode={inputMode}
          placeholder={view.sources[name] === "saved" ? "" : fieldText(view, name, {})}
          onChange={(e) => { onEdit?.(); card.edit({ [name]: e.target.value }) }} autoComplete="off" spellCheck={false} />
      </label>
      <SourceNote card={card} name={name} onHandBack={() => { onHandBack?.(); card.edit({ [name]: "" }) }} />
    </div>
  )
}

function SwitchField({ card, name, label }: { card: CardState; name: SettingKey; label: string }) {
  return (
    <div>
      <ToggleSwitch label={label} checked={!!(card.edits[name] ?? card.view.settings[name])} onChange={(value: boolean) => card.edit({ [name]: value })} />
      <SourceNote card={card} name={name} onHandBack={() => card.edit({ [name]: null })} />
    </div>
  )
}

/** Where a value comes from, and the way back to the environment file for a saved one. */
function SourceNote({ card, name, onHandBack }: { card: CardState; name: SettingKey; onHandBack: () => void }) {
  const source = card.view.sources[name]
  if (source === "environment" && card.change.set[name] === undefined) return <p className={noteClass}>From the environment file</p>
  if (source !== "saved") return null
  if (card.change.unset.includes(name)) return <p className={noteClass}>The environment file applies after you save.</p>
  return <button type="button" className={linkClass} onClick={onHandBack}>Use the environment file</button>
}

function KeyInput({ card, secret, address, optional }: { card: CardState; secret: SecretName; address: SettingKey; optional?: boolean }) {
  const { view, edits, key, editKey } = card
  const inputId = React.useId()
  // Read-only until it is used: browsers fill a saved sign-in password into a field like this one.
  const [ready, setReady] = React.useState(false)
  const typedAddress = edits[address]
  const field = keyField(view, secret, typeof typedAddress === "string" ? typedAddress : null, key)
  const label = optional ? "API key (optional)" : "API key"

  return (
    <div className="space-y-1">
      {field.input ? <label htmlFor={inputId} className="block text-xs text-gray-500">{label}</label> : <p className="text-xs text-gray-500">{label}</p>}
      {field.input && (
        <input id={inputId} type="password" autoComplete="off" className={inputClass} value={key.typed} readOnly={!ready}
          onPointerDown={() => setReady(true)} onFocus={() => setReady(true)}
          onChange={(e) => editKey({ ...key, typed: e.target.value })} spellCheck={false} />
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {field.message && <p className={field.warning ? "text-xs text-danger" : noteClass}>{field.message}</p>}
        {field.canReplace && <button type="button" className={linkClass} onClick={() => editKey({ ...NO_KEY_EDIT, replacing: true })}>Replace</button>}
        {field.canRemove && <button type="button" className={linkClass} onClick={() => editKey({ ...NO_KEY_EDIT, remove: true })}>Remove</button>}
        {field.canCancel && <button type="button" className={linkClass} onClick={() => editKey(NO_KEY_EDIT)}>Cancel</button>}
      </div>
    </div>
  )
}

function TestRow({ card, target, disabled }: { card: CardState; target: Target; disabled?: boolean }) {
  const testable = testBody(target, card.view, card.edits, card.key) !== null
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-3 flex-wrap">
        <Button type="button" variant="secondary" size="sm" onClick={() => card.test(target)} disabled={disabled || card.testing || !testable}>
          {card.testing ? "Testing…" : "Test"}
        </Button>
        {!testable && <p className={noteClass}>Save first, then test.</p>}
        {card.result && <ModelTestResult result={card.result} />}
      </div>
      <ListedModels result={card.result} />
    </div>
  )
}

function SaveRow({ card, saving, onSave, disabled }: { card: CardState; saving: boolean; onSave?: () => void; disabled?: boolean }) {
  return (
    <div className="pt-4 border-t border-black/5 dark:border-white/5 flex justify-end items-center gap-4">
      {card.message && <span role="status" className={`min-w-0 break-words text-sm fade-in ${card.message.ok ? "text-success" : "text-danger"}`}>{card.message.text}</span>}
      <Button type="button" size="sm" onClick={() => (onSave ? onSave() : card.submit())} disabled={disabled || saving || !hasChange(card.change)} className="px-6">
        Save
      </Button>
    </div>
  )
}
