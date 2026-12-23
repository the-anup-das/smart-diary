"use client"
import * as React from "react"
import { RefreshCw } from "lucide-react"
import { followUpdates, type UpdateState } from "@/lib/appUpdate"
import { savers } from "@/lib/savers"

/**
 * Detects a new service-worker version waiting to activate and offers a
 * one-click refresh. Without this, a deployed update silently coexists with
 * the cached old app until every tab is closed — which reads as "the app is
 * broken" instead of "there's an update".
 *
 * The page is loaded again as soon as another version is in charge, but never while it holds the only copy
 * of some text.
 */
export function UpdatePrompt() {
  const [state, setState] = React.useState<UpdateState>("none")
  const updatesRef = React.useRef<ReturnType<typeof followUpdates> | null>(null)

  React.useEffect(() => {
    const worker = (window as any).workbox
    if (!worker) return
    const updates = followUpdates({ worker, whenSafe: savers.whenSafe, reload: () => window.location.reload(), onState: setState })
    updatesRef.current = updates
    return updates.stop
  }, [])

  if (state === "none") return null
  const waiting = state === "waiting"
  const updating = state === "updating"

  return (
    <div
      role="status"
      className="fixed bottom-20 md:bottom-6 left-1/2 -translate-x-1/2 z-[200] flex items-center gap-3 px-4 py-3 rounded-2xl bg-background border border-primary/30 shadow-2xl shadow-primary/10 backdrop-blur-xl fade-in"
    >
      <span className={`text-sm font-medium text-foreground ${waiting ? "" : "whitespace-nowrap"}`}>
        {waiting ? "Some text is not saved yet. The update waits until it is." : "A new version is ready."}
      </span>
      {!waiting && (
        <button
          onClick={() => void updatesRef.current?.start()}
          disabled={updating}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-primary text-white text-xs font-semibold hover:bg-primary/90 transition-colors cursor-pointer disabled:opacity-60"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${updating ? "animate-spin" : ""}`} />
          {updating ? "Updating…" : "Refresh"}
        </button>
      )}
      <button
        onClick={() => setState("none")}
        aria-label="Dismiss update notice"
        className="text-gray-400 hover:text-gray-600 dark:hover:text-gray-200 text-lg leading-none cursor-pointer"
      >
        &times;
      </button>
    </div>
  )
}
