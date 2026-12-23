"use client"
import * as React from "react"
import { Button } from "@/components/ui/Button"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card"
import { ToggleSwitch } from "@/components/ui/ToggleSwitch"
import { CLOUD_PRESETS, LOCAL_PRESETS, type Preset } from "@/lib/providers"
import {
  type Change,
  type Edits,
  type KeyEdit,
  type KeyField,
  type SecretName,
  type ServerView,
  type SettingKey,
  type Target,
  type TestResult,
  addressChanged,
  cardChange,
  chooseEmbedder,
  chooseProvider,
  ENVIRONMENT_HAS_EMBEDDER,
  fieldText,
  handBackEmbedder,
  hasChange,
  hasSavedKey,
  keyAfterReload,
  keyField,
  keyToSend,
  loadServerSettings,
  lostAnswer,
  memoryChoice,
  memorySaved,
  NO_KEY_EDIT,
  providerChoice,
  runModelTest,
  saveServerSettings,
  sourceNote,
  testBody,
  typeKey,
  unusedEmbedderKey,
  withoutSent,
} from "@/lib/serverSettings"
import { usePersonFetch } from "@/lib/usePersonFetch"
import { ListedModels, ModelTestResult } from "./ModelTestResult"

const inputClass = "w-full rounded-xl border border-black/10 dark:border-white/10 bg-transparent px-3 py-2 text-sm font-mono text-foreground focus:outline-none focus:ring-2 focus:ring-primary/50"
const linkClass = "text-xs font-medium text-primary hover:underline cursor-pointer"
const noteClass = "text-xs text-gray-500"

type Save = (change: Change) => Promise<{ view: ServerView | null; error: string | null; outcome: "saved" | "refused" | "changed" | "lost" }>
/** `blocked` while nothing may be sent. `reloads` counts how often the settings were loaded again, `lost` says that the last time was after a lost answer. */
type CardProps = { view: ServerView; save: Save; blocked: boolean; reloads: { count: number; lost: boolean }; loadAgain: (() => void) | null }

