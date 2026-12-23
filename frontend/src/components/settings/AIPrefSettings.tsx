"use client"
import * as React from "react"
import { Button } from "@/components/ui/Button"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card"
import { ToggleSwitch } from "@/components/ui/ToggleSwitch"
import { type AIChoice, type AIConfig, aiChoice, choiceStatus, cloudNote, serverLine } from "@/lib/aiChoice"
import { askWhileVisible, createAISettings, currentConfig, currentEgress, statusText } from "@/lib/aiSettings"
import { openChange, shown } from "@/lib/savedPreferences"
import { runModelTest, type TestResult } from "@/lib/serverSettings"
import { EgressPanel } from "./EgressPanel"
import { ListedModels, ModelTestResult } from "./ModelTestResult"

const TONES = { good: "text-green-500", bad: "text-red-500", plain: "text-gray-500" }

export function AIPrefSettings() {
  const [settings] = React.useState(() => createAISettings())
  const state = React.useSyncExternalStore(settings.subscribe, settings.getState, settings.getState)
  React.useEffect(() => askWhileVisible(() => void settings.ask()), [settings])

  const { attempt, saving } = state
  React.useEffect(() => {
    if (!attempt) return
    const timer = setTimeout(settings.forgetAttempt, 3000)
    return () => clearTimeout(timer)
  }, [attempt, settings])

  if (!state.tried && !state.prefs.server) return <div className="text-gray-500 animate-pulse p-4">Loading preferences...</div>

  const prefs: any = shown(state.prefs)
  const updatePref = settings.edit
  const config = currentConfig(state)
  // While the owner's defaults are asked for again, the last ones stand in for them.
  const defaults = config === undefined ? state.config.last : config
  const chosen = aiChoice(prefs, defaults)
  const saved = aiChoice(state.prefs.server, defaults)
  const status = choiceStatus(state.prefs, chosen, saved)
  const message = statusText(state)

  return (
    <Card className="glass-panel">
      <CardHeader>
        <CardTitle className="text-xl">AI Engine Configuration</CardTitle>
        <p className="text-sm text-gray-500">Choose which model reads your journal, and fine-tune how it analyses it.</p>
      </CardHeader>
      <CardContent className="space-y-6">

        <ModelPanel chosen={chosen} saved={saved} status={status} updatePref={updatePref} config={config} lastConfig={state.config.last} onRetry={settings.retry} />
        <EgressPanel report={currentEgress(state)} pending={status === "open"} />

        {prefs && <>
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
        </>}

        <div className="pt-4 border-t border-black/5 dark:border-white/5 flex justify-end items-center">
          {message && <span role="status" className={`text-sm mr-4 ${TONES[message.tone]} animate-in fade-in`}>{message.text}</span>}
          <Button onClick={settings.save} disabled={saving || !openChange(state.prefs)} className="px-6 flex-shrink-0">
            {saving ? "Saving..." : "Save Changes"}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

/**
 * Cloud or local model. Every AI feature follows the choice; the fallback toggle lets the cloud model step in when
 * the local one fails or returns unusable output. Which servers those are is up to the owner. `config` describes the
 * saved choice: undefined while it is asked for, null when it could not be had. `lastConfig` may be older.
 */
function ModelPanel({ chosen, saved, status, updatePref, config, lastConfig, onRetry }: {
  chosen: AIChoice; saved: AIChoice; status: ReturnType<typeof choiceStatus>; updatePref: (k: string, v: any) => void
  config: AIConfig | null | undefined; lastConfig: AIConfig | null; onRetry: () => void
}) {
  const loaded = status !== "not loaded"
  const mode = loaded ? chosen.mode : null
  const note = mode === "cloud" && cloudNote(config)
  const server = config === undefined ? "Loading…"
    : config === null ? "Could not check which server is used."
    // While it is not known which choice is saved, the server cannot be put next to the one on screen.
    : status === "unknown" ? null : serverLine(config, chosen.mode, saved.mode)

  return (
    <div className="rounded-xl border border-black/10 dark:border-white/10 bg-black/[0.02] dark:bg-white/[0.02] p-4 space-y-4">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <p className="text-sm font-semibold text-gray-800 dark:text-gray-200">AI model</p>
        <div className="flex rounded-xl border border-black/10 dark:border-white/15 overflow-hidden text-sm" role="radiogroup" aria-label="AI model location">
          {(["cloud", "local"] as const).map(m => (
            <button key={m} role="radio" aria-checked={mode === m} disabled={!loaded} onClick={() => updatePref("ai_mode", m)}
              className={`px-4 py-1.5 cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-default ${mode === m ? "bg-primary text-white" : "hover:bg-black/5 dark:hover:bg-white/5"}`}>
              {m === "cloud" ? "Cloud" : "Local"}
            </button>
          ))}
        </div>
      </div>

      {!loaded && (
        <div className="flex items-center gap-3 flex-wrap">
          <p className="text-sm text-danger" role="alert">Your AI choice could not be loaded.</p>
          <Button variant="secondary" size="sm" onClick={onRetry}>Try again</Button>
        </div>
      )}
      {mode === "local" && (
        <ToggleSwitch
          label="Fall back to the cloud model"
          description={config?.cloud_available === false
            ? "No cloud model is configured on this server, so there is nothing to fall back to."
            : `When the local model fails or returns unusable output, the same request is sent to ${config?.cloud_model || "the cloud model"}.`}
          checked={chosen.fallback}
          onChange={(val: any) => updatePref("local_llm_fallback", val)}
        />
      )}
      {note && <p className="text-xs text-gray-500">{note}</p>}
      {server && <p className="text-xs text-gray-500 break-words">{server}</p>}

      {/* A result belongs to the choice, the server and the model it was made for. */}
      {loaded && <ConnectionTest key={[saved.mode, mode, lastConfig?.host, lastConfig?.chat_model].join(" ")} disabled={status === "unknown" || mode !== saved.mode} />}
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
