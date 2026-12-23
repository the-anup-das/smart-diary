import type { EgressReport } from "./egress"
import { fetchFresh } from "./fetcher"
import { detailOf } from "./serverSettings"

export type Rebuild = { state: "idle" | "running" | "done" | "failed"; done: number; total: number; error: string | null; failed_entries?: number }
/**
 * While the memory cannot be reached or is switched off, `available` is false and `memories` is 0 whatever it holds.
 * `enabled` is false when it is switched off. Older servers say neither.
 */
export type MemoryStatus = {
  embedding_model: string
  embedding_host: string
  memories: number
  analysed_entries: number
  available?: boolean
  enabled?: boolean
  rebuild: Rebuild
}

export const REBUILD_QUESTION =
  "Rebuild your long-term memory? This reads every analysed entry again with the current model and can take a while."

export const isSwitchedOff = (status: MemoryStatus) => status.enabled === false

/** The list of what goes where names the server that indexes. It is missing when there is no model for it. Null is a list that did not come. */
export const hasNoModel = (status: MemoryStatus, report: EgressReport | null) =>
  status.memories === 0 && !!report?.flows && !report.flows.some((flow) => flow.id === "memory_embeddings")

export const memoryLine = (status: MemoryStatus, noModel = false) =>
  isSwitchedOff(status) ? "Long-term memory is switched off on this server."
    : status.available === false ? "Your long-term memory cannot be reached right now."
    : noModel ? "Nothing is indexed, because no model for it is set up."
    : `Long-term memory: ${status.memories} facts from ${status.analysed_entries} analysed entries, indexed with ${status.embedding_model}.`

export const canRebuild = (status: MemoryStatus, noModel = false) => !noModel && status.available !== false && status.rebuild.state !== "running"

/** How the rebuild is going or went, or null when there was none. */
export function rebuildLine({ state, done, total, error, failed_entries }: Rebuild): { ok: boolean; text: string } | null {
  if (state === "running") return { ok: true, text: `Rebuilding: ${done} of ${total}` }
  if (state === "failed") return { ok: false, text: `The rebuild stopped: ${error || "no reason given"}` }
  if (state !== "done") return null
  return failed_entries ? { ok: false, text: `Rebuilt, but ${failed_entries} ${failed_entries === 1 ? "entry" : "entries"} could not be stored. Start the rebuild again.` } : { ok: true, text: "Rebuilt." }
}

/** Null when the server cannot be reached or is too old to have a status. */
export async function loadMemoryStatus(fetchImpl: typeof fetch = fetch): Promise<MemoryStatus | null> {
  const status = await fetchFresh<MemoryStatus>("/api/memory/status", fetchImpl)
  return status?.rebuild ? status : null
}

export async function startRebuild(fetchImpl: typeof fetch): Promise<{ started: true; total: number } | { started: false; error: string }> {
  const lost = { started: false, error: "No answer from the server." } as const
  try {
    const res = await fetchImpl("/api/memory/rebuild", { method: "POST" })
    const body = await res.json().catch(() => null)
    if (res.ok && body?.started) return { started: true, total: body.total }
    const detail = detailOf(body)
    return detail ? { started: false, error: detail } : lost
  } catch {
    return lost
  }
}

/** The status after `before`. The server forgets a rebuild only when it is restarted, which also ends the rebuild. */
export const withRebuild = (before: MemoryStatus | null, status: MemoryStatus): MemoryStatus =>
  before?.rebuild.state === "running" && status.rebuild.state === "idle"
    ? { ...status, rebuild: { ...before.rebuild, state: "failed", error: "the server was restarted. Your memory may be incomplete. Start the rebuild again." } }
    : status

export const REBUILD_SILENT = "No answer from the server. The rebuild may still be running."

/**
 * Follows a running rebuild every 5 seconds until it is over. A missed answer does not end it; `onSilent` is called
 * when three or more were missed in a row. Returns how to stop.
 */
export function pollRebuild(onStatus: (status: MemoryStatus) => void, onSilent: () => void, load: () => Promise<MemoryStatus | null> = loadMemoryStatus): () => void {
  let stopped = false
  let missed = 0
  let timer: ReturnType<typeof setTimeout>
  const wait = () => {
    timer = setTimeout(async () => {
      const status = await load()
      if (stopped) return
      missed = status ? 0 : missed + 1
      if (status) onStatus(status)
      else if (missed >= 3) onSilent()
      if (!status || status.rebuild.state === "running") wait()
    }, 5_000)
  }
  wait()
  return () => {
    stopped = true
    clearTimeout(timer)
  }
}
