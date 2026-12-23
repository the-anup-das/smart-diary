import { type EgressReport, egressView } from "@/lib/egress"
import { fetchFresh } from "@/lib/fetcher"
import { useAnswer } from "@/lib/useAnswer"

const loadEgress = () => fetchFresh<EgressReport>("/api/ai/egress")

/**
 * Where this person's text goes, as the server reports it for the saved settings. `revision` is raised when they may
 * have changed, `saving` is true while they are changing, and `pending` while the page shows a choice that is not saved.
 */
export function EgressPanel({ revision, saving, pending }: { revision: number; saving: boolean; pending: boolean }) {
  const report = useAnswer(loadEgress, revision).now
  const { text, leaving } = egressView(saving ? undefined : report)

  return (
    <section className="rounded-xl border border-black/10 dark:border-white/10 bg-black/[0.02] dark:bg-white/[0.02] p-4 space-y-2" aria-labelledby="egress-heading">
      <h4 id="egress-heading" className="text-sm font-semibold text-gray-800 dark:text-gray-200">What leaves your network</h4>
      <div className="space-y-2 text-sm text-gray-700 dark:text-gray-300 break-words" aria-live="polite">
        {leaving.length > 0 && (
          <ul className="space-y-2">
            {leaving.map((flow) => (
              <li key={flow.id}>
                {flow.label} → <span className="font-mono text-xs">{flow.host}</span>
                {flow.note && <span className="text-xs text-gray-500 dark:text-gray-400"> {flow.note}</span>}
              </li>
            ))}
          </ul>
        )}
        <p>{text}</p>
        {pending && <p className="text-xs text-gray-500">This is for your saved choice. Save to apply the new one.</p>}
      </div>
    </section>
  )
}
