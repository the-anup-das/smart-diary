"use client"
import * as React from "react"
import { Button } from "@/components/ui/Button"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card"
import type { EgressReport } from "@/lib/egress"
import { fetchFresh } from "@/lib/fetcher"
import { type MemoryStatus, canRebuild, hasNoModel, isSwitchedOff, loadMemoryStatus, memoryLine, pollRebuild, REBUILD_QUESTION, REBUILD_SILENT, rebuildLine, startRebuild, withRebuild } from "@/lib/memoryRebuild"
import { usePersonFetch } from "@/lib/usePersonFetch"

/** What the long-term memory holds, and a button to build it again, for example after its model was changed. */
export function MemorySettings() {
  const personFetch = usePersonFetch()
  const [status, setStatus] = React.useState<MemoryStatus | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [starting, setStarting] = React.useState(false)
  const [error, setError] = React.useState("")
  const [silent, setSilent] = React.useState(false)

  const [report, setReport] = React.useState<EgressReport | null>(null)

  React.useEffect(() => {
    void Promise.all([loadMemoryStatus(personFetch), fetchFresh<EgressReport>("/api/ai/egress", personFetch)]).then(([loaded, report]) => {
      setStatus(loaded)
      setReport(report)
      setLoading(false)
    })
  }, [personFetch])

  const running = status?.rebuild.state === "running"
  React.useEffect(() => {
    if (!running) return
    return pollRebuild(
      (next) => {
        setSilent(false)
        setStatus((before) => withRebuild(before, next))
      },
      () => setSilent(true),
      () => loadMemoryStatus(personFetch),
    )
  }, [running, personFetch])

  const handleRebuild = async () => {
    if (!status || !window.confirm(REBUILD_QUESTION)) return
    setStarting(true)
    setError("")
    const answer = await startRebuild(personFetch)
    if (answer.started) {
      setStatus({ ...status, rebuild: { state: "running", done: 0, total: answer.total, error: null } })
    } else {
      // It may be running all the same: started in another tab, or the answer was lost.
      const now = await loadMemoryStatus(personFetch)
      if (now) setStatus(now)
      if (now?.rebuild.state !== "running") setError(answer.error)
    }
    setStarting(false)
  }

  const noModel = !!status && hasNoModel(status, report)
  const progress = silent ? { ok: false, text: REBUILD_SILENT } : status && rebuildLine(status.rebuild)
  return (
    <Card className="glass-panel">
      <CardHeader>
        <CardTitle className="text-xl">Memory</CardTitle>
        <p className="text-sm text-gray-500 break-words">
          {status ? memoryLine(status, noModel) : loading ? "Loading…" : "The state of your long-term memory could not be loaded."}
        </p>
      </CardHeader>
      {status && !isSwitchedOff(status) && (
        <CardContent className="space-y-3">
          <Button variant="secondary" onClick={handleRebuild} disabled={!canRebuild(status, noModel) || starting}>Rebuild memory</Button>
          <div className="space-y-1 text-sm break-words" role="status">
            {error && <p className="text-danger">{error}</p>}
            {progress && !starting && <p className={progress.ok ? "text-gray-500" : "text-danger"}>{progress.text}</p>}
          </div>
        </CardContent>
      )}
    </Card>
  )
}
