"use client"
import * as React from "react"
import { Button } from "@/components/ui/Button"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card"
import { ToggleSwitch } from "@/components/ui/ToggleSwitch"
import { type AIChoice, type AIConfig, aiChoice, isPending, serverLine } from "@/lib/aiChoice"
import { fetchFresh } from "@/lib/fetcher"
import { diffPreferences, patchPreferences, withServerValues } from "@/lib/preferences"
import { runModelTest, type TestResult } from "@/lib/serverSettings"
import { useAnswer } from "@/lib/useAnswer"
import { EgressPanel } from "./EgressPanel"
import { ListedModels, ModelTestResult } from "./ModelTestResult"

const loadConfig = () => fetchFresh<AIConfig>("/api/ai/config")

export function AIPrefSettings() {
  const [prefs, setPrefs] = React.useState<any>(null)
  // As the server last had them from this page, so that a save sends only what was changed here.
  const [saved, setSaved] = React.useState<Record<string, unknown>>({})
  const [loading, setLoading] = React.useState(true)
  const [saving, setSaving] = React.useState(false)
  const [saveMessage, setSaveMessage] = React.useState("")
  const hideMessageRef = React.useRef<ReturnType<typeof setTimeout>>(undefined)
  // Raised whenever what the server says about the choice may have changed.
  const [revision, setRevision] = React.useState(0)
  const { now, last: config } = useAnswer(loadConfig, revision)

  React.useEffect(() => {
    fetch("/api/users/me")
      .then(res => res.json())
      .then(data => {
        if (!data.detail) {
           setSaved(data.preferences || {})
           setPrefs(data.preferences || {})
        }
        setLoading(false)
      })
      .catch(err => {
        console.error(err)
        setLoading(false)
      })
  }, [])

  // The owner may have changed the servers while this page was out of sight.
  React.useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === "visible") setRevision(n => n + 1)
    }
    document.addEventListener("visibilitychange", onVisible)
    return () => document.removeEventListener("visibilitychange", onVisible)
  }, [])

  const updatePref = (key: string, value: any) => {
    setPrefs((p: any) => ({ ...p, [key]: value }))
  }

  const handleSave = async () => {
    setSaving(true)
    clearTimeout(hideMessageRef.current)
    setSaveMessage("")
    const edited = prefs ?? {}
    const change = diffPreferences(saved, edited)
    if (await patchPreferences(change)) {
      setSaved(edited)
      setSaveMessage("Preferences updated successfully!")
    } else {
      setSaveMessage("Failed to update preferences.")
      // The server may have saved it and only the answer was lost.
      const me = await fetchFresh<{ preferences?: Record<string, unknown> | null }>("/api/users/me")
      if (me) setSaved(withServerValues(saved, change, me.preferences ?? {}))
    }
    setRevision(n => n + 1)
    hideMessageRef.current = setTimeout(() => setSaveMessage(""), 3000)
    setSaving(false)
  }

  if (loading) return <div className="text-gray-500 animate-pulse p-4">Loading preferences...</div>

  const chosen = aiChoice(prefs, config)
  const savedChoice = aiChoice(saved, config)

  return (
    <Card className="glass-panel">
      <CardHeader>
        <CardTitle className="text-xl">AI Engine Configuration</CardTitle>
        <p className="text-sm text-gray-500">Choose which model reads your journal, and fine-tune how it analyses it.</p>
      </CardHeader>
      <CardContent className="space-y-6">

        <ModelPanel chosen={chosen} saved={savedChoice} updatePref={updatePref} config={config} answer={saving ? undefined : now} />
        <EgressPanel revision={revision} saving={saving} pending={isPending(chosen, savedChoice)} />

        <div className="space-y-1">
           <ToggleSwitch
              label="Pause AI Analysis"
              description="Temporarily skip AI processing and keep entries as plain text only."
              checked={!!prefs?.pause_ai}
              onChange={(val: any) => updatePref('pause_ai', val)}
           />
        </div>

        <div className="space-y-3 pt-4 border-t border-black/5 dark:border-white/5">
          <label className="text-sm font-medium text-gray-900 dark:text-gray-100">Custom AI Persona</label>
          <p className="text-xs text-gray-500">Add an instruction for the AI like "Act as a stoic philosopher".</p>
          <textarea
            className="w-full rounded-xl border border-black/10 dark:border-white/10 bg-transparent p-3 text-sm focus:outline-none focus:ring-2 focus:ring-primary/50"
            rows={3}
            placeholder="Focus on actionable advice..."
            value={prefs?.custom_persona_prompt || ""}
            onChange={(e) => updatePref('custom_persona_prompt', e.target.value)}
          />
        </div>

        <div className="space-y-1 pt-4 border-t border-black/5 dark:border-white/5">
           <p className="text-sm font-medium text-gray-900 dark:text-gray-100 mb-2">Widget Visibility</p>
           <ToggleSwitch
              label="Hide Mood Score"
              checked={!!prefs?.hide_mood}
              onChange={(val: any) => updatePref('hide_mood', val)}
           />
           <ToggleSwitch
              label="Hide Grammar Fixes"
              checked={!!prefs?.hide_grammar}
              onChange={(val: any) => updatePref('hide_grammar', val)}
           />
           <ToggleSwitch
              label="Hide Cognitive Reframes"
              checked={!!prefs?.hide_reframes}
              onChange={(val: any) => updatePref('hide_reframes', val)}
           />
           <ToggleSwitch
              label="Hide Open Loops"
              checked={!!prefs?.hide_open_loops}
              onChange={(val: any) => updatePref('hide_open_loops', val)}
           />
           <ToggleSwitch
              label="Hide Word Target"
              checked={!!prefs?.hide_word_target}
              onChange={(val: any) => updatePref('hide_word_target', val)}
           />
           <ToggleSwitch
              label="Hide Decision Junction"
              checked={!!prefs?.hide_decisions}
              onChange={(val: any) => updatePref('hide_decisions', val)}
           />
           <ToggleSwitch
              label="Hide 3-Minute Reset prompts"
              description="Hides the reset suggestions in the editor and after analysis. The practice stays available on the Energy page."
              checked={!!prefs?.hide_calm_reset}
              onChange={(val: any) => updatePref('hide_calm_reset', val)}
           />
           <ToggleSwitch
              label="Hide Wellbeing Profile"
              description="Hides the six-axis profile radar in the entry feedback and on Insights."
              checked={!!prefs?.hide_wellbeing}
              onChange={(val: any) => updatePref('hide_wellbeing', val)}
           />
           <ToggleSwitch
              label="Hide Focus Reset and Mind Fitness"
              description="Hides the Focus page, the Insights card and the cards after analysis. Entries are still analysed, so nothing is lost."
              checked={!!prefs?.hide_focus}
              onChange={(val: any) => updatePref('hide_focus', val)}
           />
        </div>


        <div className="pt-4 border-t border-black/5 dark:border-white/5 flex justify-end items-center">
          {saveMessage && <span className={`text-sm mr-4 ${saveMessage.includes('Failed') ? 'text-red-500' : 'text-green-500'} animate-in fade-in`}>{saveMessage}</span>}
          <Button onClick={handleSave} disabled={saving} className="px-6">
            {saving ? "Saving..." : "Save Changes"}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

/**
 * Cloud or local model. Every AI feature follows the choice; the fallback toggle lets the cloud model step in when
 * the local one fails or returns unusable output. Which servers those are is up to the owner. `answer` describes the
 * saved choice: undefined while it is asked for, null when it could not be had. `config` may be from before that.
 */
function ModelPanel({ chosen, saved, updatePref, config, answer }: {
  chosen: AIChoice; saved: AIChoice; updatePref: (k: string, v: any) => void; config: AIConfig | null; answer: AIConfig | null | undefined
}) {
  const { mode, fallback } = chosen
  const server = answer ? serverLine(answer, mode, saved.mode) : answer === undefined ? "Loading…" : "Could not check which server is used."

  return (
    <div className="rounded-xl border border-black/10 dark:border-white/10 bg-black/[0.02] dark:bg-white/[0.02] p-4 space-y-4">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <p className="text-sm font-semibold text-gray-800 dark:text-gray-200">AI model</p>
        <div className="flex rounded-xl border border-black/10 dark:border-white/15 overflow-hidden text-sm" role="radiogroup" aria-label="AI model location">
          {(["cloud", "local"] as const).map(m => (
            <button key={m} role="radio" aria-checked={mode === m} onClick={() => updatePref("ai_mode", m)}
              className={`px-4 py-1.5 cursor-pointer transition-colors ${mode === m ? "bg-primary text-white" : "hover:bg-black/5 dark:hover:bg-white/5"}`}>
              {m === "cloud" ? "Cloud" : "Local"}
            </button>
          ))}
        </div>
      </div>

      {mode === "local" && (
        <ToggleSwitch
          label="Fall back to the cloud model"
          description={config?.cloud_available === false
            ? "No cloud model is configured on this server, so there is nothing to fall back to."
            : `When the local model fails or returns unusable output, the same request is sent to ${config?.cloud_model || "the cloud model"}.`}
          checked={fallback}
          onChange={(val: any) => updatePref("local_llm_fallback", val)}
        />
      )}
      {mode === "cloud" && (
        <p className="text-xs text-gray-500">
          {config?.cloud_available === false ? "No cloud model is configured on this server." : <>
            Analyses, chat, weekly reviews, reset scripts and decisions use the cloud model configured on the server
            {config?.cloud_model ? <> (<span className="font-mono">{config.cloud_model}</span>)</> : null}.
          </>}
        </p>
      )}
      {server && <p className="text-xs text-gray-500 break-words">{server}</p>}

      {/* A result belongs to the choice it was made for. */}
      <ConnectionTest key={`${saved.mode} ${mode}`} disabled={mode !== saved.mode} />
      <p className="text-[11px] text-gray-400 leading-relaxed">The server addresses are set by the owner under Server.</p>
    </div>
  )
}

/** Tests the saved choice. */
function ConnectionTest({ disabled }: { disabled: boolean }) {
  const [testing, setTesting] = React.useState(false)
  const [result, setResult] = React.useState<TestResult | null>(null)

  const runTest = async () => {
    setTesting(true)
    setResult(null)
    setResult(await runModelTest({}))
    setTesting(false)
  }

  return (
    <>
      <div className="flex items-center gap-3 flex-wrap">
        <Button variant="secondary" onClick={runTest} disabled={testing || disabled}>
          {testing ? "Testing…" : "Test connection"}
        </Button>
        {disabled && <p className="text-xs text-gray-500">Save first, then test.</p>}
        {result && <ModelTestResult result={result} />}
      </div>
      <ListedModels result={result} />
    </>
  )
}
