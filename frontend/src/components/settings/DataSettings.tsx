"use client"
import * as React from "react"
import { Button } from "@/components/ui/Button"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card"
import { Download, AlertTriangle, Upload } from "lucide-react"
import { ToggleSwitch } from "@/components/ui/ToggleSwitch"
import { deleteAccount, deletionQuestion } from "@/lib/deleteAccount"
import { importMessage } from "@/lib/importMessage"
import { diffPreferences, patchPreferences } from "@/lib/preferences"
import { loadServerSettings } from "@/lib/serverSettings"
import { usePerson, usePersonFetch } from "@/lib/usePersonFetch"
import { MemorySettings } from "./MemorySettings"

export function DataSettings() {
  const person = usePerson()
  const personFetch = usePersonFetch()
  const [exporting, setExporting] = React.useState(false)
  const [importing, setImporting] = React.useState(false)
  const [deleting, setDeleting] = React.useState(false)
  const [prefs, setPrefs] = React.useState<any>(null)
  const [loading, setLoading] = React.useState(true)
  const [saving, setSaving] = React.useState(false)
  const [saveMessage, setSaveMessage] = React.useState("")
  const hideMessageRef = React.useRef<ReturnType<typeof setTimeout>>(undefined)
  const fileInputRef = React.useRef<HTMLInputElement>(null)

  React.useEffect(() => {
    personFetch("/api/users/me")
      .then(res => res.json())
      .then(data => {
        if (!data.detail) {
          setPrefs(data.preferences || {})
        }
        setLoading(false)
      })
      .catch(() => setLoading(false))
  }, [personFetch])

  const handleUpdateDeletionPref = async (val: boolean) => {
    // One save at a time, so that a failed one knows which position to go back to.
    if (saving) return
    const newPrefs = { ...prefs, enable_deletion: val }
    setPrefs(newPrefs)
    setSaving(true)
    clearTimeout(hideMessageRef.current)
    setSaveMessage("")
    // Against what the switch showed before, not what was loaded: each flip saves at once.
    if (await patchPreferences(diffPreferences(prefs ?? {}, newPrefs), personFetch)) {
      setSaveMessage("Saved")
      hideMessageRef.current = setTimeout(() => setSaveMessage(""), 2000)
    } else {
      setPrefs(prefs)
      setSaveMessage("Error saving")
    }
    setSaving(false)
  }

  const handleExport = async () => {
    setExporting(true)
    try {
      const res = await personFetch("/api/users/export")
      if (res.status === 401) return setExporting(false) // then the page goes to whoever is signed in
      if (!res.ok) throw new Error()
      const blob = await res.blob()
      const url = window.URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = "journal_export.json"
      a.click()
      window.URL.revokeObjectURL(url)
    } catch (e) {
      alert("Failed to export data")
    }
    setExporting(false)
  }

  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return

    setImporting(true)
    try {
      const text = await file.text()
      const data = JSON.parse(text)
      
      const res = await personFetch("/api/users/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data)
      })
      
      if (res.ok) {
        const result = await res.json()
        alert(importMessage(result, data))
        window.location.reload()
      } else if (res.status !== 401) { // then the page goes to whoever is signed in
        alert("Failed to import data. Please check the file format.")
      }
    } catch (e) {
      alert("Error reading file: " + (e as Error).message)
    }
    setImporting(false)
    if (fileInputRef.current) fileInputRef.current.value = ""
  }

  const handleDelete = async () => {
    setDeleting(true)
    const server = await loadServerSettings(personFetch)
    setDeleting(false)
    if (!window.confirm(deletionQuestion(server?.role === "owner"))) return

    const finalConfirm = window.prompt("Type 'DELETE' to confirm account deletion.")
    if (finalConfirm !== "DELETE") {
      alert("Deletion cancelled.")
      return
    }

    setDeleting(true)
    if (await deleteAccount(person)) return // the page is being left
    alert("Failed to delete account")
    setDeleting(false)
  }

  return (
    <div className="space-y-6">
      <Card className="glass-panel">
        <CardHeader>
          <CardTitle className="text-xl">Export Library</CardTitle>
          <p className="text-sm text-gray-500">Download a complete JSON export of all your journal entries, feedback, and open loops.</p>
        </CardHeader>
        <CardContent>
          <Button onClick={handleExport} disabled={exporting} className="flex items-center">
            <Download className="w-4 h-4 mr-2" />
            {exporting ? "Exporting..." : "Download JSON Archive"}
          </Button>
        </CardContent>
      </Card>

      <Card className="glass-panel">
        <CardHeader>
          <CardTitle className="text-xl">Import Library</CardTitle>
          <p className="text-sm text-gray-500">Restore your journal from a previously exported JSON archive. This will merge with your current data.</p>
        </CardHeader>
        <CardContent>
          <input 
            type="file" 
            accept=".json" 
            className="hidden" 
            ref={fileInputRef} 
            onChange={handleImport}
          />
          <Button 
            onClick={() => fileInputRef.current?.click()} 
            disabled={importing} 
            className="flex items-center"
            variant="secondary"
          >
            <Upload className="w-4 h-4 mr-2" />
            {importing ? "Importing..." : "Restore from JSON Backup"}
          </Button>
        </CardContent>
      </Card>

      <MemorySettings />

      <Card className="glass-panel border-red-500/20 dark:border-red-500/30">
        <CardHeader>
          <CardTitle className="text-xl text-red-600 dark:text-red-400 flex items-center">
            <AlertTriangle className="w-5 h-5 mr-2" />
            Danger Zone
          </CardTitle>
          <p className="text-sm text-gray-500">Permanently delete your account and erase all data. This cannot be reversed.</p>
        </CardHeader>
        <CardContent className="space-y-6">
          <div className="pt-2">
            <ToggleSwitch 
              label="Enable Entry Deletion" 
              description="Allow removing individual entries from your history (with 3-month safety net)."
              checked={!!prefs?.enable_deletion} 
              onChange={handleUpdateDeletionPref} 
            />
            <div className="h-4">
              {saving && <p className="text-xs text-primary animate-pulse flex items-center"><span className="mr-1.5 w-1.5 h-1.5 rounded-full bg-primary animate-ping" /> Saving...</p>}
              {saveMessage && <p className={`text-xs ${saveMessage.includes('Error') ? 'text-red-500' : 'text-green-500'} fade-in flex items-center`}>
                {!saveMessage.includes('Error') && <span className="mr-1.5">✓</span>}
                {saveMessage}
              </p>}
            </div>
          </div>

          <div className="pt-6 border-t border-red-500/10">
            <p className="text-sm font-semibold text-red-600 dark:text-red-400 mb-2">Account Destruction</p>
            <button 
              onClick={handleDelete} 
              disabled={deleting} 
              className="inline-flex h-11 px-8 items-center justify-center rounded-md font-medium transition-all bg-red-600 text-white hover:bg-red-700 shadow-lg hover:shadow-red-500/20 hover:-translate-y-0.5 disabled:pointer-events-none disabled:opacity-50"
            >
              {deleting ? "Deleting..." : "Delete Account"}
            </button>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
