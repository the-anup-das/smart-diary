"use client"
import * as React from "react"
import { useTheme } from "next-themes"
import { Button } from "@/components/ui/Button"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card"
import { ToggleSwitch } from "@/components/ui/ToggleSwitch"
import { diffPreferences, patchPreferences } from "@/lib/preferences"
import { usePersonFetch } from "@/lib/usePersonFetch"

/** Writing-experience preferences. Each defaults to on; a stored `false` turns it off. */
const WRITING_TOGGLES: { key: string; label: string; description: string }[] = [
  { key: "readable_width", label: "Readable line width", description: "Keep lines around 70 characters wide instead of stretching across the page." },
  { key: "typewriter", label: "Typewriter scrolling", description: "Keep the line you are typing near the middle of the screen." },
  { key: "word_completion", label: "Word completion with Tab", description: "Grey suggestions from your own vocabulary as you type. Tab accepts, Escape dismisses, tap to accept on a phone." },
]

export function AppearanceSettings() {
  const personFetch = usePersonFetch()
  const { theme, setTheme } = useTheme()
  const [mounted, setMounted] = React.useState(false)
  const [prefs, setPrefs] = React.useState<any>({})
  // As the server last had them from this page, so that a save sends only what was changed here.
  const loadedRef = React.useRef<Record<string, unknown>>({})
  const [saving, setSaving] = React.useState(false)
  const [saveMessage, setSaveMessage] = React.useState("")
  const hideMessageRef = React.useRef<ReturnType<typeof setTimeout>>(undefined)

  React.useEffect(() => {
    setMounted(true)
    personFetch("/api/users/me")
      .then(res => res.json())
      .then(data => {
        if (!data.detail && data.preferences) {
          loadedRef.current = data.preferences
          setPrefs(data.preferences)
        }
      })
      .catch(err => console.error(err))
  }, [personFetch])

  const isOn = (key: string) => prefs?.[key] !== false
  const updatePref = (key: string, value: unknown) => setPrefs((p: any) => ({ ...p, [key]: value }))
  const typography = prefs?.typography === "sans" ? "sans" : "serif" // as the editor shows it

  const handleSave = async () => {
    setSaving(true)
    clearTimeout(hideMessageRef.current)
    setSaveMessage("")
    const edited = prefs
    if (await patchPreferences(diffPreferences(loadedRef.current, edited), personFetch)) {
      loadedRef.current = edited
      setSaveMessage("Appearance updated successfully!")
    } else {
      setSaveMessage("Failed to update appearance.")
    }
    hideMessageRef.current = setTimeout(() => setSaveMessage(""), 3000)
    setSaving(false)
  }

  if (!mounted) return null

  return (
    <Card className="glass-panel">
      <CardHeader>
        <CardTitle className="text-xl">Appearance</CardTitle>
        <p className="text-sm text-gray-500">Customize how the application looks and feels.</p>
      </CardHeader>
      <CardContent className="space-y-6">

        <div className="space-y-3">
          <label className="text-sm font-medium text-gray-900 dark:text-gray-100">Color Theme</label>
          <div className="grid grid-cols-3 gap-4">
            {["light", "dark", "system"].map((t) => (
              <button
                key={t}
                onClick={() => setTheme(t)}
                className={`py-3 px-4 rounded-xl border flex items-center justify-center text-sm font-medium capitalize transition-all ${
                  theme === t
                    ? "border-primary bg-primary/10 text-primary"
                    : "border-black/10 dark:border-white/10 hover:border-black/20 dark:hover:border-white/20 text-gray-600 dark:text-gray-300"
                }`}
              >
                {t}
              </button>
            ))}
          </div>
        </div>

        <div className="space-y-3 pt-4 border-t border-black/5 dark:border-white/5">
          <label className="text-sm font-medium text-gray-900 dark:text-gray-100">Editor Typography</label>
          <div className="grid grid-cols-2 gap-4">
            <button
              onClick={() => updatePref("typography", "sans")}
              className={`py-6 px-4 rounded-xl border flex flex-col items-center justify-center transition-all ${
                typography === "sans"
                  ? "border-primary bg-primary/10 text-primary"
                  : "border-black/10 dark:border-white/10 hover:border-black/20 dark:hover:border-white/20 text-gray-600 dark:text-gray-300"
              }`}
            >
              <span className="font-sans text-xl mb-1">Ag</span>
              <span className="text-sm font-medium font-sans">Modern Sans</span>
            </button>
            <button
              onClick={() => updatePref("typography", "serif")}
              className={`py-6 px-4 rounded-xl border flex flex-col items-center justify-center transition-all ${
                typography === "serif"
                  ? "border-primary bg-primary/10 text-primary"
                  : "border-black/10 dark:border-white/10 hover:border-black/20 dark:hover:border-white/20 text-gray-600 dark:text-gray-300"
              }`}
            >
              <span className="font-serif text-xl mb-1">Ag</span>
              <span className="text-sm font-medium font-serif">Classic Serif</span>
            </button>
          </div>
        </div>

        <div className="space-y-1 pt-4 border-t border-black/5 dark:border-white/5">
          <p className="text-sm font-medium text-gray-900 dark:text-gray-100 mb-2">Writing</p>
          {WRITING_TOGGLES.map(t => (
            <ToggleSwitch
              key={t.key}
              label={t.label}
              description={t.description}
              checked={isOn(t.key)}
              onChange={(val: boolean) => updatePref(t.key, val)}
            />
          ))}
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