/** The owner's screen: which providers this server uses, what they cost, and who may join. */
export function ServerSettings() {
  const personFetch = usePersonFetch()
  const [view, setView] = React.useState<ServerView | null>(null)
  const [loading, setLoading] = React.useState(true)
  // One save at a time, so that an older answer never replaces a newer one.
  const [saving, setSaving] = React.useState(false)
  // Why the settings must be loaded again before anything is sent, until that worked.
  const [outdated, setOutdated] = React.useState<"lost" | "changed" | null>(null)
  const [reloads, setReloads] = React.useState({ count: 0, lost: false })

  React.useEffect(() => {
    loadServerSettings(personFetch).then((loaded) => {
      setView(loaded)
      setLoading(false)
    })
  }, [personFetch])

  const reload = async (why: "lost" | "changed") => {
    const loaded = await loadServerSettings(personFetch)
    if (loaded) {
      setView(loaded)
      setReloads((now) => ({ count: now.count + 1, lost: why === "lost" }))
    }
    setOutdated(loaded ? null : why)
  }
  const save: Save = async (change) => {
    setSaving(true)
    const answer = await saveServerSettings(change, personFetch)
    if (answer.view) setView(answer.view)
    if (answer.outcome === "lost" || answer.outcome === "changed") await reload(answer.outcome)
    setSaving(false)
    return answer
  }
  const loadAgain = async () => {
    if (!outdated) return
    setSaving(true)
    await reload(outdated)
    setSaving(false)
  }

  if (loading) return <div className="text-gray-500 animate-pulse p-4">Loading server settings...</div>
  if (!view) return <div className="text-gray-500 p-4">The server settings could not be loaded.</div>

  const card = { view, save, blocked: saving || outdated !== null, reloads, loadAgain: outdated && !saving ? loadAgain : null }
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
function useCard({ view, save, blocked, reloads, loadAgain }: CardProps, keys: readonly SettingKey[], secret?: SecretName) {
  const personFetch = usePersonFetch()
  const [edits, setEdits] = React.useState<Edits>({})
  const [key, setKeyEdit] = React.useState<KeyEdit>(NO_KEY_EDIT)
  // The key that went with a save whose answer is not known.
  const [sentKey, setSentKey] = React.useState<KeyEdit | null>(null)
  // Whether a key was already saved before the last save.
  const [hadKey, setHadKey] = React.useState(false)
  const [message, setMessage] = React.useState<{ ok: boolean; text: string; lost?: boolean; changed?: boolean } | null>(null)
  // What to say about a lost answer, once the settings were loaded again.
  const [afterLost, setAfterLost] = React.useState<string | null>(null)
  const [testing, setTesting] = React.useState(false)
  const [result, setResult] = React.useState<TestResult | null>(null)
  // Raised by every edit and reload: the answer to a test of older values is dropped.
  const versionRef = React.useRef(0)

  const [seenReloads, setSeenReloads] = React.useState(reloads)
  if (seenReloads !== reloads) {
    setSeenReloads(reloads)
    setResult(null)
    const sent = reloads.lost ? sentKey : null
    setSentKey(null)
    // Once per save: another card's reload knows nothing of this card's lost key.
    if (afterLost === null) setAfterLost(lostAnswer(view, keys, edits, secret && { name: secret, edit: key, sent, hadKey }))
    if (secret) setKeyEdit(keyAfterReload(view, secret, edits, key, sent))
  }
  React.useLayoutEffect(() => {
    versionRef.current += 1
  }, [reloads])

  const touched = () => {
    versionRef.current += 1
    // A lost answer stays in view until the settings were loaded again and its outcome is told.
    setMessage((now) => (now?.lost && afterLost === null ? now : null))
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
  const replaceEdits = (next: Edits) => {
    touched()
    setEdits(next)
  }

  const change = cardChange(view, keys, edits, secret && { name: secret, edit: key })

  const submit = async (describe: (after: ServerView) => { ok: boolean; text: string } = () => ({ ok: true, text: "Saved." })) => {
    // A test of what the card showed before says nothing about what is saved.
    versionRef.current += 1
    setResult(null)
    setMessage(null)
    setAfterLost(null)
    setSentKey(secret && change.secrets[secret] ? key : null)
    setHadKey(!!secret && hasSavedKey(view, secret))
    const { view: after, error, outcome } = await save(change)
    if (outcome !== "lost") setSentKey(null)
    if (after) {
      setEdits((now) => withoutSent(now, edits))
      setKeyEdit((now) => (now === key ? NO_KEY_EDIT : now))
      setMessage(describe(after))
    } else {
      setMessage({ ok: false, text: error ?? "", lost: outcome === "lost", changed: outcome === "changed" })
    }
  }

  const test = async (target: Target) => {
    const body = testBody(target, view, edits, key)
    if (!body) return
    const version = versionRef.current
    setTesting(true)
    setMessage(null)
    setResult(null)
    const answer = await runModelTest(body, personFetch)
    setTesting(false)
    if (version !== versionRef.current) return
    setResult(answer)
    // Not through edit(), which would clear the result just shown.
    if (target === "embedding" && answer.ok && answer.dims) {
      const dims = String(answer.dims)
      setEdits((now) => ({ ...now, embedding_dims: dims }))
    }
  }

  // The settings were loaded again by then, so the card shows the new address.
  const changedText = message?.changed && !blocked && secret ? addressChanged(view, secret, edits) : null
  const shownMessage = message?.lost && afterLost ? { ...message, text: afterLost } : message && changedText ? { ...message, text: changedText } : message
  return { view, edits, edit, replaceEdits, key, editKey, change, submit, message: shownMessage, testing, result, test, blocked, loadAgain }
}
type CardState = ReturnType<typeof useCard>

function CloudCard(props: CardProps) {
  const card = useCard(props, ["cloud_base_url", "cloud_model"], "cloud_api_key")
  return (
    <SettingsCard title="Cloud model" description="The provider that reads entries when the cloud model is chosen.">
      <ProviderFields card={card} presets={CLOUD_PRESETS} presetLabel="Provider" address="cloud_base_url" secret="cloud_api_key" />
      <TextField card={card} name="cloud_model" label="Model name" />
      <TestRow card={card} target="cloud" />
      <SaveRow card={card} />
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
      <SaveRow card={card} />
    </SettingsCard>
  )
}

function MemoryCard(props: CardProps) {
  const { view } = props
  const card = useCard(props, ["embedding_base_url", "embedding_model", "embedding_dims"], "embedding_api_key")
  const { own, incomplete, environmentWins } = memoryChoice(view, card.edits)
  const unusedKey = unusedEmbedderKey(view, card.key)

  // A key belongs to the choice it was typed under.
  const choose = (next: Edits) => {
    card.editKey(NO_KEY_EDIT)
    card.replaceEdits(next)
  }

  return (
    <div className="space-y-2">
      <SettingsCard title="Memory indexing" description="Turns entries into the long-term memory that chat and analyses look things up in.">
        <div className="flex flex-col sm:flex-row rounded-xl border border-black/10 dark:border-white/15 overflow-hidden text-sm" role="radiogroup" aria-label="Memory indexing">
          {[false, true].map((ownServer) => (
            <button key={String(ownServer)} type="button" role="radio" aria-checked={own === ownServer} onClick={() => own !== ownServer && choose(chooseEmbedder(view, card.edits, ownServer))}
              className={`flex-1 px-4 py-2 cursor-pointer transition-colors ${own === ownServer ? "bg-primary text-white" : "hover:bg-black/5 dark:hover:bg-white/5"}`}>
              {ownServer ? "Use my own server" : "Use the cloud provider"}
            </button>
          ))}
        </div>
        {own ? (
          <>
            <TextField card={card} name="embedding_base_url" label="Address" onHandBack={() => choose(handBackEmbedder(view, card.edits))} />
            <KeyInput card={card} secret="embedding_api_key" optional />
          </>
        ) : (
          <div className="space-y-1">
            <p className={noteClass}>Not every provider offers this. Use Test to check.</p>
            {environmentWins && <p className="text-xs text-danger">{ENVIRONMENT_HAS_EMBEDDER}</p>}
            {unusedKey && <KeyStatus card={card} field={unusedKey} />}
          </div>
        )}
        <TextField card={card} name="embedding_model" label="Model name" />
        <TextField card={card} name="embedding_dims" label="Vector size" inputMode="numeric" />
        <TestRow card={card} target="embedding" disabled={incomplete} />
        <SaveRow card={card} onSave={() => card.submit((after) => memorySaved(own, after))} disabled={incomplete} />
      </SettingsCard>
      <p className={`${noteClass} px-2`}>Changing the model or its vector size starts a new, empty memory. Each person can rebuild theirs under Data &amp; Security.</p>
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
      <SaveRow card={card} />
    </SettingsCard>
  )
}

function AccountsCard(props: CardProps) {
  const card = useCard(props, ["allow_registration"])
  return (
    <SettingsCard title="Accounts">
      <SwitchField card={card} name="allow_registration" label="Allow new people to sign up" />
      <SaveRow card={card} />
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
  const [custom, setCustom] = React.useState(false)
  const { options, selected, canType } = providerChoice(presets, card.view, address, card.edits, custom)

  const choose = (id: string) => {
    setCustom(id === "custom")
    card.edit({ [address]: chooseProvider(presets, card.view, address, card.edits, id) })
  }

  return (
    <>
      <div className="space-y-1">
        <label className="block text-xs text-gray-500">
          {presetLabel}
          <select className={`${inputClass} mt-1 font-sans cursor-pointer`} value={selected.id} onChange={(e) => choose(e.target.value)}>
            {options.map((p) => <option key={p.id} value={p.id} className="bg-background text-foreground">{p.label}</option>)}
          </select>
        </label>
        {selected.hint && <p className={noteClass}>{selected.hint}</p>}
      </div>
      <TextField card={card} name={address} label="Address" readOnly={!canType} onEdit={() => setCustom(true)} onHandBack={() => { setCustom(false); card.edit({ [address]: "" }) }} />
      <KeyInput card={card} secret={secret} optional={!selected.needsKey} />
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
      <SourceNote card={card} name={name} onHandBack={onHandBack ?? (() => card.edit({ [name]: "" }))} />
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

function SourceNote({ card, name, onHandBack }: { card: CardState; name: SettingKey; onHandBack: () => void }) {
  const note = sourceNote(card.view, name, card.change)
  if (!note) return null
  if ("text" in note) return <p className={noteClass}>{note.text}</p>
  return <button type="button" className={linkClass} onClick={onHandBack}>{note.handBack}</button>
}

function KeyInput({ card, secret, optional }: { card: CardState; secret: SecretName; optional?: boolean }) {
  const { view, edits, key, editKey } = card
  const inputId = React.useId()
  // Read-only until it is used: browsers fill a saved sign-in password into a field like this one.
  const [ready, setReady] = React.useState(false)
  const field = keyField(view, secret, edits, key)
  const label = optional ? "API key (optional)" : "API key"

  return (
    <div className="space-y-1">
      {field.input ? <label htmlFor={inputId} className="block text-xs text-gray-500">{label}</label> : <p className="text-xs text-gray-500">{label}</p>}
      {field.input && (
        <input id={inputId} type="password" autoComplete="off" className={`${inputClass} disabled:opacity-60`} value={keyToSend(view, secret, edits, key).typed} readOnly={!ready} disabled={field.disabled}
          onPointerDown={() => setReady(true)} onFocus={() => setReady(true)}
          onChange={(e) => editKey(typeKey(view, secret, edits, key, e.target.value))} spellCheck={false} />
      )}
      <KeyStatus card={card} field={field} />
    </div>
  )
}

function KeyStatus({ card: { editKey }, field }: { card: CardState; field: KeyField }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      {field.message && <p className={field.warning ? "text-xs text-danger" : noteClass}>{field.message}</p>}
      {field.canReplace && <button type="button" className={linkClass} onClick={() => editKey({ ...NO_KEY_EDIT, replacing: true })}>Replace</button>}
      {field.canRemove && <button type="button" className={linkClass} onClick={() => editKey({ ...NO_KEY_EDIT, remove: true })}>Remove</button>}
      {field.canCancel && <button type="button" className={linkClass} onClick={() => editKey(NO_KEY_EDIT)}>Cancel</button>}
    </div>
  )
}

function TestRow({ card, target, disabled }: { card: CardState; target: Target; disabled?: boolean }) {
  const testable = testBody(target, card.view, card.edits, card.key) !== null
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-3 flex-wrap">
        <Button type="button" variant="secondary" size="sm" onClick={() => card.test(target)} disabled={disabled || card.blocked || card.testing || !testable}>
          {card.testing ? "Testing…" : "Test"}
        </Button>
        {!testable && !disabled && <p className={noteClass}>Save first, then test.</p>}
        {card.result && <ModelTestResult result={card.result} />}
      </div>
      <ListedModels result={card.result} />
    </div>
  )
}

function SaveRow({ card, onSave, disabled }: { card: CardState; onSave?: () => void; disabled?: boolean }) {
  return (
    <div className="pt-4 border-t border-black/5 dark:border-white/5 flex justify-end items-center gap-4">
      {card.message && <span role="status" className={`min-w-0 break-words text-sm fade-in ${card.message.ok ? "text-success" : "text-danger"}`}>{card.message.text}</span>}
      {card.loadAgain && <button type="button" className={linkClass} onClick={card.loadAgain}>Load the settings again</button>}
      <Button type="button" size="sm" onClick={() => (onSave ? onSave() : card.submit())} disabled={disabled || card.blocked || !hasChange(card.change)} className="px-6">
        Save
      </Button>
    </div>
  )
}
