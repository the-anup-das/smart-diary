export type Flow = { id: string; label: string; host: string; leaves: boolean; note?: string | null }
/** What /api/ai/egress answers: where each AI feature of the person who is signed in sends its text. */
export type EgressReport = { all_local: boolean; flows: Flow[] }

const isFlow = (flow: Partial<Flow> | null) => !!flow?.label && !!flow.host && typeof flow.leaves === "boolean"

const isReport = (report: Partial<EgressReport> | null): report is EgressReport =>
  typeof report?.all_local === "boolean" && Array.isArray(report.flows) && report.flows.every(isFlow)

/**
 * What the panel says: the flows that leave the network, and a sentence. `undefined` is a report on its way, null one
 * that did not come. "Nothing" needs a complete report that agrees with itself.
 */
export function egressView(report: EgressReport | null | undefined): { text: string; leaving: Flow[] } {
  if (report === undefined) return { text: "Checking…", leaving: [] }
  const leaving = isReport(report) ? report.flows.filter((flow) => flow.leaves) : []
  if (leaving.length > 0) return { text: "Everything else stays on your network.", leaving }
  if (!isReport(report) || !report.all_local) return { text: "Could not check what leaves your network.", leaving }
  // The server lists only what can happen. Reflections are missing when they would need a cloud model and there is none.
  const canReflect = report.flows.some((flow) => flow.id === "reflection")
  return { text: canReflect ? "Nothing. Every AI feature runs on your own network." : "Nothing. No cloud model is configured on this server.", leaving }
}
