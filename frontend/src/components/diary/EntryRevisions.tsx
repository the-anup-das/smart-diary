"use client"
import * as React from "react"
import { ChevronDown, ChevronUp } from "lucide-react"
import { savedAtLabel } from "@/lib/revisions"
import { usePersonFetch } from "@/lib/usePersonFetch"

interface Revision {
  id: string
  reason: string
  created_at: string
  words: number
}

const REASON_LABELS: Record<string, string> = {
  autosave: "Saved earlier",
  shrink: "Before a large change",
  conflict: "From another device",
  restore: "Before a restore",
  merge: "Merged duplicate",
  import: "From an import",
}

/** The earlier versions the server keeps of one entry, with a way to bring one back. */
export function EntryRevisions({ entryId, onRestored }: { entryId: string; onRestored: (content: string) => void }) {
  const personFetch = usePersonFetch()
  const [open, setOpen] = React.useState(false)
  const [revisions, setRevisions] = React.useState<Revision[] | null>(null)
  const [loading, setLoading] = React.useState(false)
  const [restoring, setRestoring] = React.useState(false)
  const [restored, setRestored] = React.useState(false)
  const panelId = React.useId()
  const [error, setError] = React.useState("")

  const load = async () => {
    setError("")
    setLoading(true)
    try {
      const res = await personFetch(`/api/entries/${entryId}/revisions`)
      if (!res.ok) throw new Error()
      setRevisions((await res.json()).revisions)
    } catch {
      setError("Could not load earlier versions.")
    }
    setLoading(false)
  }

  const toggle = () => {
    if (!open) void load()
    setRestored(false)
    setOpen(!open)
  }

  const restore = async (revisionId: string) => {
    if (restoring) return
    if (!window.confirm("Replace the current text with this version? The current text is kept as an earlier version.")) return
    setRestoring(true)
    setRestored(false)
    setError("")
    try {
      const res = await personFetch(`/api/entries/${entryId}/revisions/${revisionId}/restore`, { method: "POST" })
      if (!res.ok) throw new Error()
      onRestored((await res.json()).content)
      await load()
      setRestored(true)
    } catch {
      setError("Could not restore this version.")
    }
    setRestoring(false)
  }

  return (
    <div className="px-2 lg:px-6 pt-6">
      <div className="border-t border-black/5 dark:border-white/10 pt-4">
        <button
          onClick={toggle}
          aria-expanded={open}
          aria-controls={panelId}
          className="flex items-center gap-2 text-sm font-medium text-gray-500 hover:text-primary cursor-pointer transition-colors"
        >
          Earlier versions
          {open ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
        </button>

        {/* Always present, so that screen readers announce what appears in it. */}
        <p role="status" className="mt-2 text-sm text-gray-400 empty:mt-0">
          {open && (loading ? "Loading…" : restored ? "Restored." : "")}
        </p>

        <div id={panelId} hidden={!open}>
          {open && error && <p className="mt-3 text-sm text-red-500" role="alert">{error}</p>}
          {open && revisions?.length === 0 && <p className="mt-3 text-sm text-gray-400">No earlier versions yet.</p>}
          {open && revisions && revisions.length > 0 && (
            <ul className="mt-3 space-y-2">
              {revisions.map(revision => (
                <li key={revision.id} className="flex items-center justify-between gap-3 rounded-xl border border-black/5 dark:border-white/10 px-4 py-2">
                  <div className="flex flex-wrap gap-x-3 gap-y-1 text-sm">
                    <span className="text-gray-900 dark:text-gray-100">{savedAtLabel(revision.created_at)}</span>
                    <span className="text-gray-400 font-mono">{revision.words} {revision.words === 1 ? "word" : "words"}</span>
                    <span className="text-gray-500">{REASON_LABELS[revision.reason] ?? revision.reason}</span>
                  </div>
                  {/* Not `disabled` while restoring: that would take the keyboard focus off the button. */}
                  <button
                    onClick={() => void restore(revision.id)}
                    aria-disabled={restoring}
                    aria-label={`Restore the version saved ${savedAtLabel(revision.created_at)}`}
                    className="text-sm font-medium text-primary hover:text-primary/80 cursor-pointer aria-disabled:opacity-50"
                  >
                    Restore
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  )
}
