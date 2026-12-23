import { type EgressReport, egressView } from "@/lib/egress"

/**
 * Where this person's text goes, as the server reports it for the saved settings: undefined while it is asked,
 * null when it did not answer. `pending` while the page shows a choice that is not saved.
 */
export function EgressPanel({ report, pending }: { report: EgressReport | null | undefined; pending: boolean }) {
  const { text, leaving } = egressView(report)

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
